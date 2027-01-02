"""
Chat with DISHA learns from feedback (2 Jan 2027, the owner: "if someone writes feedback in the chat it should go
into her knowledge base; show what feedback she got, what she learned, whether she made the mistake again, and what
she answers now; the Claude CLI already set up should turn each feedback into a good answer for her knowledge").

1. Feedback: a thumbs up or down under an answer (POST /api/v1/chat/feedback), or typed in the chat after an answer
   ("galat hai", "wrong", "ye sahi nahi", "aise bolo…", "you should say…", "feedback: …"). Kept with the question,
   her answer and the feedback, all with emails, phone and ID numbers and team names taken out, the person's role
   (never their name) and the time, in app_settings (KEY, the last MAX_ITEMS). The demo account saves nothing.
2. Learning: a thumbs down or a correction waits as "pending" until the Claude bridge (scripts/run_chat_bridge.sh, the
   same loop and the same budget as the chat's questions) picks it up: disha_chat.pending() hands it out as
   "fb-<id>" and disha_chat.ingest() brings Claude's lesson back here. Claude writes {lesson, answer, keys, live}.
   The answer must keep the house rules (rule_problems: ESAF ₹2,100 registration required, Micro ATM optional at
   ₹1,300 + GST, no ESAF commission figures, never zero investment / free / guaranteed / RBI approved / official,
   feminine Hindi for herself); one that breaks a rule is kept as "rejected", shown, and never used. Without the
   bridge the feedback stays "pending".
3. Using it: a learned lesson answers the same question (or a near one, or one of its key phrases) instantly
   (match(), from disha_chat.instant), and reaches Claude's facts as "[Lesson from feedback]" (prompt_facts). Right
   after learning, the question is asked again through the pipeline and the new answer is kept (after), beside the
   one she gave (before).
4. Repeat mistakes: a thumbs down or correction on a question a lesson already covers counts as a repeat on that
   lesson (and its new lesson replaces the old one); so does an answer after learning that still breaks a house rule.
5. Admins (and managers here) may approve or turn off a lesson (decide); everyone may read the Lessons learned view.
"""
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

KEY = "disha_chat_feedback"
MAX_ITEMS = 300
LEARN_TIMEOUT = timedelta(minutes=5)
MAX_ATTEMPTS = 3
SAME = 0.7          # shared content words for "the same question" (instant answer, repeat mistake)
NEAR = 0.34         # enough for Claude's facts
PER_RUN = 1         # lessons handed to the bridge per call
DECIDE_ROLES = ("admin", "manager")
ACTIVE = ("learned",)
MAX_TEXT = 500
MAX_ANSWER = 900


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dc():
    from src.services import disha_chat
    return disha_chat


# --- Storage ---------------------------------------------------------------------------------

def _load(db: Session) -> List[dict]:
    try:
        items = json.loads(_dc()._setting(db, KEY) or "[]")
    except (ValueError, TypeError):
        return []
    return items if isinstance(items, list) else []


def _save(db: Session, items: List[dict]) -> None:
    if len(items) > MAX_ITEMS:
        # The oldest go first, but a lesson in force outlives plain feedback.
        keep = len(items) - MAX_ITEMS
        drop = [i for i in items if i.get("status") not in ACTIVE][:keep]
        ids = {i["id"] for i in drop}
        items = [i for i in items if i["id"] not in ids][-MAX_ITEMS:]
    _dc()._put_setting(db, KEY, json.dumps(items, ensure_ascii=False))


# --- Detecting feedback typed in the chat ----------------------------------------------------

_NEG = re.compile(r"\b(galat|galt|glt|wrong|incorrect|not\s+(?:right|correct)|sahi\s+nahi|sahi\s+nhi|sahi\s+nahin|"
                  r"theek\s+nahi|thik\s+nahi|bakwas|bad\s+answer|useless\s+answer|ulta|ulti)\b|"
                  r"ग़लत|गलत|सही\s+नहीं|ठीक\s+नहीं|उल्टा|बकवास", re.I)
_FIX = re.compile(r"\b(?:aise|aisa|aese|ese|esa|yun|yu)\s+(?:bolo|bol|boliye|kaho|kahiye|likho|likhiye|batao|bataiye|bata)\b|"
                  r"\byou\s+should\s+(?:say|answer|tell|reply|write|mention)\b|\b(?:should|must)\s+(?:say|have\s+said)\b|"
                  r"\b(?:correct|right)\s+(?:answer|figure|fee|amount|one)\s+is\b|\bsahi\s+(?:jawab|answer)\s+(?:hai|ye|yeh)\b|"
                  r"\b(?:bolna|kehna|kahna|likhna|batana)\s+(?:chahiye|tha)\b|\bsay\s+instead\b|\binstead\s+say\b|"
                  r"ऐसे\s+(?:बोलो|बोलिए|कहो|कहिए|लिखो|बताओ|बताइए)|ऐसा\s+(?:बोलो|कहो|लिखो)|(?:बोलना|कहना|बताना)\s+(?:चाहिए|था)|"
                  r"सही\s+जवाब\s+(?:है|यह|ये)", re.I)
_MARK = re.compile(r"^\s*(?:feedback|correction|sudhar|फीडबैक|फ़ीडबैक|सुधार)\s*[:\-–]\s*", re.I)
_POS = re.compile(r"^\s*(?:(?:ye|yeh|haan|han|ha)\s+)?(?:sahi\s+hai|bilkul\s+sahi|sahi\s+jawab|correct|perfect|that'?s\s+right|"
                  r"right\s+answer|good\s+answer|great\s+answer|nice\s+answer|sahi|सही\s+है|बिल्कुल\s+सही|सही\s+जवाब)"
                  r"(?:\s+(?:hai|h|tha|answer|jawab|thanks|thank\s+you|shukriya))?\s*[!.]*\s*$", re.I)
_ASKING = re.compile(r"\?\s*$|\b(?:kyun|kyon|kyu|why|how|kaise|kaisa|kab|when|where|kahan)\b|क्यों|कैसे|कब|कहाँ|कहां", re.I)


def detect(text: str, previous: Optional[str]) -> Optional[str]:
    """"down" for a correction or a complaint about her last answer, "up" for "sahi hai" / "correct", else None.
    Only after an answer (previous), except a message that starts with "feedback:"."""
    t = " ".join((text or "").split())
    if not t:
        return None
    if _MARK.match(t):
        rest = _MARK.sub("", t)
        return "up" if _POS.match(rest) else "down"
    if not previous:
        return None
    if _FIX.search(t):
        return "down"
    if _POS.match(t):
        return "up"
    if _NEG.search(t) and not _ASKING.search(t) and len(t.split()) <= 30:
        return "down"
    return None


def split_previous(previous: Optional[str]) -> Tuple[str, str]:
    """("question", "answer") from the chat's "Q: ...\nA: ..."."""
    text = previous or ""
    q, _, a = text.partition("\nA:")
    return q.replace("Q:", "", 1).strip(), a.strip()


# --- Matching a question to a lesson ---------------------------------------------------------

def _content(text: str) -> set:
    dc = _dc()
    return {dc._stem(w) for w in dc.words(text or "") if w not in dc.STOP and len(w) > 1}


def similarity(a: str, b: str) -> float:
    x, y = _content(a), _content(b)
    if not x or not y:
        return 0.0
    return len(x & y) / max(len(x), len(y))


def _key_hit(question: str, keys: List[str]) -> bool:
    """A key phrase of two or more content words, all in a question that is not much longer than it."""
    q = _content(question)
    for k in keys or []:
        kw = _content(k)
        if len(kw) >= 2 and kw <= q and len(q) <= len(kw) + 3:
            return True
    return False


def _score(question: str, item: dict) -> float:
    s = similarity(question, item.get("question") or "")
    if _key_hit(question, (item.get("lesson") or {}).get("keys") or []):
        s = max(s, SAME)
    return s


def active_lessons(db: Session) -> List[dict]:
    return [i for i in _load(db) if i.get("status") in ACTIVE and i.get("lesson")]


def match(db: Session, question: str, lang: str) -> Optional[dict]:
    """The lesson that answers this question instantly: the same or a near question (or a key phrase), in the same
    language, not one whose answer depends on today's numbers."""
    best, top = None, 0.0
    for item in active_lessons(db):
        lesson = item["lesson"]
        if lesson.get("live") or not lesson.get("answer") or (item.get("lang") or "en") != lang:
            continue
        s = _score(question, item)
        if s >= SAME and s > top:
            best, top = item, s
    return best


def prompt_facts(db: Session, question: str, k: int = 2) -> List[str]:
    """The lessons near this question, for Claude's facts."""
    scored = sorted(((_score(question, i), i) for i in active_lessons(db)), key=lambda x: -x[0])
    out = []
    for s, i in scored[:k]:
        if s < NEAR:
            break
        l = i["lesson"]
        out.append(" ".join(f"[Lesson from feedback] Question: {i.get('question') or '-'} | What to do: {l.get('summary') or '-'}"
                            f" | Better answer: {l.get('answer') or '-'}".split())[:700])
    return out


# --- The house rules a lesson must keep ------------------------------------------------------

_SENT = re.compile(r"(?<=[.!?।])\s+|\n+")
_AMOUNT = re.compile(r"(?:₹|\brs\.?\s*|\binr\s*|रु\.?\s*)\s*(\d[\d,]*)", re.I)
_ESAF = re.compile(r"\besaf\b|ईसैफ|इसैफ|ई-सैफ|ईसाफ|इसाफ|एसाफ", re.I)
_MATM = re.compile(r"micro[\s-]*atm|\bm-?atm\b|माइक्रो[\s-]*एटीएम", re.I)
_REG = re.compile(r"regist|\bfee\b|\bfees\b|\bshulk\b|फीस|फ़ीस|शुल्क|रजिस्ट्रेशन|पंजीकरण", re.I)
_OPTIONAL = re.compile(r"optional|not\s+(?:mandatory|required|compulsory|needed)|zaroori\s+nahi|jaroori\s+nahi|"
                       r"ज़रूरी\s+नहीं|जरूरी\s+नहीं|वैकल्पिक", re.I)
_MANDATORY = re.compile(r"mandatory|compulsory|\bmust\b|required|zaroori\s+hai|jaroori\s+hai|ज़रूरी\s+है|जरूरी\s+है|अनिवार्य", re.I)
_EARN = re.compile(r"commission|kamai|kamaai|kamayi|earn|income|\bmonthly\b|कमीशन|कमाई|आमदनी|आय", re.I)
_FIGURE = re.compile(r"(?:₹|\brs\.?\s*|\binr\s*)\s*\d|\d+(?:\.\d+)?\s*%|\d[\d,]*\s*(?:rupees|rupaye|रुपये|रुपए)", re.I)
_EVERYWHERE = [
    (re.compile(r"growth\s+assistant", re.I), "calls DISHA a growth assistant (she is Eko's acquisition assistant)"),
    (re.compile(r"(?:मैं|main|mai)\b[^.!?।]{0,40}?\b(?:सकता|रहा|पाया)\s+(?:हूँ|हूं)|\b(?:sakta|raha)\s+(?:hoon|hun|hu)\b|"
                r"(?:सकता|रहा)\s+(?:हूँ|हूं)", re.I),
     "uses masculine forms for DISHA herself (she is a woman: सकती हूँ, रही हूँ)"),
]
_EKO = [
    (re.compile(r"zero[\s-]*investment|no\s+investment|zero\s+nivesh|bina\s+nivesh|शून्य\s+निवेश|ज़ीरो\s+निवेश|जीरो\s+निवेश", re.I),
     "says zero investment (say \"no big investment\" and the real amounts)"),
    (re.compile(r"(?<!feel )(?<!toll-)(?<!toll )\bfree\b|\bmuft\b|मुफ़्त|मुफ्त|\bफ्री\b", re.I), "calls it free"),
    (re.compile(r"\bguarantee[ds]?\b|\bguaranteed\b|गारंटी|गारंटीड|पक्की\s+कमाई", re.I), "promises something guaranteed"),
    (re.compile(r"\brbi\b[\s-]*(?:approved|authori[sz]ed|certified|registered)|आरबीआई\s*(?:अप्रूव्ड|द्वारा\s+मान्य|मान्यता)", re.I),
     "claims RBI approval"),
    (re.compile(r"\bofficial\b|आधिकारिक|ऑफिशियल", re.I), "calls it official"),
    (re.compile(r"banking\s+touch\s+point", re.I), "calls HDFC's offer a Banking Touch Point (it is the HDFC Bank Kiosk Operator)"),
]


def _eko() -> bool:
    try:
        from src.services import disha_chat_kb as kb
        return kb.eko_allowed()
    except Exception:
        return True


def rule_problems(text: str) -> List[str]:
    """What in an answer breaks the house rules ([] when none)."""
    t = text or ""
    out = [why for rx, why in _EVERYWHERE if rx.search(t)]
    if not _eko():
        return out
    out += [why for rx, why in _EKO if rx.search(t)]
    for s in _SENT.split(t):
        if _ESAF.search(s):
            amounts = {int(a.replace(",", "")) for a in _AMOUNT.findall(s) if a.replace(",", "").isdigit()}
            if _REG.search(s) and amounts - {2100, 1300}:
                out.append("gives a wrong ESAF amount (the registration is ₹2,100; a Micro ATM ₹1,300 + GST)")
            if _REG.search(s) and _OPTIONAL.search(s) and not _MATM.search(s):
                out.append("says ESAF's ₹2,100 registration is optional (it is required for everyone)")
            if _EARN.search(s) and _FIGURE.search(s):
                out.append("gives an ESAF commission or earnings figure (never)")
        if _MATM.search(s) and _MANDATORY.search(s) and not _OPTIONAL.search(s) and not _REG.search(s.split("Micro")[0] if "Micro" in s else ""):
            if not re.search(r"only\s+(?:if|for|when)|sirf|केवल|सिर्फ़|सिर्फ", s, re.I):
                out.append("says the Micro ATM is required (it is optional: ₹1,300 + GST, only for those who take one)")
    seen, uniq = set(), []
    for w in out:
        if w not in seen:
            seen.add(w)
            uniq.append(w)
    return uniq


# --- Recording feedback ----------------------------------------------------------------------

def _clean(db: Session, text: str, limit: int) -> str:
    dc = _dc()
    names = dc._team_names(db)
    t = dc._EMAIL.sub("[email]", text or "")
    t = dc._PAN.sub("[id]", t)
    t = dc._NUMBER.sub("[number]", t)
    for n in names:
        for part in (n or "").split():
            if len(part) >= 3:
                t = re.sub(rf"\b{re.escape(part)}\b", "[name]", t, flags=re.IGNORECASE)
    return " ".join(t.split())[:limit]


def record(db: Session, user, *, question: str, answer: str, vote: str, text: str = "", lang: str = "",
           source: str = "button") -> dict:
    """Keep one feedback. {"saved": False, "demo": True} for the demo account."""
    if getattr(user, "role", None) == "demo":
        return {"saved": False, "demo": True}
    dc = _dc()
    vote = "up" if vote == "up" else "down"
    q = _clean(db, question, MAX_TEXT)
    item = {"id": uuid.uuid4().hex[:12], "at": _now().isoformat(), "role": getattr(user, "role", None) or "member",
            "lang": lang if lang in ("en", "hinglish", "hi") else dc.lang_of(question or text),
            "vote": vote, "source": source, "question": q, "answer": _clean(db, answer, MAX_ANSWER),
            "feedback": _clean(db, text, MAX_TEXT), "status": "praised" if vote == "up" else "pending",
            "attempts": 0, "repeats": 0, "confirmed": 0}
    items = _load(db)
    # Does an earlier lesson cover this question?
    covering = None
    if q:
        cands = [(similarity(q, i.get("question") or ""), i) for i in items if i.get("status") in ACTIVE and i.get("lesson")]
        cands = [c for c in cands if c[0] >= SAME]
        if cands:
            covering = max(cands, key=lambda c: c[0])[1]
    if covering is not None:
        if vote == "down":
            covering["repeats"] = int(covering.get("repeats") or 0) + 1
            covering["repeat_at"] = item["at"]
            covering["repeat_feedback"] = item["feedback"] or "👎"
            item["repeat_of"] = covering["id"]
        else:
            covering["confirmed"] = int(covering.get("confirmed") or 0) + 1
            item["confirms"] = covering["id"]
    items.append(item)
    try:
        _save(db, items)
    except Exception:
        db.rollback()
        return {"saved": False, "error": True}
    return {"saved": True, "id": item["id"], "status": item["status"], "repeat_of": item.get("repeat_of")}


def ack_text(lang: str, vote: str, demo: bool = False) -> str:
    L = _dc().L
    if demo:
        return L(lang, "Thank you! This is the demo account, so the feedback is not saved.",
                 "Shukriya! Ye demo account hai, isliye feedback save nahi hota.",
                 "शुक्रिया! यह डेमो अकाउंट है, इसलिए फ़ीडबैक सेव नहीं होता।")
    if vote == "up":
        return L(lang, "Thank you! I'm glad that helped; I've noted it.",
                 "Shukriya! Khushi hui ki kaam aaya; maine note kar liya hai.",
                 "शुक्रिया! ख़ुशी हुई कि काम आया; मैंने नोट कर लिया है।")
    return L(lang, "Thank you for telling me! I've saved your feedback and I'll learn from it, so next time I answer "
                   "this better. You can see it under Lessons learned.",
             "Batane ke liye shukriya! Maine aapka feedback save kar liya hai, main isse seekhungi aur agli baar "
             "isse behtar jawab doongi. Ise Lessons learned mein dekh sakte hain.",
             "बताने के लिए शुक्रिया! मैंने आपका फ़ीडबैक सेव कर लिया है, मैं इससे सीखूँगी और अगली बार इससे बेहतर "
             "जवाब दूँगी। इसे Lessons learned में देख सकते हैं।")


def typed(db: Session, user, text: str, previous: Optional[str]) -> Optional[dict]:
    """Feedback typed in the chat, as the acknowledgement card; None when the text is not feedback."""
    vote = detect(text, previous)
    if vote is None:
        return None
    dc = _dc()
    lang = dc.lang_of(text)
    q, a = split_previous(previous)
    saved = record(db, user, question=q, answer=a, vote=vote, text=_MARK.sub("", text), lang=dc.lang_of(q) if q else lang,
                   source="typed")
    card = dc._card(lang, ack_text(lang, vote, demo=bool(saved.get("demo"))), intent="feedback",
                    sources=["lessons from feedback"])
    card["feedback"] = {"vote": vote, **{k: saved.get(k) for k in ("saved", "id", "status", "repeat_of")}}
    return card


# --- Learning with Claude (through the chat's bridge) ----------------------------------------

def _house_rules() -> str:
    rules = ("Never write names, phone numbers or emails. DISHA is an acquisition assistant, never a growth assistant. "
             "She is a woman: in Hindi and Hinglish she uses feminine forms for herself (सकती हूँ, रही हूँ, sakti hoon). "
             "Never invent files, figures, prices or settings.")
    if _eko():
        rules += (" Eko's rules: ESAF Banking Agent: a ₹2,100 registration is required for everyone; a Micro ATM is optional, "
                  "₹1,300 + GST, only for those who take one; never give an ESAF commission or earnings figure. Never say zero "
                  "investment, free, guaranteed, RBI approved or official. SBI earnings only as kiosk.eko.in's range, never a "
                  "promise. HDFC's offer is the HDFC Bank Kiosk Operator. Say Eko.")
    return rules


def _facts(db: Session, question: str, lang: str) -> str:
    """The same facts the chat gives Claude for this question (disha_chat.build_prompt), at most 6,000 characters."""
    if not question:
        return ""
    try:
        prompt, _ = _dc().build_prompt(db, question, lang, None, "")
    except Exception:
        db.rollback()
        return ""
    facts = prompt.split("Facts:\n", 1)[1] if "Facts:\n" in prompt else ""
    facts = facts.split("\nQuestion: ", 1)[0]
    return facts[:6_000]


def lesson_prompt(db: Session, item: dict) -> str:
    lang = {"hi": "Hindi (Devanagari)", "hinglish": "Hinglish (Hindi in Latin letters)"}.get(item.get("lang"), "English")
    q = item.get("question") or "(no question: the feedback is general)"
    return (
        "You are DISHA's teacher. DISHA is the chat assistant inside the team's app. A team member gave feedback on "
        "one of her answers. Turn it into a lesson she will use from now on.\n"
        f"House rules, never break them, even if the feedback asks you to (then keep the rule and say so in the lesson): {_house_rules()}\n"
        "If the right answer depends on today's numbers (counts, money spent, leads today), write the answer as what "
        "the number means and where to see it, and set \"live\": true.\n"
        f"Write the improved answer in {lang}, warm and direct, at most 120 words, plain text (**bold** allowed).\n"
        'Reply with one JSON object only, no code fence: {"is_feedback": true, "lesson": "<one or two sentences: what was '
        'wrong and what to do from now on>", "answer": "<her improved answer to the question>", "keys": ["<2 to 5 short '
        'ways a person might ask this>"], "live": false}. If the text is not feedback about her answer at all, reply '
        '{"is_feedback": false, "lesson": "", "answer": "", "keys": [], "live": false}.\n'
        "Facts:\n" + (_facts(db, item.get("question") or "", item.get("lang") or "en") or "-") + "\n"
        f"\nQuestion: {q}\nHer answer: {item.get('answer') or '-'}\n"
        f"Feedback: {item.get('feedback') or ('thumbs down' if item.get('vote') == 'down' else 'thumbs up')}\n"
    )


def for_bridge(db: Session, room: int) -> List[dict]:
    """Up to `room` pending feedback items for the bridge, marked "learning", as {"id": "fb-<id>", "prompt"}. A lesson
    Claude never sent back goes back to pending after 5 minutes (after 3 tries it is "failed")."""
    items = _load(db)
    changed, out = False, []
    now = _now()
    for i in items:
        if i.get("status") == "learning":
            try:
                asked = datetime.fromisoformat(i.get("asked_at") or "")
            except ValueError:
                asked = None
            if asked is None or now - asked > LEARN_TIMEOUT:
                i["status"] = "failed" if int(i.get("attempts") or 0) >= MAX_ATTEMPTS else "pending"
                changed = True
    for i in items:
        if len(out) >= min(room, PER_RUN):
            break
        if i.get("status") == "pending":
            i["status"] = "learning"
            i["asked_at"] = now.isoformat()
            i["attempts"] = int(i.get("attempts") or 0) + 1
            out.append({"id": f"fb-{i['id']}", "prompt": lesson_prompt(db, i)})
            changed = True
    if changed:
        _save(db, items)
    return out


def _lesson_object(claude_output: str) -> Optional[dict]:
    dc = _dc()
    text = claude_output or ""
    outer = dc._outer(text)
    if isinstance(outer, dict):
        if isinstance(outer.get("result"), str):
            text = outer["result"]
        elif "lesson" in outer or "is_feedback" in outer:
            return outer
    for m in re.finditer(r"\{", text):
        depth = 0
        for j in range(m.start(), len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        o = json.loads(text[m.start():j + 1])
                    except ValueError:
                        break
                    if isinstance(o, dict) and ("lesson" in o or "is_feedback" in o):
                        return o
                    break
    return None


def _rerun(db: Session, question: str) -> Optional[dict]:
    """The question asked again through the instant pipeline, now that the lesson is in."""
    if not question:
        return None
    try:
        card = _dc().instant(db, question, SimpleNamespace(role="member", user_id="lesson-check", email="", full_name=""))
    except Exception:
        db.rollback()
        return None
    if card is None:
        return {"answer": None, "intent": "claude", "at": _now().isoformat(), "uses_lesson": False, "problems": []}
    text = card.get("text") or ""
    return {"answer": text[:MAX_ANSWER], "intent": card.get("intent") or "", "at": _now().isoformat(),
            "uses_lesson": card.get("intent") == "lesson", "problems": rule_problems(text)}


def ingest(db: Session, fid: str, claude_output: str) -> dict:
    """Claude's lesson for one feedback: checked against the house rules, kept, used from now on."""
    dc = _dc()
    from src.services import claude_budget
    reason, subtype = dc.diagnose(claude_output)
    outer = dc._outer(claude_output)
    try:
        if reason is None or (isinstance(outer, dict) and (outer.get("usage") or outer.get("total_cost_usd"))):
            claude_budget.record(db, dc.BUDGET_KIND, claude_output)
    except Exception:
        db.rollback()
    items = _load(db)
    item = next((i for i in items if i.get("id") == fid), None)
    if item is None:
        return {"ok": False, "id": f"fb-{fid}", "reason": "no_such_feedback"}
    raw = _lesson_object(claude_output) if reason is None else None
    if raw is None:
        item["status"] = "failed" if int(item.get("attempts") or 0) >= MAX_ATTEMPTS else "pending"
        item["error"] = reason or "not_json"
        _save(db, items)
        return {"ok": False, "id": f"fb-{fid}", "reason": reason or "not_json", **({"subtype": subtype} if subtype else {})}
    if raw.get("is_feedback") is False or not str(raw.get("answer") or "").strip():
        item["status"] = "noted"
        item["learned_at"] = _now().isoformat()
        _save(db, items)
        return {"ok": True, "id": f"fb-{fid}", "status": "noted"}
    try:
        answer = dc.validate({"answer": str(raw.get("answer")), "action": None})["answer"][:MAX_ANSWER]
    except ValueError:
        answer = ""
    summary = _clean(db, str(raw.get("lesson") or ""), 400)
    keys = [_clean(db, str(k), 60) for k in (raw.get("keys") or []) if isinstance(k, str) and k.strip()][:5]
    lesson = {"summary": summary, "answer": answer, "keys": keys, "live": bool(raw.get("live"))}
    item["lesson"] = lesson
    item["learned_at"] = _now().isoformat()
    problems = rule_problems(answer)
    if problems:
        item["status"] = "rejected"
        item["rejected_why"] = problems
        _save(db, items)
        return {"ok": True, "id": f"fb-{fid}", "status": "rejected"}
    item["status"] = "learned"
    # A newer lesson for the same question replaces the old one.
    for other in items:
        if other is not item and other.get("status") in ACTIVE and item.get("question") and \
                similarity(item["question"], other.get("question") or "") >= SAME and (other.get("lang") == item.get("lang")):
            other["status"] = "replaced"
            other["replaced_by"] = item["id"]
    _save(db, items)
    after = _rerun(db, item.get("question") or "")
    items = _load(db)
    item = next((i for i in items if i.get("id") == fid), item)
    item["after"] = after
    if after and after.get("problems"):
        item["repeats"] = int(item.get("repeats") or 0) + 1
        item["repeat_at"] = _now().isoformat()
        item["repeat_feedback"] = "The answer after learning still breaks a house rule."
    _save(db, items)
    return {"ok": True, "id": f"fb-{fid}", "status": "learned"}


# --- The Lessons learned view and the admin's decisions --------------------------------------

_PUBLIC = ("id", "at", "role", "lang", "vote", "source", "question", "answer", "feedback", "status", "lesson", "after",
           "repeats", "repeat_at", "repeat_feedback", "repeat_of", "confirmed", "confirms", "rejected_why", "learned_at",
           "approved", "approved_at", "approved_role", "replaced_by", "attempts", "error")


def view(db: Session, user=None) -> dict:
    items = _load(db)
    lessons = [i for i in items if i.get("lesson") and i.get("status") in ("learned", "replaced", "disabled", "rejected")]
    learned = [i for i in lessons if i.get("status") != "rejected"]
    repeats = sum(int(i.get("repeats") or 0) for i in learned)
    fixed = [i for i in learned if not int(i.get("repeats") or 0)]
    stats = {"feedback": len(items), "negative": sum(1 for i in items if i.get("vote") == "down"),
             "positive": sum(1 for i in items if i.get("vote") == "up"), "learned": len(learned),
             "active": sum(1 for i in items if i.get("status") in ACTIVE), "rejected": len(lessons) - len(learned),
             "pending": sum(1 for i in items if i.get("status") in ("pending", "learning")),
             "repeats": repeats, "fixed_rate": round(100 * len(fixed) / len(learned)) if learned else None}
    role = getattr(user, "role", None)
    return {"stats": stats, "items": [{k: i.get(k) for k in _PUBLIC if i.get(k) is not None} for i in reversed(items)],
            "can_decide": role in DECIDE_ROLES, "claude": _bridge_state(db)}


def _bridge_state(db: Session) -> dict:
    try:
        st = _dc().claude_status(db)
        return {"available": bool(st.get("available")), "bridge_alive": bool(st.get("bridge_alive")), "enabled": bool(st.get("enabled"))}
    except Exception:
        db.rollback()
        return {"available": False, "bridge_alive": False, "enabled": False}


class NotAllowed(Exception):
    pass


class Conflict(Exception):
    pass


def decide(db: Session, user, fid: str, decision: str) -> dict:
    """approve (keeps it in force, marked approved), disable (no longer used), enable (used again)."""
    if getattr(user, "role", None) not in DECIDE_ROLES:
        raise NotAllowed("Only an admin" + (" or a manager" if "manager" in DECIDE_ROLES else "") + " can change a lesson.")
    items = _load(db)
    item = next((i for i in items if i.get("id") == fid), None)
    if item is None or not item.get("lesson"):
        raise KeyError(fid)
    if item.get("status") == "rejected":
        raise Conflict("This lesson broke a house rule, so it cannot be used.")
    if decision == "approve":
        if item.get("status") in ("disabled", "replaced"):
            item["status"] = "learned"
        item["approved"] = True
        item["approved_at"] = _now().isoformat()
        item["approved_role"] = user.role
    elif decision == "disable":
        item["status"] = "disabled"
    elif decision == "enable":
        item["status"] = "learned"
    else:
        raise KeyError(decision)
    if item["status"] == "learned":
        for other in items:
            if other is not item and other.get("status") in ACTIVE and item.get("question") and \
                    similarity(item["question"], other.get("question") or "") >= SAME and other.get("lang") == item.get("lang"):
                other["status"] = "replaced"
                other["replaced_by"] = item["id"]
    _save(db, items)
    return {k: item.get(k) for k in _PUBLIC if item.get(k) is not None}


def lesson_card(item: dict, lang: str) -> dict:
    card = _dc()._card(lang, item["lesson"]["answer"], intent="lesson", sources=["lesson from feedback"])
    card["lesson"] = {"id": item["id"], "approved": bool(item.get("approved"))}
    return card
