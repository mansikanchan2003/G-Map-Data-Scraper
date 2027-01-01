"""
The template agent for business data: writes WhatsApp templates addressed to
the scraped businesses themselves, and learns from how earlier ones did.

The audience is a set of businesses — an export from Business Data — not
people with messages already written for them. So the agent writes the
wording, with blanks for the business's own details ({{name}}, {{category}},
{{district}}, {{state}}) that a campaign fills from each business.

What it learns from is read fresh on every round, so each campaign's results
reach the next round as soon as they are recorded:
  * every template already sent, its wording and how it did per state
    (delivered, read, link visits, button taps);
  * the Campaign Insights playbook — what has worked, and how firmly;
  * the reasons reviewers gave for rejecting earlier drafts, and the reasons
    Meta gave for rejecting earlier templates.
Nothing is fine-tuned: it is all put in front of the model as evidence.

A draft waits in the Template Studio like the poster agent's. It reaches Meta
only when someone approves it (template_studio.approve). The message text
carries {{link}}: each business's own tracked link, which records the visit
and forwards to the destination the round was given.
"""
import json
import logging
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from src.models.whatsapp import WhatsAppTemplate
from src.services import agent_telemetry, bank_partners, eko_knowledge, harness, partner_copy
from src.services import campaign_buttons, creative_brief, image_prompts, sheet_templates, variety
from src.services.gemini_client import GeminiClient, GeminiError, ImageUnavailable
from src.services import template_studio as studio

logger = logging.getLogger("gmap_scraper.business_agent")

KIND = "business"
# One draft a round, to spare the free image allowance (the user's choice,
# 2026-10-13).
MAX_VARIANTS = 1
MAX_ROWS = 20000

# The business details a template may leave blank for a campaign to fill,
# keyed by placeholder, with how the agent is told about each.
FIELDS: Dict[str, str] = {
    "name": "the business's name as listed on Google Maps",
    "category": "the kind of business, as Google Maps names it (in English, e.g. 'Insurance agency')",
    "district": "the district the business is in (in English)",
    "state": "the state the business is in (in English)",
}
# A field is offered only when nearly every business has it: a recipient
# without a value cannot be sent the template at all.
MIN_COVERAGE = 0.98

TOKEN = sheet_templates.TOKEN

# The poster agent's rule that the body carries no link does not hold here:
# the tracked link is written into the message itself.
_BUTTON_LINK_RULE = "The message body carries no URL"


def _copy_rules() -> List[str]:
    return [r for r in partner_copy.current().copy_rules if not r.startswith(_BUTTON_LINK_RULE)] + harness.copy_rule_lines() + [
        "Write {{link}} exactly once, where the reader is asked to apply — it becomes each "
        "business's own tracked link. Never write a web address yourself.",
        "Put {{link}} on its own line after a call to action, and keep writing after it (the "
        "contact number, a thank-you): WhatsApp refuses a message that ends with a blank.",
    ]


def blanks_in(body: str) -> List[str]:
    """The business details a body uses, in order; {{link}} is not one."""
    out = []
    for key in TOKEN.findall(body or ""):
        if key != "link" and key not in out:
            out.append(key)
    return out


# ---------------------------------------------------------------------------
# The audience
# ---------------------------------------------------------------------------

def _field_of(header: str) -> Optional[str]:
    key = sheet_templates.column_key(header)
    return key if key in FIELDS else None


def summarise(rows: List[dict]) -> dict:
    """
    What the agent needs to know about the businesses, and which of their
    details are complete enough to use as blanks.
    """
    if not rows:
        raise ValueError("The sheet has no rows.")
    columns = {h: _field_of(h) for h in rows[0].keys()}
    by_field = {f: h for h, f in columns.items() if f}
    if "name" not in by_field:
        raise ValueError("The sheet has no business name column. Upload an export from Business Data.")

    def values(field):
        h = by_field.get(field)
        return [sheet_templates.cell_text(r.get(h)) for r in rows] if h else []

    coverage = {f: (sum(1 for v in values(f) if v) / len(rows)) for f in by_field}
    usable = [f for f in FIELDS if coverage.get(f, 0) >= MIN_COVERAGE]

    states = Counter(v for v in values("state") if v)
    categories = Counter(v for v in values("category") if v)
    districts = Counter(v for v in values("district") if v)

    # Meta wants a worked example of every blank; the first business that has
    # all of them supplies it.
    example = next(
        (r for r in rows if all(sheet_templates.cell_text(r.get(by_field[f])) for f in usable)),
        rows[0],
    )
    return {
        "rows": len(rows),
        "columns": {f: by_field[f] for f in usable},
        "usable_fields": usable,
        "coverage": {f: round(c, 3) for f, c in coverage.items()},
        "states": states.most_common(8),
        "categories": categories.most_common(12),
        "districts": districts.most_common(8),
        "main_state": states.most_common(1)[0][0] if states else None,
        "examples": {f: sheet_templates.clean_parameter(
            sheet_templates.cell_text(example.get(by_field[f]))) for f in usable},
    }


def language_for(summary: dict, override: Optional[str] = None) -> str:
    """The audience's language: as asked, else the main state's, else English."""
    if override:
        return override
    return creative_brief.language_for_state(summary.get("main_state")) or "en_US"


# ---------------------------------------------------------------------------
# What it learns from
# ---------------------------------------------------------------------------

def learning(db: Session, state: Optional[str], language_code: str) -> dict:
    """Everything the agent is shown about past templates, read fresh."""
    performance = studio.template_performance(db)
    bodies = {t.template_id: t for t in db.query(WhatsAppTemplate).all()}

    sent_templates = []
    for p in performance[:10]:
        t = bodies.get(p["template_id"])
        sent_templates.append({
            "name": p["name"],
            "language": p["language"],
            "angle": p.get("angle_key") or p.get("angle"),
            "sent": p["sent"], "delivered": p["delivered"], "read": p["read"],
            "visitors": p["visitors"], "tappers": p["tappers"],
            "response_rate": p["response_rate"], "tracked": p["tracked"],
            "by_state": p["by_state"][:3],
            "body": ((t.body or "")[:600] if t else ""),
        })

    try:
        from src.services.campaign_insights import playbook
        book = playbook(db)
        judged = book.get("judged_on_label") or "response"
        lessons = [
            f"{dim}: {v['value']} ({judged}: {v.get('success', 0)} of {v.get('sent', 0)}, "
            f"{'evidence: ' + v['confidence'] if v['confidence'] != 'too_early' else 'too early to call'})"
            for dim, v in (book.get("recipe") or {}).items() if v.get("response_rate") is not None
        ]
        overall = book.get("overall") or {}
    except Exception:
        logger.exception("business_agent event=PLAYBOOK_UNAVAILABLE")
        lessons, overall = [], {}

    history = studio._review_history(db, state) if state else {"rejected": [], "approved": [], "tried": [], "tried_keys": {}}
    meta_rejected = [
        {"name": t.name, "reason": (t.generation or {}).get("rejected_reason") or "no reason given",
         "body": (t.body or "")[:300]}
        for t in bodies.values() if (t.status or "").upper() == "REJECTED"
    ][:6]

    from src.services import growth_plan

    return {
        "templates": sent_templates,
        "lessons": lessons,
        # The lead goal and what has moved people towards it, read afresh.
        "growth": history.get("growth") or growth_plan.agent_brief(db),
        "overall": overall,
        "history": history,
        "mistakes": studio.past_mistakes(db, language_code),
        "photos": image_prompts.lessons(db),
        "meta_rejected": meta_rejected,
        "references": studio.approved_examples(db, language_code),
        "counts": {
            "templates": len(performance),
            "sends": sum(p["sent"] for p in performance),
            "with_responses": sum(1 for p in performance if (p["visitors"] or p["tappers"])),
        },
    }


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _language_name(code: str) -> str:
    return creative_brief.LANGUAGES[code]["name"] if code in creative_brief.LANGUAGES else "English"


def _prompt(summary: dict, language_code: str, angles: List[str], brief: Optional[str], learned: dict,
            variety_text: str = "") -> str:
    lang = _language_name(language_code)
    script = creative_brief.LANGUAGES[language_code]["script"] if language_code in creative_brief.LANGUAGES else "Latin"
    bullets = lambda items: "\n".join(f"- {i}" for i in items) or "- (none)"
    fields = "\n".join(f"- {{{{{f}}}}}: {FIELDS[f]}" for f in summary["usable_fields"])

    perf = []
    for t in learned["templates"]:
        rate = f"{t['response_rate']:.1%}" if t["response_rate"] is not None else "unknown"
        states = "; ".join(f"{s['state']}: sent {s['sent']}, read {s['read']}, visits {s['visitors']}, taps {s['tappers']}"
                           for s in t["by_state"])
        perf.append(
            f"- \"{t['name']}\" ({t['language']}{', angle ' + str(t['angle']) if t['angle'] else ''}): sent {t['sent']}, "
            f"delivered {t['delivered']}, read {t['read']}, link visits {t['visitors']}, button taps {t['tappers']}, "
            f"response rate {rate}{'' if t['tracked'] else ' [no delivery tracking — reads unknown]'}. By state: {states}\n"
            f"  Wording: {t['body']!r}"
        )

    history = learned["history"]
    bank = partner_copy.current()
    return f"""You write WhatsApp marketing templates for Eko. They go to BUSINESSES found on Google Maps — shops, agencies, offices — inviting each business to add {bank.offer} and earn extra income with Eko. You are writing to the business, not to a private person.

THE BUSINESSES THIS ROUND ({summary['rows']:,} of them):
- States: {', '.join(f'{s} ({n})' for s, n in summary['states']) or 'unknown'}
- Districts: {', '.join(f'{d} ({n})' for d, n in summary['districts']) or 'unknown'}
- Kinds of business: {', '.join(f'{c} ({n})' for c, n in summary['categories']) or 'unknown'}

BLANKS YOU MAY USE — each is filled per business when the campaign is sent. Use {{{{name}}}} once, in the greeting. Use the others only where an English value reads naturally inside {lang} text; never invent any other blank:
{fields}
- {{{{link}}}}: this business's own tracked link to apply. Required, exactly once.

Write {len(angles)} variant(s) in {lang} ({script} script), one per angle below, each built entirely around its angle so the results can be compared:
{chr(10).join(f"{i}. {k}: {bank.angles[k]}" for i, k in enumerate(angles, 1))}

{variety_text}

FACTS — the only claims allowed:
{bullets(bank.facts)}

{bank.knowledge or eko_knowledge.agent_section()}

RULES:
{bullets(_copy_rules())}
- The message must not begin or end with a blank: start with a greeting word, end with fixed text.
- Speak to the business owner about their business: what {bank.offer_short} adds to a {{{{category}}}} like theirs, in their area.
- Also write the poster that heads the message, in {lang}: the same offer as the body, in its own short words. The poster is one picture for every business, so it has no blanks.

{studio.GRAMMAR_HEADING.format(lang=lang)}
{chr(10).join(chr(10) + '---' + chr(10) + r for r in learned['references']) or f'(no approved {lang} template yet)'}

WHAT PAST TEMPLATES ACHIEVED — learn from it. Response rate = (link visits + button taps) / delivered. Prefer the tone, structure and ideas of templates that drew responses; move away from ones that did not. Results marked untracked or with few sends are weak evidence.
{chr(10).join(perf) or '- no campaign has been sent yet; rely on the facts and rules'}

{learned.get('growth') or ''}

PLAYBOOK — what Campaign Insights has concluded so far (overall response rate {(learned['overall'].get('response_rate') or 0):.1%}):
{bullets(learned['lessons'])}

DRAFTS A REVIEWER REJECTED, AND WHY — do not repeat these mistakes:
{bullets([f"{r['angle']}: {r['reason']}" for r in history['rejected']])}
TEMPLATES META REJECTED, AND WHY:
{bullets([f"{r['name']}: {r['reason']} — {r['body']!r}" for r in learned['meta_rejected']])}
{studio.MISTAKES_HEADING}
{bullets(learned.get('mistakes') or [])}
{studio.photo_lessons(learned.get('photos'))}
ANGLES ALREADY TRIED (find a fresh way in): {'; '.join(history['tried']) or 'none'}
{f"{chr(10)}THIS ROUND'S BRIEF FROM THE TEAM: {brief}" if brief else ''}

Answer with JSON only:
{{"variants": [{{
  "angle_key": "the key of this variant's angle",
  "angle": "one English sentence: how this variant expresses its angle",
  "learned": "one or two English sentences: which past results or rejections shaped this wording, and how",
{studio.poster_spec(lang)},
  "image_phrase": "2 to 5 words copied exactly from your headline or body, in {lang}, with no blank in them — the line printed on a sign in the photo",
  "photo_scene": "in English: who is in the photo and what is happening — a kiosk operator in professional attire (a shirt or T-shirt for a man, a saree, kurti or salwar suit for a woman; never a sage or holy man) seated behind the counter of a business like these, with a laptop and a fingerprint scanner, serving one or two local customers (for example taking a thumbprint, counting cash, handing over a passbook); the setting; the mood that suits the angle. No text, signs or logos: the sign is added separately.",
  "body": "the message in {lang}, at most {studio.BODY_LIMIT} characters, with blanks as {{{{name}}}} and {{{{link}}}}, no web address of your own",
  "footer": "at most {studio.FOOTER_LIMIT} characters, e.g. the equivalent of 'Team Eko'"
}}]}}"""


def validate(variant: dict, language_code: str, allowed: List[str]) -> List[str]:
    """Everything wrong with one variant; empty when it can be used."""
    errors = []
    body = variant.get("body") or ""
    for key in ("angle", "body"):
        if not (variant.get(key) or "").strip():
            errors.append(f"{key} is missing")
    if len(body) > studio.BODY_LIMIT:
        errors.append(f"body is {len(body)} characters; the limit is {studio.BODY_LIMIT}")
    if re.search(r"https?://|www\.|kiosk\.eko\.in", body):
        errors.append("body contains a web address; write {{link}} instead, which becomes the tracked link")
    links = TOKEN.findall(body).count("link")
    if links != 1:
        errors.append("body must contain {{link}} exactly once" + (f"; it has {links}" if links else ""))
    if "7291988625" not in body.replace(" ", ""):
        errors.append(f"body does not give the contact number {creative_brief.PHONE}")
    if "**" in body:
        errors.append(studio.DOUBLE_ASTERISK)
    # The Creator Pack's words we do not use.
    errors += [f"body {p}" for p in eko_knowledge.vocabulary_problems(body)]
    # What the bank this is for must never say (HDFC: no figures; ESAF: no "zero investment"). None for SBI.
    errors += [f"body {p}" for p in partner_copy.problems(body)]
    # The harness (1 Jan 2027): the platform's rules, Eko's standing rules and Eko's own.
    errors += [f"body {p}" for p in harness.copy_problems(body)]
    errors += [f"body {p}" for p in harness.copy_required_problems(body)]

    used = TOKEN.findall(body)
    unknown = sorted(set(used) - set(allowed) - {"link"})
    if unknown:
        errors.append("body uses blanks that cannot be filled: " + ", ".join("{{%s}}" % u for u in unknown))
    if "name" not in used:
        errors.append("body does not greet the business by {{name}}")
    stray = re.sub(TOKEN, "", body)
    if "{" in stray or "}" in stray:
        errors.append("body has a malformed blank; write them exactly as {{name}}")
    try:
        sheet_templates._check_meta_rules(body)
    except sheet_templates.DerivationError as e:
        errors.append(str(e))

    if len(variant.get("footer") or "") > studio.FOOTER_LIMIT:
        errors.append(f"footer is longer than {studio.FOOTER_LIMIT} characters")

    poster = variant.get("poster") or {}
    if language_code in creative_brief.LANGUAGES:
        errors += studio.validate_poster(poster, language_code)
        poster_texts = [v for v in poster.values() if isinstance(v, str)]
        poster_texts += [b.get("text") or "" for b in poster.get("benefits") or [] if isinstance(b, dict)]
        if any(TOKEN.search(t) for t in poster_texts):
            errors.append("the poster has a blank in it; it is one picture, the same for every business")
        errors += [f"poster {p}" for p in partner_copy.problems(" | ".join(poster_texts))]

    phrase = variant.get("image_phrase") or ""
    if phrase:
        words = len(phrase.split())
        written = " ".join([TOKEN.sub("", body)] + [str(poster.get(k) or "") for k in studio.POSTER_FIELDS])
        if "{" in phrase or "}" in phrase:
            errors.append("image_phrase has a blank in it; it is printed as it is, the same for every business")
        elif not 2 <= words <= 5:
            errors.append(f"image_phrase has {words} words; it needs 2 to 5")
        elif studio._letters(phrase) not in studio._letters(written):
            errors.append("image_phrase is not copied exactly from the headline or body")

    if language_code in creative_brief.LANGUAGES:
        # Blanks are filled with English values, so they are left out of the
        # script check rather than counted as stray Latin.
        texts = {"body": TOKEN.sub("", body), "footer": variant.get("footer")}
        if phrase:
            texts["image_phrase"] = phrase
        for name, text in texts.items():
            for problem in creative_brief.script_problems(text or "", language_code,
                                                          require_script=name != "footer"):
                errors.append(f"{name} {problem}")
    return errors


def _clean(variant: dict) -> dict:
    def fix(text):
        return text.replace("\\n", "\n").replace("\\t", " ").strip() if isinstance(text, str) else text

    for key in ("body", "footer", "callback_button", "angle", "learned", "photo_scene", "image_phrase"):
        variant[key] = fix(variant.get(key))
    studio.clean_poster(variant.get("poster"), fix)
    return variant


def _write(client: GeminiClient, prompt: str, angles: List[str], language_code: str,
           allowed: List[str]) -> List[dict]:
    data = client.generate_json(prompt)
    variants = (data.get("variants") if isinstance(data, dict) else None) or []
    if not variants:
        raise GeminiError("The agent returned no variants")

    out = []
    for angle_key, variant in zip(angles, variants):
        variant = studio.set_fixed_labels(_clean(variant), language_code)
        errors = validate(variant, language_code, allowed)
        errors += [f"unsupported claim: {c}" for c in studio._unsupported_claims(client, variant)]
        first_errors = list(errors)
        if errors:
            repair = (
                f"{prompt}\n\nYou wrote this variant:\n{json.dumps(variant, ensure_ascii=False)}\n\n"
                "It has these problems:\n" + "\n".join(f"- {e}" for e in errors) +
                f"\n\nKeep its angle ({angle_key}: {partner_copy.current().angles[angle_key]}). Return the corrected "
                'variant in the same JSON shape, as {"variants": [ ... one item ... ]}.'
            )
            again = studio.set_fixed_labels(
                _clean((client.generate_json(repair, temperature=0.4).get("variants") or [{}])[0]), language_code)
            errors = validate(again, language_code, allowed)
            errors += [f"unsupported claim: {c}" for c in studio._unsupported_claims(client, again)]
            variant = again
            errors = studio.fix_scripts(client, variant, language_code, errors,
                                        lambda v: validate(v, language_code, allowed))
        variant["angle_key"] = angle_key
        variant["_errors"] = errors
        variant["_first_errors"] = first_errors
        out.append(variant)
    return out


# ---------------------------------------------------------------------------
# A round
# ---------------------------------------------------------------------------

def create_placeholders(db: Session, summary: dict, count: int, brief: Optional[str],
                        language_code: str, link_target: str, source_name: Optional[str],
                        partner: Optional[str] = None) -> List[WhatsAppTemplate]:
    """Rows the Studio shows at once, filled in by run_generation."""
    state = summary.get("main_state")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    rows = []
    for _ in range(count):
        t = WhatsAppTemplate(
            template_id=uuid.uuid4().hex,
            name=f"{state or 'Businesses'} Agent {stamp} {uuid.uuid4().hex[:5]}",
            language_code=language_code,
            category="MARKETING",
            body="",
            status=studio.GENERATING,
            origin="agent",
            target_state=state,
            header_type="NONE",
            generation={
                "kind": KIND,
                "brief": brief,
                "source_name": source_name,
                "audience": {k: summary[k] for k in ("rows", "states", "categories", "districts", "coverage")},
                "columns": summary["columns"],
                "allowed_fields": summary["usable_fields"],
                "examples": summary["examples"],
                "link_target": link_target,
                # The bank it is for (29 Dec 2026); SBI's drafts carry none, as before.
                **({"partner": bank_partners.normalise(partner)}
                   if bank_partners.normalise(partner) != bank_partners.SBI else {}),
            },
        )
        db.add(t)
        rows.append(t)
    db.commit()
    return rows


def run_generation(template_ids: List[str]) -> None:
    """Business Agent parent using the shared typed worker contract, for the drafts' bank."""
    with bank_partners.using(studio.partner_of(template_ids)):
        _run_generation(template_ids)


def _run_generation(template_ids: List[str]) -> None:
    from src.database import SessionLocal
    from src.services import template_workers

    parent_id = "business_agent:" + ":".join(sorted(template_ids))
    if not template_workers.claim_parent(parent_id):
        logger.info("business_agent event=DUPLICATE_PARENT_SKIPPED parent_id=%s", parent_id)
        return

    db = SessionLocal()
    try:
        rows = (db.query(WhatsAppTemplate)
                .filter(WhatsAppTemplate.template_id.in_(template_ids),
                        WhatsAppTemplate.status == studio.GENERATING)
                .all())
        rows = [t for t in rows if (t.generation or {}).get("kind") == KIND]
        if not rows:
            return
        first = rows[0]
        gen = first.generation or {}
        language_code = first.language_code
        allowed = gen.get("allowed_fields") or ["name"]

        def fail_all(reason: str):
            for t in rows:
                if t.status == studio.GENERATING:
                    t.status = studio.GENERATION_FAILED
                    t.generation = {**(t.generation or {}), "error": reason}
            db.commit()

        def record_worker(worker_type, task_id, status, error=None, template_id=None):
            targets = rows if template_id is None else [r for r in rows if r.template_id == template_id]
            for row in targets:
                generation = dict(row.generation or {})
                orchestration = dict(generation.get("orchestration") or {})
                orchestration.update({"version": 1, "parent_id": parent_id,
                                      "parent_agent": "business_agent", "status": "running"})
                workers = dict(orchestration.get("workers") or {})
                workers[worker_type.value] = {"task_id": task_id, "status": status}
                if error:
                    workers[worker_type.value]["error"] = str(error)[:500]
                orchestration["workers"] = workers
                generation["orchestration"] = orchestration
                row.generation = generation
            db.commit()

        def finish_parent(status):
            for row in rows:
                generation = dict(row.generation or {})
                orchestration = dict(generation.get("orchestration") or {})
                orchestration["status"] = status
                generation["orchestration"] = orchestration
                row.generation = generation
            db.commit()

        started, prompt, context = time.time(), None, []
        context_task = content_task = validation_task = None
        try:
            client = GeminiClient()
            context_task = template_workers.WorkerTask(
                parent_id, "business_agent", template_workers.WorkerType.BUSINESS_CONTEXT,
                {"template_ids": list(template_ids), "state": first.target_state,
                 "language_code": language_code, "brief": gen.get("brief"),
                 "audience": gen["audience"], "allowed_fields": allowed},
            )

            def prepare_business_context(_input):
                learned = learning(db, first.target_state, language_code)
                # The admin's context switches (agent_controls) apply here too.
                _, perf, learned["history"] = studio.trimmed_context(
                    db, [], learned.get("templates") or [], learned.get("history") or {})
                learned["templates"] = perf
                # Accepted lessons lead the mistakes to avoid (learning_loop).
                learned["mistakes"] = (list(learned["history"].get("accepted_lessons") or [])
                                       + list(learned.get("mistakes") or []))
                from src.services import agent_controls
                if not agent_controls.context_on(db, "growth_goal"):
                    learned["growth"] = None
                if not agent_controls.context_on(db, "past_mistake"):
                    learned["mistakes"] = []
                angles = studio.assign_angles(len(rows), learned["history"]["tried_keys"])
                summary = {**gen["audience"], "usable_fields": allowed}
                plans = variety.plan(db, len(rows))
                section = variety.prompt_section(plans, variety.already_used(db, language_code))
                prompt = _prompt(summary, language_code, angles, gen.get("brief"), learned, section)
                context = [agent_telemetry.chunk("audience", str(summary), "business data")] + studio.prompt_context(
                    [], [], learned.get("history") or {}, gen.get("brief"),
                    {k: v for k, v in learned.items() if k not in ("history", "counts")})
                return {"summary": summary, "learned": learned, "angles": angles, "plans": plans,
                        "prompt": prompt, "context": context}

            record_worker(context_task.worker_type, context_task.task_id, "running")
            prepared = template_workers.execute(context_task, prepare_business_context).output
            record_worker(context_task.worker_type, context_task.task_id, "succeeded")
            learned, angles, plans, prompt, context = (prepared.learned, prepared.angles, prepared.plans,
                                                        prepared.prompt, prepared.context)
            content_task = template_workers.WorkerTask(
                parent_id, "business_agent", template_workers.WorkerType.CONTENT,
                {"template_ids": list(template_ids), "state": first.target_state or "",
                 "language_code": language_code, "brief": gen.get("brief"), "angles": angles,
                 "allowed_fields": allowed},
            )
            record_worker(content_task.worker_type, content_task.task_id, "running")
            variants = template_workers.execute(
                content_task,
                lambda _input: {"variants": _write(client, prompt, angles, language_code, allowed)},
            ).output.variants
            record_worker(content_task.worker_type, content_task.task_id, "succeeded")

            validation_task = template_workers.WorkerTask(
                parent_id, "business_agent", template_workers.WorkerType.VALIDATION,
                {"count": len(variants), "language_code": language_code, "allowed_fields": allowed},
            )

            def validate_output(_input):
                results = []
                for variant in variants:
                    errors = validate(variant, language_code, allowed)
                    variant["_errors"] = list(dict.fromkeys([*(variant.get("_errors") or []), *errors]))
                    results.append(errors)
                return {"results": results}

            record_worker(validation_task.worker_type, validation_task.task_id, "running")
            template_workers.execute(validation_task, validate_output)
            record_worker(validation_task.worker_type, validation_task.task_id, "succeeded")
            model = client.text_model()
        except Exception as e:
            logger.exception("business_agent event=WRITING_FAILED")
            failed_task = validation_task or content_task or context_task
            if failed_task is not None:
                record_worker(failed_task.worker_type, failed_task.task_id, "failed", str(e))
            for t in rows:
                agent_telemetry.log(db, "business_agent", "template", t.template_id, None, prompt=prompt,
                                    context=context, outcome="failed", error=str(e))
            fail_all(str(e) if isinstance(e, GeminiError) else f"Writing failed: {e}")
            finish_parent("failed")
            return
        took = int((time.time() - started) * 1000)

        for tmpl, variant, look in zip(rows, variants, plans):
            errors = variant.pop("_errors", [])
            first_errors = variant.pop("_first_errors", [])
            quality_task = template_workers.WorkerTask(
                parent_id, "business_agent", template_workers.WorkerType.QUALITY,
                {"template_id": tmpl.template_id},
            )
            try:
                record_worker(quality_task.worker_type, quality_task.task_id, "running",
                              template_id=tmpl.template_id)
                quality = template_workers.execute(
                    quality_task,
                    lambda _input: {"evaluation": studio.evaluation(first_errors, errors)},
                ).output.evaluation
                record_worker(quality_task.worker_type, quality_task.task_id, "succeeded",
                              template_id=tmpl.template_id)
            except Exception as e:
                db.rollback()
                logger.exception("business_agent event=QUALITY_FAILED template_id=%s", tmpl.template_id)
                record_worker(quality_task.worker_type, quality_task.task_id, "failed", str(e),
                              template_id=tmpl.template_id)
                tmpl.status = studio.GENERATION_FAILED
                tmpl.generation = {**(tmpl.generation or {}), "error": f"Quality evaluation failed: {e}"}
                db.commit()
                continue
            body = (variant.get("body") or "").strip()
            used = blanks_in(body)
            tmpl.body = body
            tmpl.footer = (variant.get("footer") or "").strip() or None
            # Fixed, not written: the bot answers a tap by its label.
            tmpl.buttons = campaign_buttons.quick_replies(language_code)
            tmpl.generation = {
                **tmpl.generation,
                "angle": variant.get("angle"),
                "angle_key": variant.get("angle_key"),
                "learned": variant.get("learned"),
                "learned_from": learned["counts"],
                "variables": used,
                "copy_warnings": errors,
                # Read back by later rounds; see template_studio.past_mistakes.
                "first_problems": first_errors,
                "agent_body": body,
                "agent_poster": variant.get("poster"),
                "poster": variant.get("poster"),
                "photo_scene": variant.get("photo_scene"),
                "image_phrase": variant.get("image_phrase"),
                "models": {"text": model},
                "tracked": sheet_templates.tracking_enabled(),
                # Layout, shot, operator and message shape (variety.plan).
                **look,
            }
            tmpl.category = "UTILITY"  # Default to UTILITY as requested
            agent_telemetry.log(db, "business_agent", "template", tmpl.template_id, body, prompt=prompt,
                                context=context, model=model, latency_ms=took,
                                evaluation=quality)
            db.commit()  # The copy is kept whatever happens to the photo.

            # The image, made from the finished text the same way as the
            # poster agent's (template_studio._make_header): the phrase on a
            # sign if it reads back right, else the poster typeset around a
            # photo with no text.
            if studio.can_make_header(tmpl.generation):
                creative_task = template_workers.WorkerTask(
                    parent_id, "business_agent", template_workers.WorkerType.CREATIVE,
                    {"template_id": tmpl.template_id, "state": tmpl.target_state or ""},
                )
                record_worker(creative_task.worker_type, creative_task.task_id, "running",
                              template_id=tmpl.template_id)
                try:
                    header = template_workers.execute(
                        creative_task,
                        lambda _input: {"header": studio._make_header(client, tmpl, tmpl.generation,
                                                                       tmpl.target_state)},
                    ).output.header
                    tmpl.generation = {**tmpl.generation, **header,
                                       "models": {"text": model, "image": client.last_used_image_model}}
                except ImageUnavailable as e:
                    record_worker(creative_task.worker_type, creative_task.task_id, "waiting", str(e),
                                  template_id=tmpl.template_id)
                    studio._park_for_photo(tmpl, dict(tmpl.generation), e)
                    db.commit()
                    continue
                except Exception as e:
                    # The message can be sent without a photo; the reviewer is told.
                    logger.exception(f"business_agent event=PHOTO_FAILED template_id={tmpl.template_id}")
                    tmpl.generation = {**tmpl.generation, "photo_error": str(e)}
                    record_worker(creative_task.worker_type, creative_task.task_id, "failed", str(e),
                                  template_id=tmpl.template_id)
                else:
                    record_worker(creative_task.worker_type, creative_task.task_id, "succeeded",
                                  template_id=tmpl.template_id)
            else:
                record_worker(template_workers.WorkerType.CREATIVE, "not_required", "skipped",
                              template_id=tmpl.template_id)
            tmpl.status = studio.AWAITING_APPROVAL
            db.commit()
            logger.info(f"business_agent event=DRAFT_READY template_id={tmpl.template_id} "
                        f"state={tmpl.target_state} angle={variant.get('angle_key')}")
        db.commit()
        fail_all("The agent returned fewer variants than requested")
        finish_parent("failed" if any(t.status == studio.GENERATION_FAILED for t in rows)
                       else "waiting_photo" if any(t.status == studio.PHOTO_PENDING for t in rows)
                       else "waiting_approval" if any(t.status == studio.AWAITING_APPROVAL for t in rows)
                       else "failed")
    finally:
        db.close()
        template_workers.release_parent(parent_id)


def update(db: Session, tmpl: WhatsAppTemplate, body: Optional[str], footer: Optional[str],
           buttons: Optional[dict], poster: Optional[dict] = None) -> List[str]:
    """A reviewer's edit. Saved either way; the problems are returned."""
    with bank_partners.using(bank_partners.of_template(tmpl)):
        return _update(db, tmpl, body, footer, buttons, poster)


def _update(db: Session, tmpl: WhatsAppTemplate, body: Optional[str], footer: Optional[str],
            buttons: Optional[dict], poster: Optional[dict] = None) -> List[str]:
    gen = dict(tmpl.generation or {})
    if poster:
        # The poster's wording, set again on the same photo; see
        # template_studio.apply_poster_edit.
        studio.apply_poster_edit(tmpl, gen, poster)
    if body is not None:
        tmpl.body = body.strip()
        gen["variables"] = blanks_in(tmpl.body)
    if footer is not None:
        tmpl.footer = footer.strip() or None
    if buttons:
        current = [dict(b) for b in (tmpl.buttons or [])]
        for b in current:
            if b.get("type") == "URL" and buttons.get("apply_button"):
                b["text"] = buttons["apply_button"].strip()
        tmpl.buttons = current
    tmpl.generation = gen
    db.commit()
    problems = validate({"angle": gen.get("angle"), "body": tmpl.body, "footer": tmpl.footer or "",
                         "poster": gen.get("poster") or {}},
                        tmpl.language_code, gen.get("allowed_fields") or ["name"])
    phrase = gen.get("image_phrase")
    written = " ".join([tmpl.body or ""] + [str(v) for v in (gen.get("poster") or {}).values() if isinstance(v, str)])
    if phrase and tmpl.header_content and studio._letters(phrase) not in studio._letters(written):
        problems.append(f"the image still shows “{phrase}”, which is no longer in the message; "
                        "New photo makes one without it")
    return problems


def is_business_draft(t: WhatsAppTemplate) -> bool:
    return t.origin == "agent" and (t.generation or {}).get("kind") == KIND


def list_drafts(db: Session) -> List[WhatsAppTemplate]:
    """This agent's drafts, newest first, with Meta's review kept current."""
    rows = [t for t in db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == "agent")
            .order_by(WhatsAppTemplate.created_at.desc()).limit(200).all() if is_business_draft(t)][:60]
    sheet_templates.refresh_statuses(db, rows)
    return rows
