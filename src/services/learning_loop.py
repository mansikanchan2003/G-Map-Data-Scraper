"""
The learning loop (the team's blueprint, phase 4, 2026-10-26): what people
corrected becomes a proposed patch to the agents, which the admin accepts with
one click, after the golden set has run against it.

Proposals come from agent_runs a person corrected:
- copy_lesson: a sentence a reviewer rewrote in a template draft becomes a
  lesson for both template agents' prompts ("Write X rather than Y").
- rule_phrase: a reply the bot read as one disposition and the team recorded
  as another becomes a rule: that reply, read as the team's disposition.
- faq_review: an FAQ answer a person had to follow with their own reply is
  flagged for review. Eko's confirmed answers are never changed by a patch.

Accepted patches are kept in app_settings under learning_loop and are read by
the agents each time they act: lessons go into the copy prompts, rules are
checked before the bot's own. A rule is accepted only if the golden set's bot
suites still pass with it; any patch can be undone. Nothing here uses a
language model.
"""
import hashlib
import json
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.models.agent_runs import AgentRun
from src.models.app_setting import AppSetting

KEY = "learning_loop"
LOOKBACK_DAYS = 60
# A template correction smaller than this is a typo, not a lesson.
MIN_COPY_RATIO = 0.05
GATE_SUITES = ("reply_disposition", "trust", "bot_flow")
# The log of what was accepted, dismissed and undone is history: kept whole (up to
# this many entries, years at the team's pace) and read a page at a time (log_page).
MAX_LOG = 5000
# How often each learned item was used, where no agent run records it (reminder
# timings, Claude's learned answers): counters kept apart from the patches, so a
# counter written by the bot never races an admin's accept on the same row.
USAGE_KEY = "learning_usage"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(db: Session) -> dict:
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    try:
        return json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}


def _save(db: Session, data: dict) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    if row is None:
        row = AppSetting(key=KEY)
        db.add(row)
    # From the first save with the timeline in place, the uses runs cannot show are counted.
    data.setdefault("usage_counting_since", _now())
    if len(data.get("log") or []) > MAX_LOG:
        data["log"] = data["log"][:MAX_LOG]
    row.value = json.dumps(data)
    db.commit()


def _log(data: dict, entry: dict) -> None:
    data.setdefault("log", []).insert(0, entry)


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


# --- What the agents read --------------------------------------------------------

def lessons(db: Session) -> List[str]:
    """Accepted lessons for the template agents' prompts, newest first."""
    return [p["lesson"] for p in _load(db).get("accepted", []) if p["kind"] == "copy_lesson"]


def lesson_ids(db: Session) -> Dict[str, str]:
    """{lesson: its id}: kept as each prompt chunk's ref, so a draft records which lessons it was given."""
    return {p["lesson"]: p["id"] for p in _load(db).get("accepted", []) if p["kind"] == "copy_lesson"}


def extra_rules(db: Session) -> List[Tuple[str, str]]:
    """Accepted rules for the bot: (disposition, the reply's words), checked before its own rules."""
    return [(p["key"], p["phrase"]) for p in _load(db).get("accepted", []) if p["kind"] == "rule_phrase"]


_extra_override: Optional[List[Tuple[str, str]]] = None


def rules_in_force(db: Session) -> List[Tuple[str, str]]:
    return _extra_override if _extra_override is not None else extra_rules(db)


def learned_reading(db: Session, said: str) -> Optional[str]:
    """The disposition an accepted rule gives this reply, or None."""
    t = _norm(said)
    for key, phrase in rules_in_force(db):
        if phrase and phrase in t:
            return key
    return None


def learned_rule(db: Session, said: str) -> Optional[str]:
    """
    The id of the accepted rule that reads this reply (the first that matches, as
    learned_reading checks them), for the run's record; None when no accepted rule
    does, or while rules are being tried.
    """
    if _extra_override is not None:
        return None
    t = _norm(said)
    for p in _load(db).get("accepted", []):
        if p["kind"] == "rule_phrase" and p.get("phrase") and p["phrase"] in t:
            return p["id"]
    return None


def reading_label(key: Optional[str]) -> Optional[str]:
    """How the Reply Reader's reading of a reply is shown: its disposition's label."""
    from src.services import dispositions as dz
    if key is None:
        return None
    return "nothing (left to clarify)" if key == "clarify" else (dz.label(key) or key)


def note_use(db: Session, pid: str) -> None:
    """
    One more use of a learned item that no agent run records (a reminder sent at an
    accepted timing, a learned answer the bot gave). Written in the caller's
    transaction, never committed here; a failure never stops the bot.
    """
    try:
        with db.begin_nested():
            row = db.query(AppSetting).filter(AppSetting.key == USAGE_KEY).first()
            if row is None:
                row = AppSetting(key=USAGE_KEY)
                db.add(row)
            try:
                data = json.loads(row.value) if row.value else {}
            except ValueError:
                data = {}
            data.setdefault("since", _now())
            c = data.setdefault("counts", {}).setdefault(pid, {"n": 0})
            c["n"] += 1
            c["last_at"] = _now()
            row.value = json.dumps(data)
    except Exception:
        pass


def usage_counts(db: Session) -> dict:
    row = db.query(AppSetting).filter(AppSetting.key == USAGE_KEY).first()
    try:
        return json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}


@contextmanager
def trying(rules: List[Tuple[str, str]]) -> Iterator[None]:
    """Run with these rules in force (the gate and the playground), whatever is accepted."""
    global _extra_override
    saved = _extra_override
    _extra_override = rules
    try:
        yield
    finally:
        _extra_override = saved


# --- What the bot coach's accepted changes do (bot_coach.py) ----------------------

def timing_for(db: Session, step: Optional[str]) -> Optional[dict]:
    """The accepted reminder timing for this bot question, if any."""
    for p in _load(db).get("accepted", []):
        if p["kind"] == "nudge_timing" and p.get("step") == step:
            return p
    return None


def nudge_delay(db: Session, step: Optional[str]) -> timedelta:
    """How long after the bot's unanswered question its reminder goes: 1 hour, unless a timing was accepted."""
    p = timing_for(db, step)
    return timedelta(hours=p["hours"]) if p else timedelta(hours=1)


def accepted_variants(db: Session) -> Dict[str, List[str]]:
    """{"purpose/language": [accepted versions, oldest first]}."""
    out: Dict[str, List[str]] = {}
    for p in reversed(_load(db).get("accepted", [])):
        if p["kind"] == "nudge_variant":
            out.setdefault(f"{p['purpose']}/{p['language']}", []).append(p["text"])
    return out


def base_text(purpose: str, lang: str) -> str:
    """The reminder as written in the code, before any accepted version."""
    from src.services import bot_messages, nudge_messages
    if purpose == "bot_nudge":
        return bot_messages.HINGLISH.get("nudge", "") if lang == "hinglish" else bot_messages.text(lang, "nudge")
    return nudge_messages.text(purpose, lang)


def pick(db: Session, purpose: str, lang: str, base: str, turn: int) -> str:
    """
    The reminder to send: the original and its accepted versions taken in turn,
    by how many reminders this person has had. Fixed: the same person at the
    same turn always gets the same words.
    """
    options = [base] + accepted_variants(db).get(f"{purpose}/{lang}", [])
    return options[max(0, turn) % len(options)]


def add_coach_proposals(db: Session, found: List[dict], run: dict) -> None:
    """Keeps the coach's checked proposals until the admin decides, and a line for the run."""
    data = _load(db)
    coach = data.setdefault("coach", {"pending": [], "runs": []})
    have = {p["id"] for p in coach["pending"]} | {p["id"] for p in data.get("accepted", [])} | set(data.get("dismissed", {}))
    coach["pending"] = [p for p in found if p["id"] not in have] + coach["pending"]
    coach["runs"] = [run] + coach["runs"][:29]
    _save(db, data)


# --- Proposals -------------------------------------------------------------------

def proposals(db: Session, include_decided: bool = False) -> List[dict]:
    """
    Patches the corrections suggest, biggest first; leaving out those already
    decided (include_decided: all of them, for the history of an old decision).
    """
    from src.services import dispositions as dz, template_studio

    data = _load(db)
    decided = set() if include_decided else \
        {p["id"] for p in data.get("accepted", [])} | set(data.get("dismissed", {}))
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    out: Dict[str, dict] = {}
    runs = (db.query(AgentRun).filter(AgentRun.outcome == "edited", AgentRun.created_at >= since)
            .order_by(AgentRun.created_at.desc()).all())
    for r in runs:
        evidence = {"run_id": r.run_id, "agent": r.agent, "edit_ratio": r.edit_ratio,
                    "by": r.finalized_by, "at": r.finalized_at.isoformat() if r.finalized_at else None}
        if r.agent in ("template_writer", "business_agent") and (r.edit_ratio or 0) >= MIN_COPY_RATIO:
            for before, after in template_studio._corrections(r.output or "", r.final_output or "")[:3]:
                pid = _id("copy_lesson", _norm(before), _norm(after))
                if pid in decided or pid in out:
                    continue
                out[pid] = {"id": pid, "kind": "copy_lesson", "agent": r.agent, "before": before, "after": after,
                            "lesson": f"Write “{after}” rather than “{before}”: a reviewer corrected it.",
                            "title": "A reviewer rewrote a sentence", "weight": r.edit_ratio or 0,
                            "evidence": evidence}
        elif r.agent == "bot_reply_disposition" and r.final_output and r.prompt:
            key, phrase = r.final_output, _norm(r.prompt)[:120]
            if key not in dz.SUBS or not phrase:
                continue
            pid = _id("rule_phrase", key, phrase)
            if pid in decided or pid in out:
                continue
            was = "nothing (left to clarify)" if r.output == "clarify" else (dz.label(r.output) or r.output)
            out[pid] = {"id": pid, "kind": "rule_phrase", "agent": r.agent, "key": key, "phrase": phrase,
                        "before": f"“{r.prompt}” → {was}", "after": f"“{r.prompt}” → {dz.label(key)}",
                        "lesson": f"A reply like “{r.prompt}” means {dz.label(key)}.",
                        "title": "The team read a reply differently", "weight": 1.0, "evidence": evidence}
        elif r.agent == "bot_faq" and r.final_output:
            pid = _id("faq_review", _norm(r.prompt or ""))
            if pid in decided or pid in out:
                continue
            out[pid] = {"id": pid, "kind": "faq_review", "agent": r.agent, "before": r.output or "",
                        "after": r.final_output, "question": r.prompt,
                        "lesson": f"Review the FAQ answer to “{r.prompt}”: a person had to reply after the bot.",
                        "title": "A person followed up the bot's FAQ answer", "weight": r.edit_ratio or 0.5,
                        "evidence": evidence}
    for p in data.get("coach", {}).get("pending", []):
        if p["id"] not in decided and p["id"] not in out:
            out[p["id"]] = p
    return sorted(out.values(), key=lambda p: -p["weight"])


def _gate(rules: List[Tuple[str, str]]) -> dict:
    """
    The golden set's bot suites with these rules in force, run in a process of
    its own: the golden run swaps WhatsApp and the rest for stand-ins, which
    must never happen inside the live server.
    """
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # The child writes UTF-8 whatever the machine's code page (Windows would otherwise use cp1252).
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    try:
        done = subprocess.run([sys.executable, "-m", "src.evals.golden", "--suites", ",".join(GATE_SUITES),
                               "--rules", json.dumps(rules), "--json"], cwd=root, env=env, capture_output=True,
                              text=True, timeout=600, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return {"total": 1, "passed": 0, "failures": [{"id": "gate", "title": "The golden run took over 10 minutes",
                                                       "problems": ["Try again when the server is quieter."]}]}
    try:
        return json.loads((done.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"total": 1, "passed": 0, "failures": [{"id": "gate", "title": "The golden run did not finish",
                                                       "problems": [(done.stderr or "")[-300:]]}]}


class GateFailed(Exception):
    def __init__(self, report: dict):
        super().__init__("The golden set fails with this patch")
        self.report = report


def accept(db: Session, pid: str, by: str) -> dict:
    """Put a proposal into force. A rule must keep the golden set passing first."""
    p = next((x for x in proposals(db) if x["id"] == pid), None)
    if p is None:
        raise KeyError(pid)
    gate = None
    if p["kind"] == "rule_phrase":
        gate = _gate(extra_rules(db) + [(p["key"], p["phrase"])])
        if gate["passed"] < gate["total"]:
            raise GateFailed(gate)
    data = _load(db)
    entry = {**{k: v for k, v in p.items() if k != "weight"}, "accepted_by": by, "accepted_at": _now(),
             "gate": {"passed": gate["passed"], "total": gate["total"]} if gate else None}
    if p["kind"] == "faq_review":
        entry["lesson"] = f"Reviewed: the FAQ answer to “{p['question']}”."
    if p["kind"] == "faq_link":
        from src.services import faq_learning
        faq_learning.teach(db, p["faq_id"], p["question"])
    data["accepted"] = [entry] + data.get("accepted", [])
    _log(data, {"what": "accepted", "id": pid, "lesson": entry["lesson"], "by": by, "at": _now()})
    _save(db, data)
    return entry


def dismiss(db: Session, pid: str, by: str) -> None:
    # What was dismissed is kept with the decision, for the timeline's history.
    p = next((x for x in proposals(db) if x["id"] == pid), None)
    data = _load(db)
    data.setdefault("dismissed", {})[pid] = {"by": by, "at": _now(),
                                             **({"item": {k: v for k, v in p.items() if k != "weight"}} if p else {})}
    _log(data, {"what": "dismissed", "id": pid, "lesson": p.get("lesson") if p else None, "by": by, "at": _now()})
    _save(db, data)


def undo(db: Session, pid: str, by: str) -> None:
    data = _load(db)
    gone = [p for p in data.get("accepted", []) if p["id"] == pid]
    if not gone:
        raise KeyError(pid)
    data["accepted"] = [p for p in data.get("accepted", []) if p["id"] != pid]
    if gone[0]["kind"] == "faq_link":
        from src.services import faq_learning
        faq_learning.forget(db, gone[0]["faq_id"], gone[0]["question"])
    at = _now()
    # The whole entry is kept, so the timeline still shows what it was and what it did.
    data.setdefault("undone", []).insert(0, {**gone[0], "undone_by": by, "undone_at": at})
    _log(data, {"what": "undone", "id": pid, "lesson": gone[0].get("lesson"), "by": by, "at": at})
    _save(db, data)


def state(db: Session) -> dict:
    data = _load(db)
    log = data.get("log", [])
    return {"proposals": proposals(db), "accepted": data.get("accepted", []), "log": log[:20], "log_total": len(log),
            "coach_runs": data.get("coach", {}).get("runs", [])[:5]}


def log_page(db: Session, offset: int = 0, limit: int = 50) -> dict:
    """The whole log of decisions, newest first, a page at a time."""
    log = _load(db).get("log", [])
    return {"total": len(log), "offset": offset, "limit": limit, "entries": log[offset:offset + limit]}


def timeline(db: Session, agent: Optional[str] = None, days: int = 365, window: int = 14,
             offset: int = 0, limit: int = 50) -> dict:
    """What each agent learned, with its sources, impact and use (learning_timeline.py)."""
    from src.services import learning_timeline
    return learning_timeline.build(db, agent=agent, days=days, window=window, offset=offset, limit=limit)


# --- Playground ------------------------------------------------------------------

def try_reply(db: Session, text: str) -> dict:
    """How the bot reads a reply today, and how it would with every pending rule accepted."""
    from src.services import dispositions as dz, reply_dispositions

    def reading(rules) -> dict:
        with trying(rules):
            learned = learned_reading(db, text)
        if learned:
            return {"key": learned, "label": dz.label(learned), "by": "an accepted rule", "confidence": 0.95}
        amb = reply_dispositions.ambiguous(text)
        if amb:
            return {"key": "clarify", "label": "Left for a person to clarify",
                    "by": " or ".join(dz.label(k) for k in amb), "confidence": None}
        hit = reply_dispositions.detect(text)
        if not hit:
            return {"key": None, "label": "Not read as a disposition", "by": "no rule matched", "confidence": None}
        return {"key": hit[0], "label": dz.label(hit[0]), "by": f"“{reply_dispositions.matched_phrase(text, hit[0])}”",
                "confidence": reply_dispositions.confidence(text, hit[0])}

    pending = [(p["key"], p["phrase"]) for p in proposals(db) if p["kind"] == "rule_phrase"]
    now = extra_rules(db)
    today = reading(now)
    return {"text": text, "today": today, "with_patches": reading(now + pending), "pending_rules": len(pending),
            "bot": bot_action(db, text, today)}


def bot_action(db: Session, text: str, today: dict) -> dict:
    """
    What the bot does with this message in a chat mid-way through its
    questions, in the order onboarding_bot tries things: a disposition is only
    one of them, so "Invest" is answered from the FAQ (the user, 2026-10-26).
    """
    from src.services import agent_controls, auto_replies, eko_knowledge, onboarding_bot

    if auto_replies.is_automatic(text):
        return {"kind": "auto_reply", "title": "Their shop's auto-reply",
                "detail": "Before they start the questions: the bot sends its greeting with Interested and "
                          "Personal Guidance, once."}
    said = text.strip()
    faq = eko_knowledge.match(said) if agent_controls.is_on(db, "bot_faq") else []
    doubts = eko_knowledge.distrust(said) and agent_controls.is_on(db, "bot_faq")
    asking = "?" in said or doubts or (eko_knowledge.asks(said) and faq)
    if today.get("key") and not asking and agent_controls.is_on(db, "bot_reply_disposition"):
        if today["key"] == "clarify":
            return {"kind": "clarify", "title": "Left for a person to clarify",
                    "detail": f"Could be {today['by']}: a ticket, and they are told the team will reply."}
        return {"kind": "disposition", "title": f"Records “{today['label']}”",
                "detail": "And sends that disposition's message."}
    if doubts and "real" not in faq:
        faq = ["real"] + list(faq)
    if faq:
        answer = eko_knowledge.reply(faq, "hi", said)
        if "investment" in faq:
            answer += "\n\n" + onboarding_bot.bot_messages.HINGLISH.get(
                "invest_explained", onboarding_bot.bot_messages.text("hi", "invest_explained"))
        titles = ", ".join(eko_knowledge._BY_ID[i]["question"] for i in faq if i in eko_knowledge._BY_ID)
        return {"kind": "faq", "title": "Answers from Eko's FAQ" + (" and tells the team (trust)" if doubts else ""),
                "detail": titles, "answer": answer}
    if onboarding_bot.looks_like_question(said):
        return {"kind": "team", "title": "Leaves it for the team",
                "detail": "No confirmed answer: they are thanked, and the chat gets a ticket."}
    return {"kind": "step", "title": "Carries on with its question",
            "detail": "Not a disposition, a question or an answer it knows: the bot repeats the question it asked."}


_jobs: Dict[str, dict] = {}


def start_copy_trial(db: Session, state_name: str, instruction: str, without: List[str]) -> str:
    """Two drafts for one state: with today's prompt, and with the change. Runs in the background."""
    jid = uuid.uuid4().hex[:12]
    _jobs[jid] = {"status": "running", "state": state_name, "instruction": instruction, "without": without,
                  "started_at": _now()}
    return jid


def run_copy_trial(jid: str) -> None:
    """Background: write one variant each way and check both."""
    from src.database import SessionLocal
    from src.services import creative_brief, template_studio, variety
    from src.services.gemini_client import GeminiClient

    job = _jobs[jid]
    db = SessionLocal()
    try:
        language_code = creative_brief.language_for_state(job["state"])
        history = template_studio._review_history(db, job["state"])
        angles = template_studio.assign_angles(1, history["tried_keys"])
        plans = variety.plan(db, 1)
        section = variety.prompt_section(plans, variety.already_used(db, language_code))
        refs, perf, hist = template_studio.trimmed_context(
            db, template_studio.approved_examples(db, language_code), template_studio.template_performance(db), history)
        client = GeminiClient()

        def write(refs_, perf_, hist_, extra: str) -> dict:
            prompt = template_studio._copy_prompt(job["state"], language_code, angles, None, refs_, perf_, hist_, section)
            if extra:
                prompt += f"\n\nA CHANGE BEING TRIED (follow it): {extra}"
            v = template_studio._write_copy(client, prompt, angles, language_code)[0]
            v.pop("_first_errors", None)
            errors = v.pop("_errors", [])
            return {"body": v.get("body"), "angle": v.get("angle"), "problems": errors,
                    "prompt_tokens": -(-len(prompt) // 4)}

        a = write(refs, perf, hist, "")
        h2 = dict(hist)
        if "rejected_draft" in job["without"]:
            h2["rejected"] = []
        if "past_mistake" in job["without"]:
            h2["mistakes"] = []
        if "growth_goal" in job["without"]:
            h2["growth"] = None
        b = write([] if "approved_example" in job["without"] else refs,
                  [] if "performance" in job["without"] else perf, h2, job["instruction"])
        job.update(status="done", today=a, changed=b, finished_at=_now())
    except Exception as e:
        job.update(status="failed", error=str(e)[:300], finished_at=_now())
    finally:
        db.close()


def copy_trial(jid: str) -> Optional[dict]:
    return _jobs.get(jid)
