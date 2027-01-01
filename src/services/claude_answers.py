"""
Claude answers the questions the bot cannot (the user, 19 Nov 2026), and the bot learns them.

The bot answers from Eko's confirmed FAQ first; only a question it has no answer for reaches
Claude, so Claude is asked rarely. That question is already a ticket for the team. A host
script on the server (scripts/run_claude_answers.sh, every minute) takes the waiting ones out
(`python -m src.services.claude_answers pending`), asks Mansi's own Claude CLI on the server
(`claude -p`, no tools, one turn, the way the bot coach runs), and hands each answer back
(`python -m src.services.claude_answers answer`). No login or key of hers is inside the app.

What goes out: the question with names, numbers and emails taken out, the person's language
and which programme they are in (SBI, ESAF or HDFC), and Eko's confirmed facts. Nothing else.

An answer is kept only if it is sound: Claude says it can answer, and it keeps Eko's word
rules (eko_knowledge.vocabulary_problems: never "zero investment", no commission figures...).

Claude never writes to anyone itself (11 Dec 2026, SBI audit AGM-F07): a sound answer is a
DRAFT on the ticket, shown in the Inbox. A person reads it, may edit it, and sends it
(send_draft) or discards it. Only then is the ticket solved, by that person, and the answer
they sent joins the learning loop as an accepted entry, approved by them: the next time
someone asks the same question, in other words too, the bot sends that approved answer
itself (same matching as "Teach the bot"). Undoing the entry in the learning loop stops that.

Since 1 Jan 2027 more questions left with the team get a draft (SOURCES): a chat whose bot is
paused, a chat no campaign brought that is already with the team (the programme is then not
known, and Claude is told so), and a Kiosk-website lead who asked for the team or had a problem
when the message also asks a real question. A question that can no longer reach Claude (older
than WAIT, the WhatsApp window closed, solved first) leaves "waiting" for "left" (expire_waits).
The Agent quality page shows the counts (stats, /api/v1/agents/claude-answers).

AGENT switch "claude_answers" on the Agent quality page turns it off.
"""
import json
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

AGENT = "claude_answers"
BY = "claude_cli"
LABEL = "Claude CLI"
KIND = "claude_answer"
# A question waits this long for Claude; after that it is the team's alone.
WAIT = timedelta(hours=6)
# WhatsApp lets us write freely for 24 hours after their message.
WINDOW = timedelta(hours=23)
MAX_ANSWER_CHARS = 900
LANGS = ("en", "hi", "hinglish", "gu", "mr", "pa", "bn", "ta", "te", "kn", "ml", "or")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(v: Optional[str]) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(v) if v else None
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc) if d and d.tzinfo is None else d


# --- Learned answers: the bot gives them itself ---------------------------------------

def learned(db: Session) -> List[dict]:
    from src.services import learning_loop
    return [p for p in learning_loop._load(db).get("accepted", []) if p.get("kind") == KIND]


def _share(a: str, b: str) -> float:
    """How much two questions say the same thing, by the words that matter (eko_knowledge's matching)."""
    from src.services import eko_knowledge as ek
    aw, bw = ek._words(a), ek._words(b)
    said = ek._content(aw, [ek._sound(w) for w in aw])
    known = ek._content(bw, [ek._sound(w) for w in bw])
    if len(said) < 2 or len(known) < 2:
        return 0.0
    hits = [p for p, _ in known if any(ek._same(p, w, s) for w, s in said)]
    if len(hits) < 2 or all(h in ek._QUESTION_WORDS for h in hits):
        return 0.0
    return len(hits) / max(len(known), len(said))


def match(db: Session, said: str) -> Optional[dict]:
    """The learned answer whose question this one nearly repeats; None when none is clear."""
    scored = []
    for entry in learned(db):
        best = max([_share(said, q) for q in [entry.get("question", "")] + entry.get("also", [])] or [0.0])
        if best >= 0.6:
            scored.append((best, entry))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[1][0] > scored[0][0] - 0.1 and scored[1][1]["id"] != scored[0][1]["id"]:
        return None   # two answers about as close: better a person than a guess
    return scored[0][1]


def answer_in(entry: dict, lang: str, said: str = "") -> str:
    """
    The learned answer in the person's own language; "" when Claude has not given it in that
    language yet (19 Nov 2026): then Claude is asked again, never the wrong language sent.
    """
    from src.services import eko_knowledge as ek
    answers = entry.get("answers") or {}
    if lang == "hi" and said and ek._LATIN.search(said) and not re.search(r"[ऀ-ॿ]", said):
        return answers.get("hinglish") or ""
    return answers.get(lang) or ""


def remember_wording(db: Session, entry_id: str, said: str) -> None:
    """Another way of asking it, kept with the answer (at most 20)."""
    from src.services import learning_loop
    data = learning_loop._load(db)
    for p in data.get("accepted", []):
        if p.get("id") == entry_id:
            also = p.setdefault("also", [])
            q = " ".join((said or "").split())[:300]
            if q and q not in also and q != p.get("question") and len(also) < 20:
                also.append(q)
                learning_loop._save(db, data)
            return


# --- Asking Claude ---------------------------------------------------------------------

def on(db: Session) -> bool:
    from src.services import agent_controls
    return agent_controls.is_on(db, AGENT)


# Where a question for Claude came from (1 Jan 2027), shown on the draft in the Inbox and counted
# on the Agent quality page. Only a label: no name, number or words of theirs.
SOURCES = {
    "bot": "The bot could not answer it",
    "bot_paused": "Asked while the bot was paused in this chat",
    "not_campaign": "A chat not from a campaign, already with the team",
    "website": "A Kiosk-website lead's question",
    "website_paused": "A Kiosk-website lead, while the bot was paused",
    "website_team": "A Kiosk-website lead who asked for the team",
    "website_upset": "A Kiosk-website lead who had a problem",
}
# The programme of a chat no campaign brought: Claude is told it is not known.
UNKNOWN = "unknown"

# Words that ask something for real. bot_messages.QUESTION_WORDS also counts "can", "help",
# "know", "call"-like requests and the length of a message: right for leaving a chat with the
# team, too loose to tell "please call me" from a question Claude could draft an answer for.
_WEAK_WORDS = {
    "can", "could", "will", "is", "are", "do", "does", "ask", "question", "questions", "query",
    "doubt", "doubts", "help", "explain", "know", "details", "puchna", "poochna", "puchhna", "puchni",
    "poochni", "puchne", "poochne", "puchhne", "puchh", "pooch", "sawal", "sawaal", "jaanna", "janna",
    "jankari", "jaankari", "samjhao", "batao", "bataiye", "madad", "पूछना", "पूछनी", "पूछने", "पूछ",
    "सवाल", "प्रश्न", "जानना", "जानकारी", "समझाइए", "बताइए", "बताओ", "मदद", "પૂછવું", "પ્રશ્ન", "સવાલ",
    "જાણવું", "માહિતી", "મદદ", "ਪੁੱਛਣਾ", "ਸਵਾਲ", "ਜਾਣਨਾ", "ਜਾਣਕਾਰੀ", "ਮਦਦ",
    # Marathi's "why" is Hindi's "of".
    "का",
}


def real_question(said: Optional[str]) -> bool:
    """
    Whether a message asks something Claude could answer, beyond asking for a person: a
    question word such as what, how, kitna, kya or कब ("call me" and "talk to someone" are not).
    """
    from src.services.bot_messages import QUESTION_WORDS
    words = re.findall(r"[\w'\u0900-\u0DFF]+", (said or "").lower())
    return any(w in QUESTION_WORDS and w not in _WEAK_WORDS for w in words)


def ask(db: Session, conv, said: str, lang: str, learned_id: Optional[str] = None, *,
        source: str = "bot", programme: Optional[str] = None) -> None:
    """
    A question the bot could not answer, already a ticket: queued for Claude. `learned_id` is
    a learned answer that has no version in this language yet: Claude's reply is added to it.
    `source` says where it came from (SOURCES); `programme` overrides the chat's own (a
    website lead's bank, or UNKNOWN for a chat no campaign brought).
    """
    from src.services import bot_coach, handover
    if not on(db) or not (said or "").strip():
        return
    names = [n for n in (conv.profile_name or "").split() if len(n) > 2]
    conv.bot_data = {**(conv.bot_data or {}), "claude_ask": {
        "id": uuid.uuid4().hex[:16], "question": bot_coach.redact(said, names)[:600], "lang": lang,
        "programme": programme or handover.programme(conv), "at": _now().isoformat(), "state": "waiting",
        "learned_id": learned_id, "source": source if source in SOURCES else "bot"}}
    flag_modified(conv, "bot_data")


def ask_if_question(db: Session, conv, said: Optional[str], lang: str, *, voice: bool = False,
                    source: str = "bot", programme: Optional[str] = None, strict: bool = False) -> bool:
    """
    A question left for a person also goes to Claude for a draft (1 Jan 2027): typed text only
    (a voice transcript can be wrong), and only a question. `strict` asks for a real question
    (real_question), for a message that mainly asks for a person. True if queued.
    """
    from src.services.onboarding_bot import looks_like_question
    said = (said or "").strip()
    if voice or not said or not on(db):
        return False
    if not (real_question(said) if strict else looks_like_question(said)):
        return False
    ask(db, conv, said, lang, source=source, programme=programme)
    return True


RULES = """RULES (Eko's, never break them):
- SBI CSP (Kiosk Operator): an investment of ₹3–5 lakh depending on location; the money stays the operator's own, in their e-wallet, used to serve customers. Eko delivers and sets up the devices, trains them, and an SBI branch is attached.
- ESAF Small Finance Bank's banking agent is for people who cannot invest for SBI: ₹2,100 registration (mandatory); a Micro ATM costs ₹1,300 + GST only if they take one. Say "koi bada investment nahi" (no big investment), never "zero investment". Only for 10th pass or above.
- HDFC Bank Customer Service Point (CSP), in Himachal Pradesh's villages: never give an investment, fee or earnings figure for HDFC; the team confirms those on a call.
- Never give commission figures or monthly earnings numbers. Never promise approval, a branch or a date.
- Never ask for Aadhaar, PAN or bank details in the chat: documents go through the upload link the bot sends.
- Do not invent facts. If the facts below do not answer it, or it needs a person (a complaint, their own case, money already paid), set can_answer to false."""


def _programme_line(programme: Optional[str]) -> str:
    if programme == UNKNOWN:
        # A chat no campaign brought (1 Jan 2027): we do not know what they came for.
        return ("Which programme they are in is NOT known (they did not come from one of our campaigns). Answer "
                "only with general facts about Eko that are true for every programme, and never give a figure "
                "for one programme as if it were theirs; if the answer depends on the programme, set can_answer "
                "to false.")
    return f"They are in the { {'esaf': 'ESAF', 'hdfc': 'HDFC Bank CSP'}.get(programme, 'SBI') } flow."


def prompt(item: dict) -> str:
    from src.services import eko_knowledge as ek
    faq = "\n".join(f"- {f['question']} → {f['answer'].get('en') or f['answer'].get('hinglish')}" for f in ek.FAQ)
    lang = item.get("lang") or "hi"
    return f"""You answer one WhatsApp question for Eko India Financial Services. The person may become an Eko Kiosk Operator and open an SBI Customer Service Point (CSP), or, if they cannot invest, an ESAF Small Finance Bank banking agent. {_programme_line(item.get("programme"))} Eko's WhatsApp bot could not answer this question, so you answer it.

{RULES}

EKO'S CONFIRMED FACTS (use only these):
{faq}

THE QUESTION (language code: {lang}; "hinglish" means Hindi in Latin letters):
{item.get("question")}

Reply with ONLY a JSON object, no other text. "answer" is the one message they will get. "answers" is the same
answer in every language the bot speaks, kept so the bot can answer this question itself next time, in whatever
language it is asked:
{{"can_answer": true or false, "answer": "the reply in the person's own language and script, warm and polite, plain WhatsApp text, under 80 words", "answers": {{"en": "English", "hi": "Hindi (Devanagari)", "hinglish": "Hindi in Latin letters", "gu": "Gujarati", "pa": "Punjabi (Gurmukhi)", "mr": "Marathi", "bn": "Bengali", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "or": "Odia"}}, "why": "if can_answer is false, why"}}"""


# Claude is used for one thing only (the user, 19 Nov 2026, after a retry loop used up her limit):
# a question not in the bot's knowledge. At most PER_RUN a run, and within DISHA's share of her plan
# (claude_budget: per 5 hours and per day, 2 Dec 2026); a question that fails is left with the team,
# never asked again.
PER_RUN = 3
PER_DAY = 40


def pending(db: Session) -> List[dict]:
    """The questions waiting for Claude, each with its prompt: nothing else goes to Claude."""
    return pending_questions(db)


def asked_today(db: Session) -> int:
    from src.models.inbox import WhatsAppConversation
    today = _now().date()
    n = 0
    for conv in db.query(WhatsAppConversation).all():
        a = (conv.bot_data or {}).get("claude_ask") or {}
        done = _iso(a.get("drafted_at") or a.get("answered_at") or a.get("left_at"))
        # A wait that ran out (expire_waits) never reached Claude: not counted.
        if a.get("state") in ("draft", "answered", "left") and not a.get("expired") and done and done.date() == today:
            n += 1
    return n


def _why_not_sendable(db: Session, conv, a: dict, now: datetime) -> Optional[str]:
    """Why a waiting question can never be sent to Claude now; None while it still can."""
    from src.services import tickets
    at = _iso(a.get("at"))
    last_in = conv.last_inbound_at
    last_in = last_in.replace(tzinfo=timezone.utc) if last_in and last_in.tzinfo is None else last_in
    if not at or now - at > WAIT:
        return f"Not answered by Claude within {int(WAIT.total_seconds() // 3600)} hours: left with the team"
    if not last_in or now - last_in > WINDOW:
        return "WhatsApp's 24-hour window closed before Claude answered: left with the team"
    if not conv.needs_attention or not tickets.open_ticket(db, conv.phone):
        return "A person answered it first"
    return None


def expire_waits(db: Session, now: Optional[datetime] = None) -> int:
    """
    A question that can no longer reach Claude (older than WAIT, the WhatsApp window closed,
    or the ticket solved first) is moved from "waiting" to "left", with left_at and why, so it
    never sits as "waiting" for ever (1 Jan 2027: one had waited since 20 Nov) and the team
    sees Claude did not answer it. Idempotent: only "waiting" ones move. Returns how many.
    """
    from src.models.inbox import WhatsAppConversation
    now = now or _now()
    moved = 0
    for conv in db.query(WhatsAppConversation).all():
        a = (conv.bot_data or {}).get("claude_ask")
        if not isinstance(a, dict) or a.get("state") != "waiting":
            continue
        why = _why_not_sendable(db, conv, a, now)
        if why is None:
            continue
        conv.bot_data = {**conv.bot_data, "claude_ask": {**a, "state": "left", "why": why[:300],
                                                         "left_at": now.isoformat(), "expired": True}}
        flag_modified(conv, "bot_data")
        moved += 1
    if moved:
        db.commit()
    return moved


def pending_questions(db: Session) -> List[dict]:
    """The questions waiting for Claude, each with its prompt."""
    from src.models.inbox import WhatsAppConversation
    # First, the waits that ran out leave "waiting" (also with the switch off or no room left).
    expire_waits(db)
    if not on(db):
        return []
    from src.services import claude_budget
    room = min(PER_RUN, PER_DAY - asked_today(db), claude_budget.room(db))
    if room <= 0:
        return []
    out = []
    now = _now()
    for conv in db.query(WhatsAppConversation).filter(WhatsAppConversation.needs_attention.is_(True)).all():
        if len(out) >= room:
            break
        a = (conv.bot_data or {}).get("claude_ask")
        if not a or a.get("state") != "waiting":
            continue
        if _why_not_sendable(db, conv, a, now) is not None:
            continue
        from src.services import template_workers
        task = template_workers.WorkerTask(
            parent_id=f"claude_answers:{a['id']}", parent_agent=AGENT,
            worker_type=template_workers.WorkerType.CLAUDE_CONTENT,
            input={"ask_id": a["id"], "prompt": prompt(a), "timeout_seconds": 180},
            task_id=a["id"],
        )
        out.append({"id": a["id"], "prompt": task.input.prompt,
                    "worker_task": {"task_id": task.task_id, "parent_id": task.parent_id,
                                    "parent_agent": task.parent_agent,
                                    "worker_type": task.worker_type.value,
                                    "status": task.status.value, "attempt": task.attempt,
                                    "max_attempts": task.max_attempts,
                                    "input": task.input.model_dump()}})
    return out


def _parse(text: str) -> dict:
    from src.services import bot_coach
    try:
        outer = json.loads(text)
        if isinstance(outer, dict) and isinstance(outer.get("result"), str):
            text = outer["result"]
        elif isinstance(outer, dict) and "can_answer" in outer:
            return outer
    except ValueError:
        pass
    return bot_coach._json_in(text)


def _validate_worker_response(raw_response: str, a: dict) -> dict:
    """Deterministic checks for one returned answer; never sends or persists it."""
    from src.services import eko_knowledge as ek
    try:
        got = _parse(raw_response)
    except Exception:
        return {"valid": False, "why": "Claude's reply was not readable"}
    answer = " ".join(str(got.get("answer") or "").split(" ")).strip()
    if not got.get("can_answer") or not answer:
        return {"valid": False, "why": f"Claude could not answer: {got.get('why') or 'no answer'}"}
    if len(answer) > MAX_ANSWER_CHARS:
        return {"valid": False, "why": "Claude's answer was too long"}
    given = got.get("answers") if isinstance(got.get("answers"), dict) else {}
    given = {**{"en": got.get("answer_en"), "hi": got.get("answer_hi"),
                "hinglish": got.get("answer_hinglish")}, **given}
    answers = {k: " ".join(str(v).split()) for k, v in given.items()
               if k in LANGS and v and str(v).strip() and len(str(v)) <= MAX_ANSWER_CHARS}
    lang = a.get("lang") if a.get("lang") in LANGS else "hi"
    answers[lang] = answer
    problems = [problem for text in answers.values() for problem in ek.vocabulary_problems(text)]
    if problems:
        return {"valid": False,
                "why": "Claude's answer broke Eko's word rules: " + "; ".join(problems[:3])}
    return {"valid": True, "answer": answer, "answers": answers}


def ingest(db: Session, ask_id: str, claude_output: str) -> dict:
    """Accept one host-worker result, validate it, then save a human-reviewed draft or leave it."""
    # Every call is counted against DISHA's share of the plan, whatever came of it.
    from src.services import claude_budget
    claude_budget.record(db, "question" if not ask_id.startswith(("dcplan:", INTEREST_PREFIX)) else ask_id.split(":")[0],
                         claude_output)
    if ask_id.startswith(INTEREST_PREFIX):
        return interest_ingest(db, ask_id, claude_output)
    if ask_id.startswith("dcplan:"):
        from src.services import dc_visit
        return {"id": ask_id, **dc_visit.plan_ingest(db, claude_output)}
    from src.models.inbox import WhatsAppConversation
    from src.services import tickets

    conv = next((c for c in db.query(WhatsAppConversation).filter(WhatsAppConversation.needs_attention.is_(True)).all()
                 if (((c.bot_data or {}).get("claude_ask") or {}).get("id") == ask_id
                     and ((c.bot_data or {}).get("claude_ask") or {}).get("state") == "waiting")), None)
    if conv is None:
        return {"id": ask_id, "done": False, "why": "no longer waiting (a person answered, or it was solved)"}
    a = dict(conv.bot_data["claude_ask"])
    from src.services import template_workers
    parent_id = f"claude_answers:{ask_id}"
    content_task = template_workers.WorkerTask(
        parent_id, AGENT, template_workers.WorkerType.CLAUDE_CONTENT,
        {"ask_id": ask_id, "prompt": prompt(a), "timeout_seconds": 180}, task_id=ask_id,
    )
    worker_error = None
    try:
        outer = json.loads(claude_output)
        if isinstance(outer, dict):
            worker_error = outer.get("worker_error")
    except (TypeError, ValueError):
        pass
    content = template_workers.accept_external_result(
        content_task, {"raw_response": claude_output, "worker_error": worker_error})
    validation_task = template_workers.WorkerTask(
        parent_id, AGENT, template_workers.WorkerType.CLAUDE_VALIDATION,
        {"ask_id": ask_id, "raw_response": content.output.raw_response},
    )

    def record_orchestration(status: str, why: Optional[str] = None) -> None:
        orchestration = {"version": 1, "parent_id": parent_id, "parent_agent": AGENT, "status": status,
                         "workers": {
                             template_workers.WorkerType.CLAUDE_CONTENT.value:
                                 {"task_id": content_task.task_id, "status": content_task.status.value},
                             template_workers.WorkerType.CLAUDE_VALIDATION.value:
                                 {"task_id": validation_task.task_id, "status": validation_task.status.value},
                         }}
        if why:
            orchestration["error"] = why[:300]
        a["orchestration"] = orchestration

    def leave(why: str) -> dict:
        a.update(state="left", why=why[:300], left_at=_now().isoformat())
        record_orchestration("left", why)
        conv.bot_data = {**conv.bot_data, "claude_ask": a}
        flag_modified(conv, "bot_data")
        db.commit()
        return {"id": ask_id, "done": False, "why": why}

    try:
        checked = template_workers.execute(
            validation_task,
            lambda task_input: _validate_worker_response(task_input.raw_response, a),
        ).output
    except Exception:
        return leave("Claude's reply could not be validated")
    if not checked.valid:
        return leave(checked.why or "Claude's reply was not readable")
    answer, answers = checked.answer or "", checked.answers
    if not tickets.open_ticket(db, conv.phone):
        validation_task.status = template_workers.TaskStatus.FAILED
        validation_task.error_kind = template_workers.ErrorKind.VALIDATION
        return leave("the ticket was already solved")

    # A draft for the team, never sent by Claude (AGM-F07).
    a.update(state="draft", answer=answer, answers=answers, drafted_at=_now().isoformat())
    record_orchestration("waiting_approval")
    conv.bot_data = {**conv.bot_data, "claude_ask": a}
    flag_modified(conv, "bot_data")
    db.commit()
    return {"id": ask_id, "done": True, "draft": True}


# --- How Claude answers are doing, for the Agent quality page (1 Jan 2027) -----------------

# A ticket whose question is not one Claude could take: a file, documents, a voice note...
_NOT_FOR_CLAUDE = ("Documents uploaded", "Unsafe file blocked", "Could not give a usable PIN", "Voice note",
                   "Clarify:", "Sent a file in the chat", "Call this lead", "Wants the District Coordinator")
IST = timezone(timedelta(hours=5, minutes=30))


def stats(db: Session, now: Optional[datetime] = None) -> dict:
    """
    Counts only, no names, numbers or words: questions asked to Claude (today, last 7 days),
    drafts made, drafts a person sent, questions left unanswered, those waiting now, and
    questions left for the team in the last 7 days. From each chat's claude_ask (its latest
    question), the tickets and claude_budget. `warning` when questions were left for the team
    in the last 7 days but none went to Claude.
    """
    from src.models.inbox import AttentionTicket, WhatsAppConversation
    from src.services import claude_budget
    from src.services.onboarding_bot import looks_like_question
    now = now or _now()
    today = now.astimezone(IST).date()
    week_ago = now - timedelta(days=7)

    def window(v):
        d = _iso(v)
        if d is None:
            return None, None
        return d.astimezone(IST).date() == today, d >= week_ago

    counts = {k: {"today": 0, "week": 0} for k in ("asked", "drafts", "sent", "left", "expired")}
    by_source: Dict[str, int] = {}
    waiting = 0
    for conv in db.query(WhatsAppConversation).all():
        a = (conv.bot_data or {}).get("claude_ask")
        if not isinstance(a, dict):
            continue
        state = a.get("state")
        if state == "waiting":
            waiting += 1
        stamps = {"asked": a.get("at"), "drafts": a.get("drafted_at"),
                  "sent": a.get("answered_at") if state == "answered" else None,
                  "left": a.get("left_at") if state == "left" else None,
                  "expired": a.get("left_at") if state == "left" and a.get("expired") else None}
        for key, stamp in stamps.items():
            is_today, in_week = window(stamp)
            if in_week:
                counts[key]["week"] += 1
                counts[key]["today"] += 1 if is_today else 0
        if window(a.get("at"))[1]:
            src = a.get("source") if a.get("source") in SOURCES else "bot"
            by_source[src] = by_source.get(src, 0) + 1

    left_for_team = reused = 0
    for t in db.query(AttentionTicket).filter(AttentionTicket.raised_at >= week_ago).all():
        if t.resolved_by == BY:
            reused += 1          # a learned answer of Claude's, given by the bot itself
            continue
        if t.resolved_by == "bot":
            continue
        q = (t.question or "").strip()
        if q and not q.startswith(_NOT_FOR_CLAUDE) and looks_like_question(q):
            left_for_team += 1
    budget = claude_budget.summary(db)
    return {
        "on": on(db), "asked": counts["asked"], "drafts": counts["drafts"], "sent": counts["sent"],
        "left": counts["left"], "expired": counts["expired"], "waiting": waiting,
        "left_for_team_week": left_for_team, "reused_week": reused,
        "by_source": [{"source": k, "label": SOURCES[k], "count": v}
                      for k, v in sorted(by_source.items(), key=lambda kv: -kv[1])],
        "budget": {"questions_today": budget["today_ist"]["by_kind"].get("question", 0),
                   "calls_today": budget["today_ist"]["calls"], "per_day": budget["limits"]["per_day"],
                   "room_now": budget["room_now"]},
        "limits": {"per_run": PER_RUN, "per_day": PER_DAY, "wait_hours": int(WAIT.total_seconds() // 3600)},
        "warning": left_for_team > 0 and counts["asked"]["week"] == 0,
    }


def draft_of(conv) -> Optional[dict]:
    a = (conv.bot_data or {}).get("claude_ask") or {}
    return a if a.get("state") == "draft" else None


def send_draft(db: Session, conv, by: str, text: Optional[str] = None) -> dict:
    """A person sends Claude's draft (as it is, or edited): the ticket is solved by them and the bot learns it."""
    from src.services import eko_knowledge as ek, onboarding_bot as bot, tickets
    a = draft_of(conv)
    if a is None:
        raise ValueError("There is no answer from Claude waiting here.")
    answer = " ".join((text if text is not None else a.get("answer") or "").split())
    if not answer:
        raise ValueError("The answer is empty.")
    if len(answer) > MAX_ANSWER_CHARS:
        raise ValueError(f"Keep the answer under {MAX_ANSWER_CHARS} characters.")
    problems = ek.vocabulary_problems(answer)
    if problems:
        raise ValueError("This breaks Eko's word rules: " + "; ".join(problems[:3]))
    msg = bot._say(db, conv, answer)
    if getattr(msg, "status", None) == "FAILED":
        db.commit()
        raise ValueError(f"WhatsApp did not take it: {msg.error_reason or 'unknown reason'}")
    answers = dict(a.get("answers") or {})
    lang = a.get("lang") if a.get("lang") in LANGS else "hi"
    edited = answer != a.get("answer")
    answers[lang] = answer
    if edited:
        # The other languages were Claude's versions of the old wording: only what was sent is kept.
        answers = {lang: answer}
    ticket = tickets.resolve(db, conv.phone, by)
    if ticket is not None:
        ticket.bot_answer = answer
    conv.needs_attention = False
    conv.attention_resolved_by, conv.attention_resolved_at = by, _now()
    a.update(state="answered", answered_at=_now().isoformat(), sent_by=by, edited=edited)
    conv.bot_data = {**conv.bot_data, "claude_ask": a}
    flag_modified(conv, "bot_data")
    db.commit()
    _learn(db, a, answer, answers, by, ticket)
    return {"sent": True, "edited": edited, "ticket": ticket.ticket_id if ticket is not None else None}


def discard_draft(db: Session, conv, by: str) -> None:
    """A person drops Claude's draft; the ticket stays with the team."""
    a = draft_of(conv)
    if a is None:
        raise ValueError("There is no answer from Claude waiting here.")
    a.update(state="left", why=f"discarded by {by}"[:300], left_at=_now().isoformat())
    conv.bot_data = {**conv.bot_data, "claude_ask": a}
    flag_modified(conv, "bot_data")
    db.commit()


def _learn(db: Session, a: dict, answer: str, answers: dict, by: str, ticket) -> None:
    """The answer a person approved joins the learning loop, so the bot gives it next time."""
    from src.services import learning_loop
    data = learning_loop._load(db)
    known = next((p for p in data.get("accepted", []) if p.get("id") == a.get("learned_id")), None)
    if known is not None:
        # The same question in another language: its answer joins the one already learned.
        known.setdefault("answers", {}).update({k: v for k, v in answers.items() if k not in known["answers"]})
        learning_loop._save(db, data)
        return
    eid = learning_loop._id(KIND, learning_loop._norm(a["question"]))
    if not any(p.get("id") == eid for p in data.get("accepted", [])):
        entry = {"id": eid, "kind": KIND, "agent": AGENT, "question": a["question"], "lang": a.get("lang"),
                 "answers": answers, "programme": a.get("programme"), "title": "Claude CLI answered a new question",
                 "lesson": f"Asked “{a['question'][:160]}”, the bot now answers: “{answer[:200]}”",
                 "before": a["question"], "after": answer, "accepted_by": by, "accepted_at": _now().isoformat(),
                 "drafted_by": LABEL, "ticket_id": ticket.ticket_id if ticket is not None else None}
        data["accepted"] = [entry] + data.get("accepted", [])
        data.setdefault("log", []).insert(0, {"what": "learned", "id": eid, "lesson": entry["lesson"], "by": by,
                                              "at": _now().isoformat()})
        learning_loop._save(db, data)


# --- How interested someone is, after our nudges went unanswered (19 Nov 2026) --------------
#
# After NUDGES_BEFORE_RATING of the bot's messages since their last reply, Claude reads the
# chat (names and numbers taken out) and rates their interest: high, medium, low or not
# interested, with one line why. Shown on the Applications tab and in the chat. Rated again
# when they write or after another nudge. A label only: nothing is sent, no disposition is set.

INTEREST_PREFIX = "int:"
NUDGES_BEFORE_RATING = 3
INTEREST_LEVELS = ("high", "medium", "low", "not_interested")
INTEREST_PER_RUN = 15
# The bot's own reply right after theirs is not a nudge.
REPLY_GAP = timedelta(minutes=10)


def _aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def nudges_since_reply(messages: list) -> int:
    """Our messages after their last one, leaving out the bot's immediate reply."""
    last_in = max((_aware(m.created_at) for m in messages if m.direction == "IN"), default=None)
    outs = [_aware(m.created_at) for m in messages if m.direction == "OUT" and m.created_at is not None]
    if last_in is None:
        return 0
    return sum(1 for at in outs if at > last_in + REPLY_GAP)


def _interest_brief(conv, messages: list) -> str:
    from src.services import bot_coach, handover
    from src.services import onboarding_bot as bot
    names = [n for n in (conv.profile_name or "").split() if len(n) > 2]
    lines = []
    for m in messages[-16:]:
        text = (m.body or "").strip() or (m.payload or {}).get("transcript") or f"[{m.kind}]"
        who = "THEM" if m.direction == "IN" else "US"
        lines.append(f"{who}: {bot_coach.redact(text, names)[:240]}")
    step = bot.STEP_LABELS.get(conv.bot_step, conv.bot_step or "not started")
    return f"""You judge how interested a person is in becoming an Eko Kiosk Operator ({ {"esaf": "ESAF banking agent", "hdfc": "HDFC Bank Customer Service Point"}.get(handover.programme(conv), "SBI Customer Service Point") }), from their WhatsApp chat with Eko. We have sent them {nudges_since_reply(messages)} messages since their last reply. Where they stopped in our questions: {step}.

THE CHAT, oldest first (THEM = the person, US = Eko and its bot; names and numbers removed):
{chr(10).join(lines)}

Judge mostly from THEIR last messages and how they stopped. Reply with ONLY a JSON object:
{{"level": "high" | "medium" | "low" | "not_interested", "reason": "one plain English line, under 20 words, why"}}"""


def interest_pending(db: Session) -> List[dict]:
    from src.models.inbox import WhatsAppConversation, WhatsAppMessage
    from src.services import applications
    if not on(db):
        return []
    out = []
    convs = [c for c in db.query(WhatsAppConversation).filter(WhatsAppConversation.bot_step.isnot(None)).all()
             if applications.is_application(c) and not c.documents_submitted_at]
    for conv in convs:
        messages = (db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == conv.phone)
                    .order_by(WhatsAppMessage.created_at).all())
        if nudges_since_reply(messages) < NUDGES_BEFORE_RATING or not messages:
            continue
        latest = _aware(messages[-1].created_at)
        held = (conv.bot_data or {}).get("interest") or {}
        if held.get("basis_at") and _iso(held["basis_at"]) and _iso(held["basis_at"]) >= latest:
            continue          # rated on these very messages
        out.append({"id": f"{INTEREST_PREFIX}{conv.phone.lstrip('+')}:{int(latest.timestamp())}",
                    "prompt": _interest_brief(conv, messages)})
        if len(out) >= INTEREST_PER_RUN:
            break
    return out


def interest_ingest(db: Session, ask_id: str, claude_output: str) -> dict:
    from src.models.inbox import WhatsAppConversation
    try:
        _, digits, stamp = ask_id.split(":")
    except ValueError:
        return {"id": ask_id, "done": False, "why": "not an interest id"}
    conv = db.get(WhatsAppConversation, "+" + digits) or db.get(WhatsAppConversation, digits)
    if conv is None:
        return {"id": ask_id, "done": False, "why": "no such chat"}
    try:
        got = _parse(claude_output)
    except Exception:
        return {"id": ask_id, "done": False, "why": "Claude's reply was not readable"}
    level = str(got.get("level") or "").strip().lower().replace(" ", "_")
    if level not in INTEREST_LEVELS:
        return {"id": ask_id, "done": False, "why": f"unknown level {level!r}"}
    reason = " ".join(str(got.get("reason") or "").split())[:200]
    conv.bot_data = {**(conv.bot_data or {}), "interest": {
        "level": level, "reason": reason, "at": _now().isoformat(),
        "basis_at": datetime.fromtimestamp(int(stamp), timezone.utc).isoformat(), "by": LABEL}}
    flag_modified(conv, "bot_data")
    db.commit()
    return {"id": ask_id, "done": True, "level": level}


def interest_of(conv) -> Optional[dict]:
    held = (conv.bot_data or {}).get("interest") if conv is not None else None
    if not held or held.get("level") not in INTEREST_LEVELS:
        return None
    return {k: held.get(k) for k in ("level", "reason", "at")}


def main(argv: List[str]) -> int:
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        if argv[:1] == ["pending"]:
            # The host cron calls this every minute: System health watches that it does.
            from src.services import scheduled_jobs
            scheduled_jobs.ran(db, "claude_answers")
            sys.stdout.write(json.dumps(pending(db), ensure_ascii=False))
        elif argv[:1] == ["answer"] and len(argv) == 2:
            sys.stdout.write(json.dumps(ingest(db, argv[1], sys.stdin.read()), ensure_ascii=False) + "\n")
        else:
            sys.stderr.write("usage: python -m src.services.claude_answers pending | answer <id> < claude.json\n")
            return 2
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
