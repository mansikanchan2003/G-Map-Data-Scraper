"""
The template agent: writes state-specific WhatsApp templates, one variant per
idea, and learns from how earlier ones did.

A round works like this:

1. Rows are created at once in GENERATING, so the Studio shows placeholders
   while the slow part runs in the background.
2. The copy for every variant is written in one call, so the variants test
   different angles rather than rephrasing one. The prompt carries the
   standing brief, Meta-approved templates in the same language as examples
   of the team's grammar, how each
   has performed by state, and the reasons a reviewer gave for rejecting
   earlier drafts.
3. Each variant is validated — script, facts, lengths — and sent back once
   with its problems listed if it fails.
4. A photograph is generated with no text in it, checked by the model for
   stray lettering and an artificial look, and regenerated if it fails.
5. The poster is rendered around it (see poster_renderer) and the row moves to
   AWAITING_APPROVAL.

Nothing reaches Meta here. Only approve() submits, and only when a person
calls it.
"""
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import case, exists, func
from sqlalchemy.orm import Session

from src.models import Business, Location
from src.models.whatsapp import (
    WhatsAppButtonClick, WhatsAppCampaign, WhatsAppCampaignRecipient,
    WhatsAppLinkClick, WhatsAppTemplate, HUMAN_LINK_CLICK,
)
from src.services import agent_telemetry, bank_partners, eko_knowledge, harness, partner_copy
from src.services import campaign_buttons, creative_brief, image_prompts, poster_renderer, real_photos, variety
from src.services.gemini_client import GeminiClient, GeminiError, ImageUnavailable

logger = logging.getLogger("gmap_scraper.template_studio")

MEDIA_DIR = os.path.join("data", "whatsapp_media")

GENERATING = "GENERATING"
AWAITING_APPROVAL = "AWAITING_APPROVAL"
GENERATION_FAILED = "GENERATION_FAILED"
REJECTED = "REJECTED_BY_REVIEWER"
# The copy is written; the photo waits for the free image allowance to come
# back, and photo_queue finishes it then.
PHOTO_PENDING = "PHOTO_PENDING"
# States in which an agent template exists only in the Studio: not submitted,
# not sendable, and kept out of the Templates list and the campaign picker.
DRAFT_STATUSES = (GENERATING, AWAITING_APPROVAL, GENERATION_FAILED, REJECTED, PHOTO_PENDING)

# One draft a round: each costs free image allowance, so one good one beats
# several alike (the user's choice, 2026-10-13).
MAX_VARIANTS = 1
# One image each, so a draft costs at most two: the free FLUX allowance is
# about three runs a day per account. A photo the check dislikes is kept with
# its problems listed, and "New photo" asks for another.
PHOTO_ATTEMPTS = 1
BODY_LIMIT = 900
# Meta's own limits for button labels and the footer.
BUTTON_TEXT_LIMIT = 25
FOOTER_LIMIT = 60

POSTER_FIELDS = (
    "headline_line1", "headline_line2", "headline_highlight", "subline",
    "callout", "callout_highlight", "benefits_title", "cta",
    "opportunity_title", "opportunity_text", "sign_title", "bank_name",
    "phone_label", "web_label",
)
# The poster fields that can say something untrue, and so go to the fact
# check. The rest are fixed labels (the bank's name, "Customer Service Point",
# "Apply today", "Call / WhatsApp:") or copies of a phrase already sent; sent
# to the check, they came back as "unsupported claims" every round.
CLAIM_FIELDS = (
    "headline_line1", "headline_line2", "subline", "callout",
    "opportunity_title", "opportunity_text",
)


# ---------------------------------------------------------------------------
# What the agent learns from
# ---------------------------------------------------------------------------

def targeted_states(db: Session) -> List[dict]:
    """The states the locations list targets, with the language each is written in."""
    loc_counts = dict(
        db.query(Location.state, func.count(Location.location_id))
        .filter(Location.state.isnot(None)).group_by(Location.state).all()
    )
    biz_counts = dict(
        db.query(Business.state, func.count(Business.business_id))
        .filter(Business.state.isnot(None)).group_by(Business.state).all()
    )
    out = []
    for state in sorted(set(loc_counts) | set(biz_counts)):
        code = creative_brief.language_for_state(state)
        out.append({
            "state": state,
            "language_code": code,
            "language": creative_brief.LANGUAGES[code]["name"] if code else None,
            "locations": loc_counts.get(state, 0),
            "businesses": biz_counts.get(state, 0),
        })
    return out


def template_performance(db: Session) -> List[dict]:
    """
    How every template has done, overall and per recipient state.

    A recipient's state comes from the business with the same phone number,
    which is how audiences are selected in the first place. Delivered and read
    only exist since the webhook went live, so `tracked` says whether any
    delivery data exists at all — zero reads with no tracking is unknown, not
    a failure.
    """
    R = WhatsAppCampaignRecipient
    phone_state = (
        db.query(Business.phone.label("phone"), func.min(Business.state).label("state"))
        .filter(Business.phone.isnot(None)).group_by(Business.phone).subquery()
    )
    visited = exists().where(WhatsAppLinkClick.recipient_id == R.recipient_id, HUMAN_LINK_CLICK)
    tapped = exists().where(WhatsAppButtonClick.recipient_id == R.recipient_id)

    rows = (
        db.query(
            WhatsAppCampaign.template_id,
            phone_state.c.state,
            func.count(R.sent_at),
            func.count(R.delivered_at),
            func.count(R.read_at),
            func.sum(case((visited, 1), else_=0)),
            func.sum(case((tapped, 1), else_=0)),
        )
        .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == R.campaign_id)
        .outerjoin(phone_state, phone_state.c.phone == R.phone)
        .filter(WhatsAppCampaign.template_id.isnot(None))
        .group_by(WhatsAppCampaign.template_id, phone_state.c.state)
        .all()
    )

    templates = {t.template_id: t for t in db.query(WhatsAppTemplate).all()}
    by_template: dict = {}
    for template_id, state, sent, delivered, read, visitors, tappers in rows:
        t = templates.get(template_id)
        if t is None:
            continue
        entry = by_template.setdefault(template_id, {
            "template_id": template_id,
            "name": t.name,
            "origin": t.origin or "manual",
            "target_state": t.target_state,
            "language": _body_language(t),
            "angle": (t.generation or {}).get("angle"),
            "angle_key": (t.generation or {}).get("angle_key"),
            "sent": 0, "delivered": 0, "read": 0, "visitors": 0, "tappers": 0,
            "by_state": [],
        })
        stats = {"state": state or "Unknown", "sent": sent, "delivered": delivered,
                 "read": read, "visitors": int(visitors or 0), "tappers": int(tappers or 0)}
        entry["by_state"].append(stats)
        for k in ("sent", "delivered", "read", "visitors", "tappers"):
            entry[k] += stats[k]

    out = []
    for entry in by_template.values():
        entry["tracked"] = entry["delivered"] > 0
        base = entry["delivered"] or 0
        entry["read_rate"] = round(entry["read"] / base, 3) if base else None
        entry["response_rate"] = (
            round((entry["visitors"] + entry["tappers"]) / base, 3) if base else None
        )
        entry["by_state"].sort(key=lambda s: -s["sent"])
        out.append(entry)
    out.sort(key=lambda e: (-(e["response_rate"] or 0), -e["sent"]))
    return out


def _body_language(t: WhatsAppTemplate) -> Optional[str]:
    """
    The language a template is actually written in, judged by script.

    The registered code cannot be trusted for older templates: every Hindi one
    went to Meta as en_US.
    """
    counts = {
        code: len(re.findall(f"[{lang['range']}]", t.body or ""))
        for code, lang in creative_brief.LANGUAGES.items() if code != "mr"
    }
    code, n = max(counts.items(), key=lambda kv: kv[1])
    return code if n else (t.language_code or None)


# Meta's list is read at most this often; a round makes several prompts.
APPROVED_CACHE_SECONDS = 3600
_approved_cache: dict = {"at": 0.0, "rows": None}


def _approved_from_meta() -> Optional[List[dict]]:
    """
    Every APPROVED template in the WABA with its body, or None if Meta can't
    be read. Meta, not the local table, because templates made by other tools
    on the same account (the TARA ones) exist only there.
    """
    import time
    from src.services.meta_whatsapp_service import MetaWhatsAppService

    if _approved_cache["rows"] is not None and time.time() - _approved_cache["at"] < APPROVED_CACHE_SECONDS:
        return _approved_cache["rows"]
    listing = MetaWhatsAppService().list_message_templates(with_components=True)
    if listing.get("status") != "success":
        return None
    rows = []
    for t in listing.get("templates") or []:
        if (t.get("status") or "").upper() != "APPROVED":
            continue
        body = next((c.get("text") or "" for c in t.get("components") or [] if c.get("type") == "BODY"), "")
        rows.append({"name": t.get("name"), "language": t.get("language") or "",
                     "category": (t.get("category") or "").upper(), "body": body})
    _approved_cache.update(at=time.time(), rows=rows)
    return rows


def approved_examples(db: Session, language_code: str, limit: int = 5) -> List[str]:
    """
    Bodies of Meta-approved templates written in this language, as examples of
    the team's own grammar, spelling and formatting.

    Language is judged by script, since most Hindi templates were registered
    as en_US. Tests, English and Hinglish (Latin-script Hindi) fall out on
    their own: too short, or not mostly in the script. Near-copies, of which
    there are many, are shown once. Marathi shares Devanagari with Hindi but
    not its grammar, so it only takes templates registered as Marathi.
    """
    rows = _approved_from_meta()
    if rows is None:
        rows = [{"name": t.name, "language": t.language_code or "", "category": (t.category or "").upper(),
                 "body": t.body or ""}
                for t in db.query(WhatsAppTemplate).filter(func.upper(WhatsAppTemplate.status) == "APPROVED")]

    lang = creative_brief.LANGUAGES.get(language_code)
    if not lang:
        return []
    picked = []
    for r in rows:
        body = r["body"]
        native = len(re.findall(f"[{lang['range']}]", body))
        latin = len(re.findall("[A-Za-z]", body))
        if len(body) < 120 or native < 60 or native <= latin:
            continue
        if language_code == "mr" and not r["language"].startswith("mr"):
            continue
        picked.append(r)
    # Invitations to become a kiosk operator are closest to what is written
    # here, so marketing first, longest first.
    picked.sort(key=lambda r: (r["category"] != "MARKETING", -len(r["body"])))

    seen, out = set(), []
    for r in picked:
        # Resubmissions of one campaign open identically and differ later.
        key = re.sub(r"[\W\d_]+", "", r["body"])[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(r["body"])
        if len(out) == limit:
            break
    return out


def _review_history(db: Session, state: str) -> dict:
    agent = (
        db.query(WhatsAppTemplate)
        .filter(WhatsAppTemplate.origin == "agent", WhatsAppTemplate.target_state == state)
        .order_by(WhatsAppTemplate.created_at.desc())
        .limit(40).all()
    )
    rejected = [
        {"angle": (t.generation or {}).get("angle"), "reason": t.review_note}
        for t in agent if t.status == REJECTED and t.review_note
    ][:10]
    approved = [(t.generation or {}).get("angle") for t in agent
                if t.reviewed_at and t.status not in DRAFT_STATUSES][:10]
    tried = [(t.generation or {}).get("angle") for t in agent if (t.generation or {}).get("angle")]
    tried_keys: dict = {}
    for t in agent:
        key = (t.generation or {}).get("angle_key")
        if key:
            tried_keys[key] = tried_keys.get(key, 0) + 1
    language_code = creative_brief.language_for_state(state)
    from src.services import growth_plan

    return {"rejected": rejected, "approved": [a for a in approved if a], "tried": tried,
            "tried_keys": tried_keys,
            # The lead goal and what has moved people towards it, read afresh.
            "growth": growth_plan.agent_brief(db),
            "mistakes": past_mistakes(db, language_code) if language_code else [],
            "photos": image_prompts.lessons(db)}


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[।!?\n])", text or "") if s.strip()]


def _corrections(written: str, final: str) -> List[tuple]:
    """Sentences a reviewer changed, as (what the agent wrote, what they made it)."""
    import difflib

    a, b = _sentences(written), _sentences(final)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "replace":
            out += [(x, y) for x, y in zip(a[i1:i2], b[j1:j2]) if len(x) <= 200 and len(y) <= 200]
    return out


def language_lessons(language_code: str) -> List[str]:
    """
    The reviewers' standing lessons for a language (language_lessons.json):
    phrasings to write another way so the text reads as a native speaker's,
    not translated or machine-written. Always given, before the drafts' own.
    """
    import json
    import os
    try:
        with open(os.path.join(os.path.dirname(__file__), "language_lessons.json"), encoding="utf-8") as fh:
            lessons = json.load(fh).get((language_code or "").split("_")[0].lower(), [])
    except (OSError, ValueError):
        return []
    return [f'Write "{x["write"]}", not "{x["instead_of"]}": {x["why"]}' for x in lessons if x.get("write")]


def past_mistakes(db: Session, language_code: str, limit: int = 12) -> List[str]:
    """
    What went wrong in the agent's earlier drafts in this language, for it to
    read before writing again: sentences a reviewer corrected, newest first,
    then the problems the checker most often found in first attempts.

    By language rather than state, since grammar is the language's.
    """
    from collections import Counter

    rows = (
        db.query(WhatsAppTemplate)
        .filter(WhatsAppTemplate.origin == "agent", WhatsAppTemplate.language_code == language_code)
        .order_by(WhatsAppTemplate.created_at.desc())
        .limit(60).all()
    )
    out, seen = [], set()
    for t in rows:
        written = (t.generation or {}).get("agent_body")
        if written and t.body and written.strip() != t.body.strip():
            for before, after in _corrections(written, t.body):
                if before not in seen:
                    seen.add(before)
                    out.append(f'You wrote "{before}" and a reviewer corrected it to "{after}"')
        for before, after in poster_corrections(t.generation or {}):
            if before not in seen:
                seen.add(before)
                out.append(f'On the poster you wrote "{before}" and a reviewer corrected it to "{after}"')
    counts = Counter(
        re.sub(r"\[\d+\]", "[n]", p)
        for t in rows for p in (t.generation or {}).get("first_problems") or []
    )
    out += [f"{p} (in {n} earlier draft{'s' if n > 1 else ''})" for p, n in counts.most_common(8)]
    # The standing lessons first, and never cut: they hold for every draft in the language.
    return language_lessons(language_code) + out[:limit]


def assign_angles(count: int, tried_keys: dict) -> List[str]:
    """
    One distinct angle per variant, the least-tried for this state first.

    Chosen here rather than left to the model: asked only to differ, it wrote
    two variants on the same idea. Ties keep the menu's order.
    """
    menu = list(partner_copy.current().angles)
    return sorted(menu, key=lambda k: (tried_keys.get(k, 0), menu.index(k)))[:count]


# ---------------------------------------------------------------------------
# Copy
# ---------------------------------------------------------------------------

GRAMMAR_HEADING = (
    "HOW EKO WRITES {lang} — real templates Meta approved, written by Eko's own team. "
    "Write {lang} exactly as they do: the same grammar (gender and number agreement, "
    "postpositions, verb forms), spelling, polite address, everyday vocabulary, and "
    "WhatsApp formatting (*single asterisks* for bold, emoji at the start of a line). "
    "Do not copy their content: some are for people who already run a kiosk, and only "
    "the FACTS below may be claimed."
)


def photo_lessons(photos: Optional[dict]) -> str:
    """The photo record as a prompt section; empty before any photo was judged."""
    lines = image_prompts.lesson_lines(photos)
    return f"{image_prompts.PHOTOS_HEADING}\n" + "\n".join(f"- {l}" for l in lines) if lines else ""


LESSONS_HEADING = "LESSONS THE TEAM ACCEPTED FROM REVIEWERS' CORRECTIONS — always follow these:"
MISTAKES_HEADING = (
    "MISTAKES IN YOUR EARLIER DRAFTS — caught by the checker or corrected by a reviewer. "
    "Do not make them again:"
)


def poster_spec(language_name: str) -> str:
    """The poster text the model is asked for, as it appears in the answer's JSON shape."""
    icons = ", ".join(creative_brief.BENEFIT_ICONS)
    bank = partner_copy.current()
    return f"""  "poster": {{
    "headline_line1": "first headline line, about 3 words",
    "headline_line2": "second headline line, about 3 words",
    "headline_highlight": "a phrase copied exactly from headline_line2 to colour yellow",
    "subline": "one sentence, at most 110 characters, naming {bank.subline_names}",
    "callout": "one punchy sentence for a dark box, at most 80 characters",
    "callout_highlight": "a phrase copied exactly from callout to colour yellow",
    "benefits_title": "the equivalent of 'You will get', at most 18 characters",
    "benefits": [{{"icon": "one of: {icons}", "text": "at most 24 characters"}}, ... exactly 6],
    "cta": "the equivalent of 'Apply today', at most 22 characters",
    "opportunity_title": "at most 32 characters",
    "opportunity_text": "at most 110 characters",
    "sign_title": "{bank.sign_title_hint.format(language_name=language_name)}",
    "bank_name": "{bank.bank_name_hint.format(language_name=language_name)}",
    "phone_label": "the equivalent of 'Call / WhatsApp:', at most 24 characters",
    "web_label": "the equivalent of 'Apply now:', at most 24 characters"
  }}"""


def evaluation(first_problems: List[str], remaining: List[str]) -> dict:
    """
    What AutoGMap's own checkers made of a draft, apart from the model that
    wrote it (the evaluator): the problems found first, whether a repair pass
    fixed them, and what is left for the reviewer.
    """
    return {
        "checks": [
            {"name": "Copy rules, length and script (validate_copy)", "passed": not remaining,
             "detail": "; ".join(remaining) or "No problems left"},
            {"name": "Repair pass", "passed": not (first_problems and remaining),
             "detail": (f"{len(first_problems)} found first, {'all fixed' if not remaining else f'{len(remaining)} left'}"
                        if first_problems else "Not needed")},
        ],
        "first_problems": first_problems, "remaining": remaining,
        "repaired": bool(first_problems) and not remaining,
    }


def trimmed_context(db: Session, references: List[str], performance: List[dict], history: dict) -> tuple:
    """What the admin's context switches leave in (agent_controls): a source turned off is not sent."""
    from src.services import agent_controls
    on = lambda source: agent_controls.context_on(db, source)
    history = dict(history)
    if not on("rejected_draft"):
        history["rejected"] = []
    if not on("past_mistake"):
        history["mistakes"] = []
    if not on("growth_goal"):
        history["growth"] = None
    from src.services import learning_loop
    history["accepted_lessons"] = learning_loop.lessons(db) if on("accepted_lesson") else []
    # Each lesson's id goes with it into the run's context, so the timeline counts its uses.
    history["accepted_lesson_ids"] = learning_loop.lesson_ids(db) if on("accepted_lesson") else {}
    from src.services import reference_posters
    history["reference_posters"] = reference_posters.notes(db) if on("reference_poster") else []
    return (references if on("approved_example") else [], performance if on("performance") else [], history)


def prompt_context(references: List[str], performance: List[dict], history: dict, brief: Optional[str],
                   learned: Optional[dict] = None) -> List[dict]:
    """
    The context a copy prompt injects, piece by piece, for the agent_runs
    record and its "why": what each part was and how many tokens it took.
    """
    c = agent_telemetry.chunk
    bank = partner_copy.current()
    out = [c("facts", "\n".join(bank.facts), "creative_brief.FACTS"),
           c("creator_pack", bank.knowledge or eko_knowledge.agent_section(), "eko_knowledge"),
           c("rules", "\n".join(bank.copy_rules), "creative_brief.COPY_RULES")]
    out += [c("approved_example", r, f"example {i}") for i, r in enumerate(references, 1)]
    out += [c("performance", f"{p['name']}: {p.get('angle_key') or ''}", p.get("template_id")) for p in performance[:12]]
    out += [c("rejected_draft", f"{r['angle']}: {r['reason']}") for r in history.get("rejected") or []]
    out += [c("past_mistake", m) for m in history.get("mistakes") or []]
    ids = history.get("accepted_lesson_ids") or {}
    out += [c("accepted_lesson", m, ids.get(m)) for m in history.get("accepted_lessons") or []]
    out += [c("reference_poster", m) for m in history.get("reference_posters") or []]
    if history.get("growth"):
        out.append(c("growth_goal", history["growth"]))
    if brief:
        out.append(c("team_brief", brief))
    for k, v in (learned or {}).items():
        if v:
            out.append(c(f"learned:{k}", str(v)))
    return out


def _copy_prompt(state: str, language_code: str, angles: List[str], brief: Optional[str],
                 references: List[str], performance: List[dict], history: dict,
                 variety_text: str = "") -> str:
    count = len(angles)
    lang = creative_brief.LANGUAGES[language_code]
    perf_lines = []
    for p in performance[:12]:
        per_state = "; ".join(
            f"{s['state']}: sent {s['sent']}, delivered {s['delivered']}, read {s['read']}, "
            f"link visits {s['visitors']}, button taps {s['tappers']}"
            for s in p["by_state"][:4]
        )
        perf_lines.append(
            f"- \"{p['name']}\" (language {p['language']}, origin {p['origin']}"
            f"{', angle ' + p['angle_key'] if p.get('angle_key') else ''}"
            f"{': ' + p['angle'] if p['angle'] else ''}): {per_state}"
            f"{'' if p['tracked'] else ' [no delivery tracking for this one — reads and taps unknown]'}"
        )

    refs = "\n\n---\n\n".join(references) or f"(no approved {lang['name']} template yet)"
    bullets = lambda items: "\n".join(f"- {i}" for i in items) or "- (none)"
    bank = partner_copy.current()

    return f"""You are the copywriter for Eko's WhatsApp outreach. You write WhatsApp marketing templates, and the text for the poster image that heads each one, inviting people in {state} to become {bank.operators} with Eko.

Write {count} variant(s) in {lang['name']} ({lang['script']} script), in this order, each built around its own assigned angle — the single idea it bets on. The results will be compared per angle, so every part of a variant (headline, callout, body, photo) must serve its angle, and variants must not blur into each other:
{chr(10).join(f"{i}. {k}: {bank.angles[k]}" for i, k in enumerate(angles, 1))}

{variety_text}

FACTS — the only claims allowed:
{bullets(bank.facts)}

{bank.knowledge or eko_knowledge.agent_section()}

RULES:
{bullets(list(bank.copy_rules) + harness.copy_rule_lines())}

{GRAMMAR_HEADING.format(lang=lang['name'])}
{refs}

{history.get('growth') or ''}

HOW TEMPLATES HAVE PERFORMED (response = link visits + button taps):
{chr(10).join(perf_lines) or '- no campaign data yet'}

EARLIER VARIANTS FOR {state.upper()} (find a fresh way into the angle, do not reuse their wording): {'; '.join(history['tried']) or 'none'}
ANGLES A REVIEWER APPROVED: {'; '.join(history['approved']) or 'none'}
DRAFTS A REVIEWER REJECTED, AND WHY (avoid these mistakes):
{bullets([f"{r['angle']}: {r['reason']}" for r in history['rejected']])}
{LESSONS_HEADING if history.get('accepted_lessons') else ''}
{bullets(history.get('accepted_lessons') or []) if history.get('accepted_lessons') else ''}
{MISTAKES_HEADING}
{bullets(history.get('mistakes') or [])}
{photo_lessons(history.get('photos'))}
{f"{chr(10)}THIS ROUND'S BRIEF FROM THE TEAM: {brief}" if brief else ''}

Answer with JSON only, in this shape:
{{"variants": [{{
  "angle_key": "the key of the angle assigned to this variant",
  "angle": "one English sentence saying how this variant expresses its angle",
  "body": "the WhatsApp message in {lang['name']}, at most {BODY_LIMIT} characters, no URLs",
  "footer": "at most {FOOTER_LIMIT} characters, e.g. the equivalent of 'Team Eko'",
  "apply_button": "button label meaning 'Apply now', at most 20 characters",
{poster_spec(lang['name'])},
  "image_phrase": "2 to 5 words copied exactly from your headline or body, in {lang['name']} — the line that will be printed on a sign in the photo",
  "photo_scene": "in English: who is in the photo and what is happening — the kiosk operator (age, gender; in professional attire — a shirt or T-shirt for a man, a saree, kurti or salwar suit for a woman; never a sage or holy man) seated behind the counter with a laptop and a fingerprint scanner, serving one or two customers typical of {state} (for example taking a thumbprint, counting cash, handing over a passbook); the setting (village or small town); the mood that suits the angle. Not a phone or tablet demo. No text, signs or logos."
}}]}}"""


def _clean(variant: dict) -> dict:
    """
    Undoes escaping the model sometimes leaves in its JSON strings: a literal
    backslash-n reached a live body in testing, and WhatsApp would print it.
    """
    def fix(text):
        return text.replace("\\n", "\n").replace("\\t", " ").strip() if isinstance(text, str) else text

    for key in ("body", "footer", "apply_button", "callback_button", "image_phrase"):
        variant[key] = fix(variant.get(key))
    clean_poster(variant.get("poster"), fix)
    return variant


def clean_poster(poster: Optional[dict], fix) -> None:
    """Applies `fix` to every piece of the poster's text."""
    if not isinstance(poster, dict):
        return
    for key in POSTER_FIELDS:
        poster[key] = fix(poster.get(key))
    for b in poster.get("benefits") or []:
        if isinstance(b, dict):
            b["text"] = fix(b.get("text"))


def set_fixed_labels(variant: dict, language_code: str) -> dict:
    """Puts the language's fixed poster labels in place of what the model wrote."""
    labels = partner_copy.current().poster_labels.get(language_code)
    poster = variant.get("poster")
    if labels and isinstance(poster, dict):
        poster.update(labels)
    return variant


# How script_problems' findings read: "<field> contains Gurmukhi characters
# (...) in a Gujarati template" or "<field> has no Gujarati text".
_SCRIPT_PROBLEM = re.compile(r"^(\S+) (?:contains \S+ characters \(|has no \S+ text)")
# The script fixes asked for after the general repair, before a draft is shown.
SCRIPT_FIX_TRIES = 2


def _field_get(variant: dict, path: str):
    if path.startswith("poster.benefits["):
        i = int(path[len("poster.benefits["):-1])
        benefits = (variant.get("poster") or {}).get("benefits") or []
        return benefits[i].get("text") if i < len(benefits) and isinstance(benefits[i], dict) else None
    if path.startswith("poster."):
        return (variant.get("poster") or {}).get(path[len("poster."):])
    return variant.get(path)


def _field_set(variant: dict, path: str, text: str) -> None:
    if path.startswith("poster.benefits["):
        i = int(path[len("poster.benefits["):-1])
        benefits = (variant.get("poster") or {}).get("benefits") or []
        if i < len(benefits) and isinstance(benefits[i], dict):
            benefits[i]["text"] = text
    elif path.startswith("poster."):
        variant.setdefault("poster", {})[path[len("poster."):]] = text
    else:
        variant[path] = text


def script_fields(errors: List[str]) -> List[str]:
    """The fields that wrong-script findings name, in order, once each."""
    seen = []
    for e in errors:
        m = _SCRIPT_PROBLEM.match(e)
        if m and m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def fix_scripts(client: GeminiClient, variant: dict, language_code: str, errors: List[str], validate) -> List[str]:
    """
    Rewrites only the fields still in the wrong script, and returns the
    problems left.

    The general repair resends the whole variant with every problem listed,
    and wrong letters survived it: a Gujarati poster reached Meta with Hindi
    and Punjabi in it. Asked about a handful of fields and nothing else, the
    model fixes them. Anything else in the answer is ignored.
    """
    lang = creative_brief.LANGUAGES.get(language_code)
    if not lang:
        return errors
    for attempt in range(SCRIPT_FIX_TRIES):
        fields = [f for f in script_fields(errors) if isinstance(_field_get(variant, f), str)]
        if not fields:
            break
        wrong = {f: _field_get(variant, f) for f in fields}
        prompt = (
            f"Each value below should be written in {lang['name']}, in {lang['script']} script, but has "
            f"letters from another script in it (Hindi, Punjabi, Bengali...) or none of {lang['script']}. "
            f"Rewrite each value entirely in {lang['name']} ({lang['script']} script), keeping its meaning, "
            "its length and any *asterisks*, emoji, numbers, phone numbers and {{blanks}} exactly as they are. "
            f"Only these words may stay in Latin letters: {partner_copy.current().latin_words}.\n\nPROBLEMS:\n"
            + "\n".join(f"- {e}" for e in errors if script_fields([e]))
            + "\n\nVALUES:\n" + json.dumps(wrong, ensure_ascii=False, indent=1)
            + '\n\nAnswer with JSON only: an object with the same keys and the rewritten values.'
        )
        try:
            answer = client.generate_json(prompt, temperature=0.2)
        except GeminiError as e:
            logger.warning(f"template_studio event=SCRIPT_FIX_SKIPPED reason={e}")
            break
        for f in fields:
            text = answer.get(f) if isinstance(answer, dict) else None
            if isinstance(text, str) and text.strip():
                _field_set(variant, f, text.replace("\\n", "\n").strip())
        claims = [e for e in errors if e.startswith("unsupported claim:")]
        errors = validate(variant) + claims
        logger.info(f"template_studio event=SCRIPT_FIX attempt={attempt + 1} fields={len(fields)} "
                    f"left={len(script_fields(errors))}")
    return errors


def _letters(text: str) -> str:
    """
    Text reduced to letters, vowel signs and digits, for comparing wording.
    Vowel signs are kept on purpose: a wrong matra is a misspelling.
    """
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFC", text or "")
                   if unicodedata.category(c)[0] in "LMN").lower()


def validate_poster(poster: dict, language_code: str) -> List[str]:
    """Everything wrong with a variant's poster text; empty when it can be set."""
    errors = []
    for key in POSTER_FIELDS:
        if not (poster.get(key) or "").strip():
            errors.append(f"poster.{key} is missing")
    benefits = [b for b in poster.get("benefits") or [] if isinstance(b, dict)]
    if len(benefits) != 6:
        errors.append(f"poster.benefits has {len(benefits)} items; exactly 6 are needed")
    for i, b in enumerate(benefits):
        if b.get("icon") not in creative_brief.BENEFIT_ICONS:
            errors.append(f"poster.benefits[{i}].icon '{b.get('icon')}' is not one of the allowed icons")
    if poster.get("headline_highlight") and poster.get("headline_highlight") not in (poster.get("headline_line2") or ""):
        errors.append("poster.headline_highlight is not a phrase from headline_line2")
    if poster.get("callout_highlight") and poster.get("callout_highlight") not in (poster.get("callout") or ""):
        errors.append("poster.callout_highlight is not a phrase from callout")

    # Everything on the poster must be in the state's script.
    if language_code in creative_brief.LANGUAGES:
        texts = {f"poster.{k}": poster.get(k) for k in POSTER_FIELDS
                 if k not in ("headline_highlight", "callout_highlight")}
        texts.update({f"poster.benefits[{i}]": b.get("text") for i, b in enumerate(benefits)})
        for name, text in texts.items():
            for problem in creative_brief.script_problems(text or "", language_code):
                errors.append(f"{name} {problem}")
    return errors


DOUBLE_ASTERISK = "body uses **double asterisks**; WhatsApp bold is a single *asterisk* and would show the extra ones"


def validate_copy(variant: dict, language_code: str) -> List[str]:
    """Everything wrong with one variant; empty when it can be used."""
    errors = []
    poster = variant.get("poster") or {}
    body = variant.get("body") or ""

    for key in ("angle", "body", "footer", "apply_button", "photo_scene"):
        if not (variant.get(key) or "").strip():
            errors.append(f"{key} is missing")

    if len(body) > BODY_LIMIT:
        errors.append(f"body is {len(body)} characters; the limit is {BODY_LIMIT}")
    if re.search(r"https?://|www\.|kiosk\.eko\.in", body):
        errors.append("body contains a URL; the Apply button carries the link")
    if "7291988625" not in body.replace(" ", ""):
        errors.append(f"body does not give the contact number {creative_brief.PHONE}")
    if "{{" in body:
        errors.append("body contains a {{placeholder}}; none are allowed")
    if "**" in body:
        errors.append(DOUBLE_ASTERISK)
    # What the bank this is for must never say (HDFC: no figures; ESAF: no "zero investment"). None for SBI.
    errors += [f"body {p}" for p in partner_copy.problems(body)]
    poster_words = [str(v) for k, v in poster.items() if isinstance(v, str) and k in POSTER_FIELDS]
    poster_words += [b.get("text") or "" for b in poster.get("benefits") or [] if isinstance(b, dict)]
    errors += [f"poster {p}" for p in partner_copy.problems(" | ".join(poster_words))]
    if len(variant.get("footer") or "") > FOOTER_LIMIT:
        errors.append(f"footer is longer than {FOOTER_LIMIT} characters")
    for key in ("apply_button",):
        if len(variant.get(key) or "") > BUTTON_TEXT_LIMIT:
            errors.append(f"{key} is longer than {BUTTON_TEXT_LIMIT} characters")

    phrase = variant.get("image_phrase") or ""
    if phrase:
        words = len(phrase.split())
        written = " ".join([body] + [str(poster.get(k) or "") for k in POSTER_FIELDS])
        if not 2 <= words <= 5:
            errors.append(f"image_phrase has {words} words; it needs 2 to 5")
        elif _letters(phrase) not in _letters(written):
            errors.append("image_phrase is not copied exactly from the headline or body")

    errors += validate_poster(poster, language_code)

    # The Creator Pack's words we do not use, in the body and on the poster.
    for name, text in [("body", body)] + [(f"poster {k}", str(poster.get(k) or "")) for k in POSTER_FIELDS]:
        for problem in eko_knowledge.vocabulary_problems(text):
            errors.append(f"{name} {problem}")
        # The harness (1 Jan 2027): the platform's rules, Eko's standing rules and Eko's own.
        for problem in harness.copy_problems(text):
            errors.append(f"{name} {problem}")
    for problem in harness.copy_required_problems(body):
        errors.append(f"body {problem}")

    # Script: everything a recipient reads must be in the state's script.
    texts = {"body": body, "footer": variant.get("footer"),
             "apply_button": variant.get("apply_button")}
    if phrase:
        texts["image_phrase"] = phrase
    for name, text in texts.items():
        # A footer may legitimately be just "Team Eko".
        for problem in creative_brief.script_problems(text or "", language_code,
                                                      require_script=name != "footer"):
            errors.append(f"{name} {problem}")
    return errors


def _unsupported_claims(client: GeminiClient, variant: dict) -> List[str]:
    """
    Claims in a variant that the allowed facts do not support.

    The script and length checks cannot read meaning; the first real round
    offered "cash deposit", which is not a service we list. A second, cold
    reading against the facts catches that kind of drift. If the check itself
    fails the variant is not held up for it — the reviewer still reads it.
    """
    texts = [variant.get("body") or ""]
    poster = variant.get("poster") or {}
    texts += [str(poster.get(k) or "") for k in CLAIM_FIELDS]
    texts += [b.get("text") or "" for b in poster.get("benefits") or []]
    prompt = (
        "You are checking marketing copy for factual accuracy. The ONLY facts that may be claimed are:\n"
        + "\n".join(f"- {f}" for f in partner_copy.current().facts)
        + "\n\nGeneral encouragement, greetings and calls to action are fine. Blanks written like "
        "{{name}}, {{category}} or {{link}} are filled in per recipient later ({{link}} becomes the "
        "apply link) and are never claims. Names written in the local language — the bank (e.g. "
        "भारतीय स्टेट बैंक), 'Customer Service Point', the kiosk, the listed services and schemes — "
        "are names, not claims. List every specific claim "
        "in the copy below — a service, number, benefit, promise or partner — that these facts do not "
        "support, and any earning phrased as a guarantee rather than an opportunity. Quote each in the "
        "copy's own words with a short English explanation.\n\nCOPY:\n" + "\n".join(t for t in texts if t)
        + '\n\nAnswer with JSON only: {"unsupported": ["<quote> — <why>", ...]} (an empty list when all is supported).'
    )
    try:
        found = client.generate_json(prompt, temperature=0.0).get("unsupported") or []
        return [str(x) for x in found][:8]
    except GeminiError as e:
        logger.warning(f"template_studio event=FACT_CHECK_SKIPPED reason={e}")
        return []


def _write_copy(client: GeminiClient, prompt: str, angles: List[str], language_code: str) -> List[dict]:
    data = client.generate_json(prompt)
    variants = (data.get("variants") if isinstance(data, dict) else None) or []
    if not variants:
        raise GeminiError("The copywriter returned no variants")

    fixed = []
    for angle_key, variant in zip(angles, variants):
        variant = set_fixed_labels(_clean(variant), language_code)
        errors = validate_copy(variant, language_code)
        errors += [f"unsupported claim: {c}" for c in _unsupported_claims(client, variant)]
        first_errors = list(errors)
        if errors:
            # One repair round, with the problems spelled out and the angle
            # pinned — an unpinned repair drifted back to the round's first idea.
            repair = (
                f"{prompt}\n\nYou wrote this variant:\n{json.dumps(variant, ensure_ascii=False)}\n\n"
                f"It has these problems:\n" + "\n".join(f"- {e}" for e in errors) +
                f"\n\nKeep its angle ({angle_key}: {partner_copy.current().angles[angle_key]}). "
                "Return the corrected variant in the same JSON shape, as {\"variants\": [ ... one item ... ]}."
            )
            again = set_fixed_labels(
                _clean((client.generate_json(repair, temperature=0.4).get("variants") or [{}])[0]), language_code)
            errors = validate_copy(again, language_code)
            errors += [f"unsupported claim: {c}" for c in _unsupported_claims(client, again)]
            variant = again
            errors = fix_scripts(client, variant, language_code, errors,
                                 lambda v: validate_copy(v, language_code))
        # The assignment is authoritative, whatever key the model echoed.
        variant["angle_key"] = angle_key
        variant["_errors"] = errors
        variant["_first_errors"] = first_errors
        fixed.append(variant)
    return fixed


# ---------------------------------------------------------------------------
# Photo
# ---------------------------------------------------------------------------

def photo_prompt(scene: str, state: str, style: str = image_prompts.DEFAULT_STYLE, direction: str = "") -> str:
    """A photo with no text: the scene in the style's wording, then the no-text rule."""
    return image_prompts.build(style, scene, state, direction=direction)

PHOTO_CHECK = (
    "Inspect this image and answer with JSON only: "
    '{"has_text": true if sharp, in-focus letters, numbers or pseudo-writing are visible (posters '
    'softly out of focus on the back wall are expected and do not count), '
    '"operator_professional": true if the person behind the counter is neatly dressed in a shirt, '
    'T-shirt, saree, kurti or suit, and false if they look like a sage, monk or priest, '
    '"photorealistic": true only if an ordinary viewer would believe it is a real photograph, '
    '"operator_serving_customer": true if a person behind a counter is serving a customer, '
    '"anatomy_problems": true if any hand, face or body looks distorted, '
    '"issues": [at most three short strings describing anything wrong]}'
)


def _photo_passes(check: dict) -> bool:
    return (not check.get("has_text") and check.get("photorealistic")
            and check.get("operator_serving_customer") and not check.get("anatomy_problems")
            and check.get("operator_professional") is not False)


def _make_photo(client: GeminiClient, scene: str, state: str, tmpl: Optional[WhatsAppTemplate] = None):
    """
    Generates photos until one passes the check, or the attempts run out.

    When none passes the best one is kept and its problems recorded, so the
    reviewer sees them and decides, rather than the round failing outright.
    Every photo made is recorded with how it was judged (image_prompts), in
    the style whose photos have done best so far.

    Returns the image, its type, the prompt, the check, the saved photo's id
    and the style.
    """
    style = image_prompts.with_db(image_prompts.choose_style, "plain")
    prompt = photo_prompt(scene, state, style, variety.photo_direction((tmpl.generation if tmpl else None) or {}))
    best, last_error, made = None, None, []
    for attempt in range(1, PHOTO_ATTEMPTS + 1):
        seed = image_prompts.new_seed()
        try:
            image = client.generate_image(prompt, seed=seed)
        except ImageUnavailable as e:
            image_prompts.note_quota_spent(e.retry_after)
            raise  # Retrying now would hit the same spent allowance; wait instead.
        except Exception as e:
            last_error = e
            logger.warning(f"template_studio event=PHOTO_FAILED attempt={attempt} reason={e}")
            continue
        model = client.last_used_image_model
        mime = "image/png" if image[:4] == b"\x89PNG" else "image/jpeg"
        try:
            check, checked = client.inspect_image(image, mime, PHOTO_CHECK), True
        except GeminiError as e:
            check, checked = {"issues": [f"could not be checked: {e}"]}, False
        check["attempt"] = attempt
        media_id = _save_media(image, ".png" if mime == "image/png" else ".jpg")
        made.append((media_id, seed, model, check, checked))
        score = sum(bool(x) for x in (not check.get("has_text"), check.get("photorealistic"),
                                      check.get("operator_serving_customer"),
                                      not check.get("anatomy_problems")))
        if best is None or score > best[3]:
            best = (image, mime, check, score, media_id)
        if _photo_passes(check):
            break
        logger.info(f"template_studio event=PHOTO_REJECTED attempt={attempt} issues={check.get('issues')}")
    if best is None:
        raise GeminiError(f"No photo after {PHOTO_ATTEMPTS} attempts: {last_error}")
    image, mime, check, _, media_id = best
    check["passed"] = _photo_passes(check)
    for mid, seed, model, c, checked in made:
        passed = checked and bool(_photo_passes(c))
        image_prompts.record(
            template_id=tmpl.template_id if tmpl else None, kind="plain", style=style, prompt=prompt,
            scene=scene, phrase=None, language_code=tmpl.language_code if tmpl else None, state=state,
            model=model, seed=seed, media_id=mid, check=c, checked=checked, passed=passed,
            gibberish=checked and bool(c.get("has_text")),
            outcome=image_prompts.IN_REVIEW if mid == media_id else image_prompts.UNUSED,
            note=image_prompts.plain_note(c, passed, checked),
        )
    return image, mime, prompt, check, media_id, style

def _save_media(data: bytes, ext: str) -> str:
    os.makedirs(MEDIA_DIR, exist_ok=True)
    media_id = f"{uuid.uuid4().hex}{ext}"
    with open(os.path.join(MEDIA_DIR, media_id), "wb") as fh:
        fh.write(data)
    return media_id


def _read_media(media_id: str) -> bytes:
    with open(os.path.join(MEDIA_DIR, os.path.basename(media_id)), "rb") as fh:
        return fh.read()


# ---------------------------------------------------------------------------
# Assembling a template
# ---------------------------------------------------------------------------

def _apply_url() -> str:
    """
    Where the Apply button points. With a public base URL every recipient gets
    their own tracked link — the only way a tap on a URL button is counted,
    since Meta reports nothing for one.
    """
    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if base:
        return f"{base}/r/{{{{1}}}}"
    return os.environ.get("CAMPAIGN_LINK_TARGET_URL", "https://kiosk.eko.in/signup?utm_source=DISHA")


def _render_into(tmpl: WhatsAppTemplate, poster: dict, photo: bytes, photo_mime: str,
                 layout: Optional[str] = None) -> None:
    layout = layout or (tmpl.generation or {}).get("layout") or "classic"
    with bank_partners.using(bank_partners.of_template(tmpl)):
        image = poster_renderer.render(poster, tmpl.language_code, photo, photo_mime, layout)
    media_id = _save_media(image, ".jpg")
    tmpl.header_type = "IMAGE"
    tmpl.header_content = json.dumps({"source_type": "upload", "media_id": media_id})


# Attempts at a photo carrying the phrase before falling back to typesetting.
# One: free image models rarely spell Indic scripts right on a second try
# either, and each attempt spends a run of the free allowance.
TEXT_PHOTO_ATTEMPTS = 1

TEXT_PHOTO_CHECK = (
    "Look at this photograph. Answer with JSON only: "
    '{"sign_text": the text on the main sign, copied character by character exactly as it is drawn, '
    'including any misspelling or malformed letters ("" if there is no sign), '
    '"other_text": any other sharp, legible letters or words outside the main sign ("" if none; '
    'posters softly out of focus on the back wall do not count), '
    '"operator_professional": true if the person behind the counter is neatly dressed in a shirt, '
    'T-shirt, saree, kurti or suit, and false if they look like a sage, monk or priest, '
    '"photorealistic": true only if an ordinary viewer would believe it is a real photograph, '
    '"operator_serving_customer": true if a person behind a counter is serving a customer, '
    '"anatomy_problems": true if any hand, face or body looks distorted, '
    '"issues": [at most three short strings describing anything wrong]}'
)


def text_photo_prompt(scene: str, state: str, phrase: str, language_code: str,
                      style: str = image_prompts.DEFAULT_STYLE, direction: str = "") -> str:
    """The photo prompt with one sign carrying the phrase, and no other text."""
    return image_prompts.build(style, scene, state, phrase, language_code, direction)

def _text_photo_passes(check: dict, phrase: str) -> bool:
    # The match is decided here, not by the model: it compares what it read
    # with the phrase letter by letter, vowel signs included.
    brand = re.escape(partner_copy.current().brand_word)
    stray = re.sub(rf"\b(SBI|Eko|{brand})\b", "", check.get("other_text") or "", flags=re.I)
    return (_letters(check.get("sign_text")) == _letters(phrase)
            and not _letters(stray)
            and bool(check.get("photorealistic"))
            and not check.get("anatomy_problems")
            and check.get("operator_professional") is not False)


def _has_poster(gen: dict) -> bool:
    """Whether a draft has the poster agent's text (the business agent's has none)."""
    poster = gen.get("poster")
    return isinstance(poster, dict) and bool(poster.get("headline_line1"))


def can_make_header(gen: dict) -> bool:
    """Whether a draft's copy is far enough along to make its image from."""
    return bool(gen.get("photo_scene")) and (_has_poster(gen) or gen.get("kind") == "business")


def _usable_without_photo(tmpl: WhatsAppTemplate) -> bool:
    """
    A draft that can go on to review with no new photo: it has one already,
    or it is the business agent's, whose message can be sent without one.
    """
    return bool(tmpl.header_content) or (tmpl.generation or {}).get("kind") == "business"


# A real photo already shows the CSP and its signboard, so it is set in the
# sparse layout, whose small badge does not cover it with a second sign.
REAL_PHOTO_LAYOUT = "spotlight"


def _real_photo_header(tmpl: WhatsAppTemplate, variant: dict, state: str) -> Optional[dict]:
    """The poster on the next real photo for the state; None when there is none."""
    if not (_has_poster(variant) and tmpl.language_code in creative_brief.LANGUAGES):
        return None
    if not partner_copy.get(bank_partners.of_template(tmpl)).use_real_photos:
        # The team's real CSP photos show SBI's signage: not for another bank's poster.
        return None
    avoid = variant.get("photo_media_id") if variant.get("image_mode") == "real_photo" else None
    picked = image_prompts.with_db(lambda db: _picked(real_photos.pick(db, state, avoid)))
    if not picked:
        return None
    photo_id, media_id = picked
    try:
        photo = _read_media(media_id)
    except OSError:
        logger.warning(f"template_studio event=REAL_PHOTO_MISSING photo_id={photo_id} media_id={media_id}")
        return None
    mime = "image/png" if photo[:4] == b"\x89PNG" else "image/jpeg"
    _render_into(tmpl, variant["poster"], photo, mime, REAL_PHOTO_LAYOUT)
    return {"image_mode": "real_photo", "real_photo_id": photo_id, "photo_media_id": media_id,
            "layout": REAL_PHOTO_LAYOUT, "photo_check": None, "photo_prompt": None, "photo_style": None,
            "text_photo_attempts": []}


def _picked(row) -> Optional[tuple]:
    return (row.photo_id, row.media_id) if row else None


def _make_header(client: GeminiClient, tmpl: WhatsAppTemplate, variant: dict, state: str) -> dict:
    """The header image, for the bank the draft is for; see _make_header_for_bank."""
    with bank_partners.using(bank_partners.of_template(tmpl)):
        return _make_header_for_bank(client, tmpl, variant, state)


def _make_header_for_bank(client: GeminiClient, tmpl: WhatsAppTemplate, variant: dict, state: str) -> dict:
    """
    Makes the header image once the copy is written, and returns what to
    record about it.

    First a photo with the variant's phrase printed on a sign, read back by a
    vision model and kept only if the reading matches the phrase exactly.
    Image models often misspell Indic scripts, so failing that, a photo with
    no text and the poster typeset around it, where every word is correct.

    Raises ImageUnavailable when the image allowance is spent. A sign photo
    already made and rejected is recorded in `variant["text_photo_attempts"]`,
    so a draft finished later goes straight to the typeset poster rather than
    spending another run on the sign.

    Before any of that, a real photo of a CSP the team uploaded for the state
    (real_photos) is used when there is one: no AI photo is made at all.
    """
    real = _real_photo_header(tmpl, variant, state)
    if real:
        return real
    phrase = (variant.get("image_phrase") or "").strip()
    written = " ".join([tmpl.body or ""] + [v for v in (variant.get("poster") or {}).values() if isinstance(v, str)])
    if phrase and _letters(phrase) not in _letters(written):
        phrase = ""  # a reviewer's edit took it out of the copy; it is not printed
    attempts = list(variant.get("text_photo_attempts") or [])
    made = sum(1 for a in attempts if a.get("media_id"))
    # Only in a script the renderer can set too: the fallback must say the same.
    printable = tmpl.language_code in creative_brief.LANGUAGES
    # While signs keep coming out as gibberish they are skipped, saving the
    # few free images a day, and tried again now and then.
    sign_skipped = False
    if phrase and printable and made < TEXT_PHOTO_ATTEMPTS:
        sign_skipped = not image_prompts.with_db(image_prompts.sign_worth_trying)
    if phrase and printable and made < TEXT_PHOTO_ATTEMPTS and not sign_skipped:
        style = image_prompts.with_db(image_prompts.choose_style, "sign")
        prompt = text_photo_prompt(variant["photo_scene"], state, phrase, tmpl.language_code, style,
                                   variety.photo_direction(tmpl.generation or {}))
        for attempt in range(made + 1, TEXT_PHOTO_ATTEMPTS + 1):
            seed = image_prompts.new_seed()
            try:
                image = client.generate_image(prompt, seed=seed)
            except ImageUnavailable as e:
                image_prompts.note_quota_spent(e.retry_after)
                raise
            except GeminiError as e:
                attempts.append({"attempt": attempt, "error": str(e)})
                break
            try:
                check, checked = client.inspect_image(image, "image/jpeg", TEXT_PHOTO_CHECK), True
            except GeminiError as e:
                # Unread is not misspelt: the card says which it was.
                check, checked = {"issues": [f"could not be checked: {e}"]}, False
            passed = checked and _text_photo_passes(check, phrase)
            attempts.append({"attempt": attempt, "media_id": _save_media(image, ".jpg"),
                             "checked": checked, "read": check.get("sign_text"),
                             "other_text": check.get("other_text"), "style": style,
                             "passed": passed, "issues": check.get("issues") or []})
            image_prompts.record(
                template_id=tmpl.template_id, kind="sign", style=style, prompt=prompt,
                scene=variant["photo_scene"], phrase=phrase, language_code=tmpl.language_code,
                state=state, model=client.last_used_image_model, seed=seed,
                media_id=attempts[-1]["media_id"], check=check, checked=checked, passed=passed,
                gibberish=checked and not passed and (
                    _letters(check.get("sign_text")) != _letters(phrase) or bool(_letters(check.get("other_text")))),
                outcome=image_prompts.IN_REVIEW if passed else image_prompts.UNUSED,
                note=image_prompts.sign_note(check, phrase, passed, checked),
            )
            if passed:
                header = poster_renderer.render_photo_with_logo(image, "image/jpeg")
                tmpl.header_type = "IMAGE"
                tmpl.header_content = json.dumps({"source_type": "upload", "media_id": _save_media(header, ".jpg")})
                return {"image_mode": "photo_text", "image_phrase": phrase, "text_photo_prompt": prompt,
                        "text_photo_attempts": attempts, "photo_media_id": attempts[-1]["media_id"],
                        "photo_check": {**check, "passed": True}}
            logger.info(f"template_studio event=TEXT_PHOTO_REJECTED attempt={attempt} "
                        f"read={check.get('sign_text')!r} wanted={phrase!r}")

    try:
        photo, mime, used_prompt, check, photo_id, style = _make_photo(client, variant["photo_scene"], state, tmpl)
    except ImageUnavailable as e:
        e.text_photo_attempts = attempts  # kept, so the wait does not undo them
        raise
    if _has_poster(variant) and printable:
        _render_into(tmpl, variant["poster"], photo, mime)
    else:
        # No poster text to set (an older business draft, or a language the
        # renderer has no font for): the photo, with the logo only.
        image = poster_renderer.render_photo_with_logo(photo, mime)
        tmpl.header_type = "IMAGE"
        tmpl.header_content = json.dumps({"source_type": "upload", "media_id": _save_media(image, ".jpg")})
    return {"image_mode": "typeset", "image_phrase": phrase or None, "text_photo_attempts": attempts,
            "sign_skipped": sign_skipped, "photo_style": style,
            "photo_prompt": used_prompt, "photo_media_id": photo_id, "photo_check": check}


# Waits between tries when Hugging Face does not say when the allowance comes
# back, then every four hours. After MAX_PHOTO_WAITS tries (about a day and a
# half) the draft is failed and says so; "Retry photo" still works then.
PHOTO_WAIT_MINUTES = (30, 60, 120, 240)
MAX_PHOTO_WAITS = 10


def _park_for_photo(tmpl: WhatsAppTemplate, gen: dict, error: ImageUnavailable) -> None:
    """Keeps a draft whose copy is written until the image allowance returns."""
    from datetime import timedelta

    waits = int(gen.get("photo_waits") or 0) + 1
    gen["photo_waits"] = waits
    gen["text_photo_attempts"] = getattr(error, "text_photo_attempts", None) or gen.get("text_photo_attempts") or []
    if waits > MAX_PHOTO_WAITS:
        tmpl.status = AWAITING_APPROVAL if _usable_without_photo(tmpl) else GENERATION_FAILED
        gen.pop("photo_retry_at", None)
        gen["error"] = f"No photo after waiting {MAX_PHOTO_WAITS} times for the free image allowance. {error}"
        tmpl.generation = gen
        return
    if error.retry_after:
        delay = timedelta(seconds=error.retry_after + 120)  # a little past the stated reset
    else:
        delay = timedelta(minutes=PHOTO_WAIT_MINUTES[min(waits, len(PHOTO_WAIT_MINUTES)) - 1])
    retry_at = datetime.now(timezone.utc) + delay
    gen["photo_retry_at"] = retry_at.isoformat()
    gen["error"] = ("The text is ready. The free image allowance is used up for now, so the photo "
                    "will be made automatically when it comes back.")
    tmpl.status = PHOTO_PENDING
    tmpl.generation = gen
    logger.info(f"template_studio event=PHOTO_PENDING template_id={tmpl.template_id} "
                f"retry_at={retry_at.isoformat()} waits={waits}")


def partner_of(template_ids: List[str]) -> str:
    """The bank a round of drafts is for (they share one); SBI when they name none."""
    from src.database import SessionLocal

    db = SessionLocal()
    try:
        row = db.query(WhatsAppTemplate).filter(WhatsAppTemplate.template_id.in_(template_ids)).first()
        return bank_partners.of_template(row)
    finally:
        db.close()


def create_placeholders(db: Session, state: str, count: int, brief: Optional[str],
                        partner: Optional[str] = None) -> List[WhatsAppTemplate]:
    partner = bank_partners.normalise(partner)
    language_code = partner_copy.get(partner).default_language or creative_brief.language_for_state(state)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    rows = []
    for _ in range(count):
        short = uuid.uuid4().hex[:5]
        t = WhatsAppTemplate(
            template_id=uuid.uuid4().hex,
            name=f"{state} Studio {stamp} {short}",
            language_code=language_code,
            category="MARKETING",
            body="",
            status=GENERATING,
            origin="agent",
            target_state=state,
            # The bank it is for (29 Dec 2026); SBI's drafts carry none, as before.
            generation={"brief": brief, **({"partner": partner} if partner != bank_partners.SBI else {})},
        )
        db.add(t)
        rows.append(t)
    db.commit()
    return rows


def run_generation(template_ids: List[str], state: str, brief: Optional[str]) -> None:
    """Template Writer parent, for the drafts' bank; see _run_generation."""
    with bank_partners.using(partner_of(template_ids)):
        _run_generation(template_ids, state, brief)


def _run_generation(template_ids: List[str], state: str, brief: Optional[str]) -> None:
    """Template Writer parent: delegates text, validation and image stages.

    Placeholder rows remain the durable record. Image-unavailable drafts use
    the existing PHOTO_PENDING recovery queue; unfinished text is failed by
    the existing restart recovery so it is never silently duplicated.
    """
    from src.database import SessionLocal
    from src.services import template_workers

    parent_id = "template_writer:" + ":".join(sorted(template_ids))
    if not template_workers.claim_parent(parent_id):
        logger.info("template_studio event=DUPLICATE_PARENT_SKIPPED parent_id=%s", parent_id)
        return

    db = SessionLocal()
    try:
        rows = (db.query(WhatsAppTemplate)
                .filter(WhatsAppTemplate.template_id.in_(template_ids),
                        WhatsAppTemplate.status == GENERATING)
                .all())
        if not rows:
            return
        language_code = creative_brief.language_for_state(state)
        client = GeminiClient()

        def record_worker(worker_type, task_id, status, error=None, template_id=None):
            targets = rows if template_id is None else [r for r in rows if r.template_id == template_id]
            for row in targets:
                generation = dict(row.generation or {})
                orchestration = dict(generation.get("orchestration") or {})
                orchestration.update({"version": 1, "parent_id": parent_id,
                                      "parent_agent": "template_writer", "status": "running"})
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

        def fail_all(reason: str):
            for t in rows:
                if t.status == GENERATING:
                    t.status = GENERATION_FAILED
                    t.generation = {**(t.generation or {}), "error": reason}
            db.commit()

        started, prompt, context = time.time(), None, []
        content_task = validation_task = None
        try:
            history = _review_history(db, state)
            angles = assign_angles(len(rows), history["tried_keys"])
            plans = variety.plan(db, len(rows))
            references, performance, history = trimmed_context(
                db, approved_examples(db, language_code), template_performance(db), history)
            prompt = _copy_prompt(
                state, language_code, angles, brief, references, performance, history,
                variety.prompt_section(plans, variety.already_used(db, language_code)),
            )
            context = prompt_context(references, performance, history, brief)
            content_task = template_workers.WorkerTask(
                parent_id, "template_writer", template_workers.WorkerType.CONTENT,
                {"template_ids": list(template_ids), "state": state, "language_code": language_code,
                 "brief": brief, "angles": angles},
            )
            record_worker(content_task.worker_type, content_task.task_id, "running")
            variants = template_workers.execute(
                content_task,
                lambda _input: {"variants": _write_copy(client, prompt, angles, language_code)},
            ).output.variants
            record_worker(content_task.worker_type, content_task.task_id, "succeeded")
            validation_task = template_workers.WorkerTask(
                parent_id, "template_writer", template_workers.WorkerType.VALIDATION,
                {"count": len(variants), "language_code": language_code},
            )

            def validate_output(_input):
                results = []
                for variant in variants:
                    errors = validate_copy(variant, language_code)
                    variant["_errors"] = list(dict.fromkeys([*(variant.get("_errors") or []), *errors]))
                    results.append(errors)
                return {"results": results}

            record_worker(validation_task.worker_type, validation_task.task_id, "running")
            template_workers.execute(validation_task, validate_output)
            record_worker(validation_task.worker_type, validation_task.task_id, "succeeded")
            models = {"text": client.text_model()}
        except Exception as e:
            logger.exception("template_studio event=COPY_FAILED")
            failed_task = validation_task or content_task
            if failed_task is not None:
                record_worker(failed_task.worker_type, failed_task.task_id, "failed", str(e))
            for t in rows:
                agent_telemetry.log(db, "template_writer", "template", t.template_id, None, prompt=prompt,
                                    context=context, outcome="failed", error=str(e))
            fail_all(str(e) if isinstance(e, GeminiError) else f"Copywriting failed: {e}")
            finish_parent("failed")
            return
        took = int((time.time() - started) * 1000)

        for tmpl, variant, look in zip(rows, variants, plans):
            creative_task = None
            active_task = None
            try:
                # The copy is saved before the photo is attempted, so a photo
                # failure — no image quota, say — keeps the writing, and
                # "New photo" can finish the draft later.
                errors = variant.pop("_errors", [])
                first_errors = variant.pop("_first_errors", [])
                quality_task = template_workers.WorkerTask(
                    parent_id, "template_writer", template_workers.WorkerType.QUALITY,
                    {"template_id": tmpl.template_id},
                )
                active_task = quality_task
                record_worker(quality_task.worker_type, quality_task.task_id, "running",
                              template_id=tmpl.template_id)
                quality = template_workers.execute(
                    quality_task,
                    lambda _input: {"evaluation": evaluation(first_errors, errors)},
                ).output.evaluation
                record_worker(quality_task.worker_type, quality_task.task_id, "succeeded",
                              template_id=tmpl.template_id)
                tmpl.body = (variant.get("body") or "").strip()
                tmpl.footer = (variant.get("footer") or "").strip() or None
                # The quick replies are fixed, not written: the bot answers
                # a tap by its label. See campaign_buttons.
                tmpl.buttons = [
                    {"type": "URL", "text": (variant.get("apply_button") or "").strip(), "url": _apply_url()},
                    *campaign_buttons.quick_replies(language_code),
                ]
                tmpl.generation = {
                    **(tmpl.generation or {}),
                    "angle": variant.get("angle"),
                    "angle_key": variant.get("angle_key"),
                    "poster": variant.get("poster"),
                    "photo_scene": variant.get("photo_scene"),
                    "image_phrase": variant.get("image_phrase"),
                    "copy_warnings": errors,
                    # Read back by later rounds (past_mistakes): what the
                    # checker found first time, and the body as written, so
                    # a reviewer's edits show up as corrections.
                    "first_problems": first_errors,
                    "agent_body": tmpl.body,
                    "agent_poster": variant.get("poster"),
                    "models": models,
                    # Layout, shot, operator and message shape (variety.plan).
                    **look,
                }
                agent_telemetry.log(db, "template_writer", "template", tmpl.template_id, tmpl.body, prompt=prompt,
                                    context=context, model=models["text"], latency_ms=took,
                                    evaluation=quality)
                db.commit()

                try:
                    creative_task = template_workers.WorkerTask(
                        parent_id, "template_writer", template_workers.WorkerType.CREATIVE,
                        {"template_id": tmpl.template_id, "state": state},
                    )
                    active_task = creative_task
                    record_worker(creative_task.worker_type, creative_task.task_id, "running",
                                  template_id=tmpl.template_id)
                    header = template_workers.execute(
                        creative_task,
                        lambda _input: {"header": _make_header(client, tmpl, variant, state)},
                    ).output.header
                except ImageUnavailable as e:
                    creative_task.status = template_workers.TaskStatus.WAITING
                    record_worker(creative_task.worker_type, creative_task.task_id, "waiting", str(e),
                                  template_id=tmpl.template_id)
                    _park_for_photo(tmpl, dict(tmpl.generation), e)
                    db.commit()
                    continue
                record_worker(creative_task.worker_type, creative_task.task_id, "succeeded",
                              template_id=tmpl.template_id)
                tmpl.generation = {
                    **tmpl.generation,
                    **header,
                    "models": {**models, "image": client.last_used_image_model},
                }
                tmpl.status = AWAITING_APPROVAL
                db.commit()
                logger.info(f"template_studio event=DRAFT_READY template_id={tmpl.template_id} state={state}")
            except Exception as e:
                db.rollback()
                logger.exception(f"template_studio event=VARIANT_FAILED template_id={tmpl.template_id}")
                if active_task is not None:
                    record_worker(active_task.worker_type, active_task.task_id, "failed", str(e),
                                  template_id=tmpl.template_id)
                tmpl.status = GENERATION_FAILED
                tmpl.generation = {**(tmpl.generation or {}), "angle": variant.get("angle"),
                                   "angle_key": variant.get("angle_key"), "error": str(e)}
                db.commit()

        # Fewer variants came back than were asked for.
        fail_all("The copywriter returned fewer variants than requested")
        finish_parent("failed" if any(t.status == GENERATION_FAILED for t in rows)
                       else "waiting_photo" if any(t.status == PHOTO_PENDING for t in rows)
                       else "waiting_approval" if any(t.status == AWAITING_APPROVAL for t in rows)
                       else "failed")
    finally:
        db.close()
        template_workers.release_parent(parent_id)


def run_new_photo(template_id: str, fresh: bool = True) -> None:
    """
    Background entry point: a new photograph for a draft, same copy.

    `fresh` is a reviewer asking for another photo, which tries the sign
    again; the queue finishing a waiting draft passes False, so a sign photo
    already rejected is not made twice.
    """
    from src.database import SessionLocal

    db = SessionLocal()
    try:
        tmpl = db.query(WhatsAppTemplate).filter(WhatsAppTemplate.template_id == template_id).first()
        if not tmpl:
            return
        gen = dict(tmpl.generation or {})
        # A reviewer asking for another photo is a verdict on the current one,
        # recorded once the new one exists (the old stays if none can be made).
        replacing = image_prompts.in_review_ids(db, template_id) if fresh else []
        if fresh:
            gen.pop("text_photo_attempts", None)
            gen.pop("photo_waits", None)
        try:
            client = GeminiClient()
            gen.update(_make_header(client, tmpl, gen, tmpl.target_state))
            image_prompts.mark_ids(db, replacing, image_prompts.REPLACED)
            gen.setdefault("models", {})["image"] = client.last_used_image_model
            for key in ("error", "photo_retry_at", "photo_waits"):
                gen.pop(key, None)
            orchestration = dict(gen.get("orchestration") or {})
            if orchestration:
                workers = dict(orchestration.get("workers") or {})
                worker = dict(workers.get("creative_generation") or {})
                if worker:
                    worker["status"] = "succeeded"
                    workers["creative_generation"] = worker
                    orchestration["workers"] = workers
                orchestration["status"] = "waiting_approval"
                gen["orchestration"] = orchestration
            tmpl.generation = gen
            tmpl.status = AWAITING_APPROVAL
        except ImageUnavailable as e:
            orchestration = dict(gen.get("orchestration") or {})
            if orchestration:
                workers = dict(orchestration.get("workers") or {})
                worker = dict(workers.get("creative_generation") or {})
                if worker:
                    worker["status"] = "waiting"
                    workers["creative_generation"] = worker
                    orchestration["workers"] = workers
                orchestration["status"] = "waiting_photo"
                gen["orchestration"] = orchestration
            if tmpl.header_content:
                # It already has a usable poster; it stays in review with that.
                gen["error"] = "No new photo: the free image allowance is used up for now. Try again later."
                tmpl.generation = gen
                tmpl.status = AWAITING_APPROVAL
            else:
                _park_for_photo(tmpl, gen, e)
        except Exception as e:
            logger.exception(f"template_studio event=PHOTO_FAILED template_id={template_id}")
            orchestration = dict(gen.get("orchestration") or {})
            if orchestration:
                workers = dict(orchestration.get("workers") or {})
                worker = dict(workers.get("creative_generation") or {})
                if worker:
                    worker["status"] = "failed"
                    worker["error"] = str(e)[:500]
                    workers["creative_generation"] = worker
                    orchestration["workers"] = workers
                orchestration["status"] = "failed"
                gen["orchestration"] = orchestration
            gen["error"] = str(e)
            tmpl.generation = gen
            tmpl.status = AWAITING_APPROVAL if _usable_without_photo(tmpl) else GENERATION_FAILED
        db.commit()
    finally:
        db.close()


def apply_poster_edit(tmpl: WhatsAppTemplate, gen: dict, poster: dict) -> None:
    """
    Merge a reviewer's poster wording into `gen` and set the image again.

    The same photo is reused, so no image allowance is spent. What the agent
    first wrote is kept the first time, so past_mistakes can show it the
    corrections; drafts made before that was recorded start from here.
    """
    with bank_partners.using(bank_partners.of_generation(gen)):
        _apply_poster_edit(tmpl, gen, poster)


def _apply_poster_edit(tmpl: WhatsAppTemplate, gen: dict, poster: dict) -> None:
    if "agent_poster" not in gen and gen.get("poster"):
        gen["agent_poster"] = json.loads(json.dumps(gen["poster"]))
    merged = {**(gen.get("poster") or {}), **poster}
    if gen.get("photo_media_id"):
        photo = _read_media(gen["photo_media_id"])
        mime = "image/png" if photo[:4] == b"\x89PNG" else "image/jpeg"
        _render_into(tmpl, merged, photo, mime)
    gen["poster"] = merged


def poster_corrections(gen: dict) -> List[tuple]:
    """Poster text a reviewer changed, as (what the agent wrote, what they made it)."""
    before, after = gen.get("agent_poster") or {}, gen.get("poster") or {}
    out = []
    for key in POSTER_FIELDS:
        a, b = before.get(key), after.get(key)
        if isinstance(a, str) and isinstance(b, str) and a.strip() and a.strip() != b.strip():
            out.append((a.strip(), b.strip()))
    old_benefits = [x.get("text") for x in before.get("benefits") or [] if isinstance(x, dict)]
    new_benefits = [x.get("text") for x in after.get("benefits") or [] if isinstance(x, dict)]
    for a, b in zip(old_benefits, new_benefits):
        if a and b and a.strip() != b.strip():
            out.append((a.strip(), b.strip()))
    return out


def update_draft(db: Session, tmpl: WhatsAppTemplate, body: Optional[str], footer: Optional[str],
                 buttons: Optional[dict], poster: Optional[dict]) -> List[str]:
    """A reviewer's edit, checked against the rules of the bank the draft is for; see _update_draft."""
    with bank_partners.using(bank_partners.of_template(tmpl)):
        return _update_draft(db, tmpl, body, footer, buttons, poster)


def _update_draft(db: Session, tmpl: WhatsAppTemplate, body: Optional[str], footer: Optional[str],
                  buttons: Optional[dict], poster: Optional[dict]) -> List[str]:
    """
    Applies a reviewer's edits and re-renders the poster when its text changed.
    Returns validation problems; the edit is saved either way, so a reviewer
    can knowingly keep wording the checker dislikes.
    """
    gen = dict(tmpl.generation or {})
    if body is not None:
        tmpl.body = body.strip()
    if footer is not None:
        tmpl.footer = footer.strip() or None
    if buttons:
        current = list(tmpl.buttons or [])
        for b in current:
            # Only the Apply label is the reviewer's to change; the quick
            # replies are what the bot listens for.
            if b.get("type") == "URL" and buttons.get("apply_button"):
                b["text"] = buttons["apply_button"].strip()
        tmpl.buttons = current
    if poster:
        apply_poster_edit(tmpl, gen, poster)
    tmpl.generation = gen
    db.commit()

    buttons_now = {b.get("type"): b.get("text") for b in (tmpl.buttons or [])}
    return validate_copy({
        "angle": gen.get("angle"), "body": tmpl.body, "footer": tmpl.footer or "",
        "apply_button": buttons_now.get("URL"),
        "photo_scene": gen.get("photo_scene"), "poster": gen.get("poster") or {},
    }, tmpl.language_code)


def approve(db: Session, tmpl: WhatsAppTemplate, reviewer: str, category: str = "MARKETING") -> dict:
    """
    The reviewer's yes. This, and only this, submits an agent template to Meta.
    If Meta refuses the submission the draft stays awaiting approval, with the
    reason, so it can be edited and approved again.
    """
    from src.services.whatsapp_service import WhatsAppTemplateSubmissionService

    # Approving keeps the photo: the strongest sign a prompt worked.
    image_prompts.mark(db, tmpl.template_id, image_prompts.KEPT)
    tmpl.reviewed_by = reviewer
    tmpl.reviewed_at = datetime.now(timezone.utc)
    tmpl.review_note = None
    db.commit()

    agent_telemetry.finalize(db, agent_telemetry.TEMPLATE_AGENTS, tmpl.template_id, tmpl.body or "", reviewer)
    db.commit()
    result = WhatsAppTemplateSubmissionService(db).submit(tmpl, category=category)
    db.refresh(tmpl)
    if result["status"] != "success":
        tmpl.status = AWAITING_APPROVAL
        db.commit()
    logger.info(
        f"template_studio event=DRAFT_APPROVED template_id={tmpl.template_id} by={reviewer} "
        f"submitted={result['status']}"
    )
    return result


def reject(db: Session, tmpl: WhatsAppTemplate, reviewer: str, reason: str) -> None:
    image_prompts.mark(db, tmpl.template_id, image_prompts.DRAFT_REJECTED)
    agent_telemetry.finalize(db, agent_telemetry.TEMPLATE_AGENTS, tmpl.template_id, None, reviewer, "rejected")
    tmpl.status = REJECTED
    tmpl.review_note = reason.strip()
    tmpl.reviewed_by = reviewer
    tmpl.reviewed_at = datetime.now(timezone.utc)
    db.commit()
    logger.info(f"template_studio event=DRAFT_REJECTED template_id={tmpl.template_id} by={reviewer}")
