"""
Change it by chat (1 Jan 2027): when someone asks Chat with DISHA to change something, DISHA can make the
change, the same as the page where it lives, and only after the person says so.

"अगर कोई इंसान कुछ भी चेंज करने के लिए बोल रहा है तो वहाँ से चेंज होने का ऑप्शन होना चाहिए."

One registry of actions. Each says who may use it (the same roles and tabs as its page), how it shows the
change before it is made (`preview`: before → after), how it makes it (`apply`, calling the page's own
function: harness.apply_workspace_harness_change for Bot rules, faq_learning.teach for the Inbox's "teach
the bot", onboarding_bot.save_settings for Bot settings, business_context.set_revenue_goal for the
revenue goal) and how it takes it back (`undo`).

  - Nothing is saved without Apply: `propose` stores a proposal (one waiting per person, a day at most)
    and returns its card; only `decide(..., "apply")` (the card's Apply, or a typed "yes" to the one
    proposal waiting) makes the change. Applying checks the person's rights again on the server.
  - The demo account sees the card and saves nothing; a view-only member is refused with the reason.
  - Every proposal and what became of it is kept in chat_changes; Apply and Undo are in the audit log.
  - Bot rules that would loosen DISHA's platform rules or Eko's standing rules are never offered: the card
    shows before → after and the rule that wins (services/chat_harness).
  - Chat with DISHA's own rules are the admin's alone and are never changed from the chat.

The Inbox's and Campaign Insights' actions live in their own modules (services/chat_actions_inbox,
services/chat_actions_goal), which register here; src/main.py imports them.

Typed commands are read deterministically (no model): "never say 'guaranteed'", "set tone friendly",
"bot quiet hours 9 pm to 9 am", "teach the bot: 'kitna kamaunga' is answered by earnings", "turn the
WhatsApp bot off", "set revenue goal 1 crore from 2026-10-01 to 2026-12-31", "undo", "yes" / "skip".
A rulebook dropped into the chat (.md, .txt, .docx, .pdf, .html, .csv, .xlsx, .xls, .json) is read by
services/setup_files and services/setup_classify and proposed as Bot rules.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

logger = logging.getLogger("gmap_scraper.chat_changes")

PROPOSAL_TTL = timedelta(hours=24)
FULL_ROLES = ("admin", "manager", "operator")


class ActionProblem(ValueError):
    """The change cannot be made; the message says why, for the person."""

    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status = status


@dataclass
class Action:
    id: str
    title: str
    # preview(db, user, args) -> {"summary", "changes": [{"label", "before", "after"}], "notes"?}
    preview: Callable[..., dict]
    # apply(db, user, args) -> {"result": {...}, "undo": {...} or None}
    apply: Callable[..., dict]
    undo: Optional[Callable[..., dict]] = None
    roles: tuple = FULL_ROLES
    # One of these tabs is needed by an account limited to chosen tabs (the admin always may).
    tabs: tuple = ()
    open_tab: Optional[str] = None
    schema: Dict[str, Any] = field(default_factory=dict)


_REGISTRY: Dict[str, Action] = {}


def register(action: Action) -> Action:
    _REGISTRY[action.id] = action
    return action


def get(action_id: str) -> Optional[Action]:
    return _REGISTRY.get(action_id)


def actions() -> List[dict]:
    return [{"id": a.id, "title": a.title, "roles": list(a.roles), "tabs": list(a.tabs), "undo": a.undo is not None,
             "open_tab": a.open_tab} for a in _REGISTRY.values()]


# --- Who may ----------------------------------------------------------------------------------------

def is_demo(user) -> bool:
    return getattr(user, "role", None) == "demo"


def refusal(user, action: Action) -> Optional[str]:
    """Why this person may not make this change, or None. The same rules as the action's page."""
    role = getattr(user, "role", None)
    if is_demo(user):
        return "The demo account looks at everything and saves nothing, so this change is not made."
    if getattr(user, "inbox_scope", None):
        return "Your account can only work in the Inbox."
    if role == "member":
        return "Your account is view-only. Ask an admin or a manager to make this change."
    if role not in action.roles:
        return "Only the admin can change this." if action.roles == ("admin",) else "Your role cannot make this change."
    allowed = getattr(user, "allowed_tabs", None)
    if action.tabs and role != "admin" and allowed and not any(t in allowed for t in action.tabs):
        return "This needs a tab your account does not have."
    return None


def allowed(user, action_id: str) -> bool:
    a = get(action_id)
    return a is not None and refusal(user, a) is None


# --- Proposals, decisions, undo -----------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: Optional[datetime]) -> Optional[datetime]:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _uid(user) -> str:
    return getattr(user, "user_id", None) or "anonymous"


def row_dict(row) -> dict:
    a = get(row.action_id)
    return {"id": row.id, "action": row.action_id, "title": a.title if a else row.action_id, "status": row.status,
            "preview": row.preview, "result": row.result, "upload_id": row.upload_id,
            "open_tab": a.open_tab if a else None,
            "can_undo": bool(row.status == "applied" and row.undo and a and a.undo),
            "at": row.created_at.isoformat() if row.created_at else None}


def propose(db: Session, user, action_id: str, args: dict, upload_id: Optional[str] = None) -> dict:
    """The change as the person will see it before saying yes. Nothing is changed."""
    from src.models.chat_changes import ChatChange
    a = get(action_id)
    if a is None:
        raise ActionProblem("DISHA has no such change.", 404)
    why = refusal(user, a)
    demo = is_demo(user)
    if why and not demo:
        raise ActionProblem(why, 403)
    try:
        preview = a.preview(db, user, args or {})
    except ActionProblem:
        raise
    except (ValueError, TypeError, KeyError) as e:
        raise ActionProblem(_why(e))
    if demo:
        return {"id": None, "action": a.id, "title": a.title, "status": "demo", "preview": preview, "refusal": why,
                "open_tab": a.open_tab, "can_undo": False, "upload_id": upload_id}
    uid = _uid(user)
    for old in db.query(ChatChange).filter(ChatChange.user_id == uid, ChatChange.status == "proposed").all():
        old.status = "expired"
        old.decided_at = _now()
    row = ChatChange(id=uuid.uuid4().hex[:16], user_id=uid, actor_email=getattr(user, "email", "") or "",
                     action_id=a.id, args=args or {}, preview=preview, status="proposed", upload_id=upload_id)
    db.add(row)
    db.commit()
    return row_dict(row)


def pending(db: Session, user) -> Optional[dict]:
    from src.models.chat_changes import ChatChange
    row = (db.query(ChatChange).filter(ChatChange.user_id == _uid(user), ChatChange.status == "proposed")
           .order_by(ChatChange.created_at.desc()).first())
    if row is None:
        return None
    if _aware(row.created_at) and _now() - _aware(row.created_at) > PROPOSAL_TTL:
        row.status = "expired"
        db.commit()
        return None
    return row_dict(row)


def _why(e: Exception) -> str:
    detail = getattr(e, "detail", None)
    if isinstance(detail, str):
        return detail
    return str(e) or "The change could not be made."


def _audit(db: Session, user, what: str, change_id: str, action_id: str) -> None:
    """A row in the audit log for a change confirmed by typing "yes" / "undo" in the chat (the decide and
    undo endpoints are written by the middleware, as every page's change is)."""
    from src.services import audit
    try:
        audit.record(db, getattr(user, "email", "") or "", getattr(user, "role", None), "POST",
                     f"/api/v1/chat/changes/{change_id}/{what}", 200, {"action": action_id, "via": "typed"})
        db.commit()
    except Exception as exc:  # the log never stops the change
        db.rollback()
        logger.warning(f"chat_changes event=AUDIT_FAILED err={type(exc).__name__}")


def _run(fn, *args) -> dict:
    try:
        return fn(*args) or {}
    except ActionProblem:
        raise
    except (ValueError, TypeError, KeyError, LookupError) as e:
        raise ActionProblem(_why(e))
    except Exception as e:  # an HTTPException from a page's own function
        if hasattr(e, "status_code") and hasattr(e, "detail"):
            raise ActionProblem(str(e.detail), int(e.status_code))
        raise


def decide(db: Session, user, change_id: str, decision: str, audit_here: bool = False) -> dict:
    """Apply or skip the proposal. Applying checks the person's rights again and calls the page's function."""
    from src.models.chat_changes import ChatChange
    row = db.query(ChatChange).filter(ChatChange.id == change_id, ChatChange.user_id == _uid(user)).first()
    if row is None:
        raise ActionProblem("DISHA has no such proposal of yours.", 404)
    if row.status != "proposed":
        raise ActionProblem(f"This proposal is already {row.status}.", 409)
    if _aware(row.created_at) and _now() - _aware(row.created_at) > PROPOSAL_TTL:
        row.status = "expired"
        db.commit()
        raise ActionProblem("This proposal is more than a day old. Ask DISHA again.", 409)
    a = get(row.action_id)
    if decision == "skip":
        row.status = "skipped"
        row.decided_at = _now()
        db.commit()
        return row_dict(row)
    if decision != "apply":
        raise ActionProblem("Choose apply or skip.")
    if a is None:
        raise ActionProblem("This change is no longer available.", 409)
    why = refusal(user, a)
    if why:
        raise ActionProblem(why, 403)
    try:
        out = _run(a.apply, db, user, row.args or {})
    except Exception:
        db.rollback()
        raise
    row = db.query(ChatChange).filter(ChatChange.id == change_id).first()
    row.status = "applied"
    row.result = out.get("result")
    row.undo = out.get("undo")
    row.decided_at = _now()
    db.commit()
    logger.info(f"chat_changes event=APPLIED action={a.id} change={row.id}")
    if audit_here:
        _audit(db, user, "decide", row.id, a.id)
    return row_dict(row)


def undo(db: Session, user, change_id: str, audit_here: bool = False) -> dict:
    from src.models.chat_changes import ChatChange
    row = db.query(ChatChange).filter(ChatChange.id == change_id, ChatChange.user_id == _uid(user)).first()
    if row is None:
        raise ActionProblem("DISHA has no such change of yours.", 404)
    a = get(row.action_id)
    if row.status != "applied" or not row.undo or a is None or a.undo is None:
        raise ActionProblem("This change cannot be undone from the chat.", 409)
    why = refusal(user, a)
    if why:
        raise ActionProblem(why, 403)
    try:
        result = _run(a.undo, db, user, row.undo)
    except Exception:
        db.rollback()
        raise
    row = db.query(ChatChange).filter(ChatChange.id == change_id).first()
    row.status = "undone"
    row.result = {**(row.result or {}), "undone": result}
    db.commit()
    logger.info(f"chat_changes event=UNDONE action={a.id} change={row.id}")
    if audit_here:
        _audit(db, user, "undo", row.id, a.id)
    return row_dict(row)


def history(db: Session, user, limit: int = 20) -> List[dict]:
    from src.models.chat_changes import ChatChange
    rows = (db.query(ChatChange).filter(ChatChange.user_id == _uid(user), ChatChange.status != "expired")
            .order_by(ChatChange.created_at.desc()).limit(limit).all())
    return [row_dict(r) for r in rows]


def last_applied(db: Session, user) -> Optional[dict]:
    from src.models.chat_changes import ChatChange
    row = (db.query(ChatChange).filter(ChatChange.user_id == _uid(user), ChatChange.status == "applied")
           .order_by(ChatChange.decided_at.desc()).first())
    return row_dict(row) if row else None


# --- Words shared by the commands ----------------------------------------------------------------

_DEV_WORDS = {
    "हाँ": "haan", "हां": "haan", "जी": "ji", "ठीक": "theek", "है": "hai", "करो": "karo", "कर": "kar", "दो": "do",
    "नहीं": "nahi", "नही": "nahi", "छोड़ो": "chhodo", "रात": "raat", "सुबह": "subah", "शाम": "shaam", "से": "se",
    "तक": "tak", "बजे": "baje", "वापस": "wapas", "लागू": "apply",
}


def words(text: str) -> List[str]:
    raw = re.findall(r"[A-Za-z0-9_@.+-]+|[\u0900-\u097F]+", text or "")
    return [_DEV_WORDS.get(w, w).lower() for w in raw]


def split_items(text: str) -> List[str]:
    parts = re.split(r"[,;\n/]|\band\b|\baur\b|\bऔर\b", text)
    return [p.strip(" .-•*")[:80] for p in parts if len(p.strip(" .-•*")) >= 2][:50]


def times(text: str) -> List[str]:
    """"9 pm to 9 am", "21:00 - 09:00", "raat 9 se subah 9" -> ["21:00", "09:00"]."""
    t = " ".join(words(text))
    out = []
    for m in re.finditer(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t):
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
        before = t[max(0, m.start() - 12):m.start()]
        if (ap == "pm" or (not ap and re.search(r"(raat|shaam|evening|night)\s*$", before))) and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            out.append(f"{h:02d}:{mi:02d}")
    return out


YES = {"yes", "y", "haan", "han", "ha", "haa", "ji", "apply", "ok", "okay", "confirm", "sure", "yep", "yeah"}
NO = {"no", "nahi", "nope", "cancel", "skip", "chhodo", "mat"}


def _is_yes(ws: List[str]) -> bool:
    return bool(ws) and len(ws) <= 4 and (ws[0] in YES or ws[:2] == ["kar", "do"] or ws[:2] == ["theek", "hai"])


def _is_no(ws: List[str]) -> bool:
    return bool(ws) and len(ws) <= 3 and ws[0] in NO


_UNDO = re.compile(r"^(?:please\s+)?(?:undo|revert|take\s+(?:it|that)\s+back|wapas\s+karo|wapas\s+kar\s+do|वापस\s+करो|वापस\s+कर\s+दो)"
                   r"(?:\s+(?:that|it|the\s+last\s+change|last\s+change|my\s+last\s+change))?[.!]?$", re.I)


# --- Cards ------------------------------------------------------------------------------------------

def _L(lang: str, en: str, hinglish: str, hi: Optional[str] = None) -> str:
    from src.services.disha_chat import L
    return L(lang, en, hinglish, hi)


def card(lang: str, text: str, change: dict, suggestions: Optional[List[str]] = None) -> dict:
    from src.services.disha_chat import _card
    return _card(lang, text, change=change, intent="change", suggestions=suggestions or [])


def refusal_card(lang: str, why: str) -> dict:
    return card(lang, why, {"kind": "refused", "refusal": why})


def problem_card(lang: str, text: str) -> dict:
    return card(lang, text, {"kind": "problem", "text": text})


def proposal_card(lang: str, prop: dict, lead: str = "") -> dict:
    preview = prop.get("preview") or {}
    if prop.get("status") == "demo":
        text = _L(lang, "This is what would change. The demo account saves nothing.",
                  "Yeh badlega. Demo account kuch save nahi karta.", "यह बदलेगा। डेमो अकाउंट कुछ सेव नहीं करता।")
    else:
        text = _L(lang, "Here is the change. Nothing is saved until you press Apply.",
                  "Yeh badlav hai. Apply dabane tak kuch save nahi hoga.",
                  "यह बदलाव है। Apply दबाने तक कुछ सेव नहीं होगा।")
    change = {"kind": "proposal", **prop, "summary": preview.get("summary"), "changes": preview.get("changes") or [],
              "notes": preview.get("notes") or []}
    return card(lang, (lead + "\n\n" if lead else "") + text, change)


def offer(db: Session, user, lang: str, action_id: str, args: dict, lead: str = "",
          upload_id: Optional[str] = None, note: str = "") -> dict:
    """Propose and return the card (or the reason it cannot be)."""
    try:
        prop = propose(db, user, action_id, args, upload_id=upload_id)
    except ActionProblem as p:
        if p.status == 403:
            return refusal_card(lang, p.detail)
        return problem_card(lang, (lead + "\n\n" if lead else "") + p.detail)
    if note:
        prop["preview"] = {**(prop["preview"] or {}), "notes": list((prop["preview"] or {}).get("notes") or []) + [note]}
    return proposal_card(lang, prop, lead=lead)


def _done_text(lang: str, row: dict) -> str:
    if row["status"] == "applied":
        return _L(lang, f"Done: {row['title']}." + (" Say “undo” to take it back." if row["can_undo"] else ""),
                  f"Ho gaya: {row['title']}." + (" Wapas lene ke liye “undo” likhiye." if row["can_undo"] else ""),
                  f"हो गया: {row['title']}।" + (" वापस लेने के लिए “undo” लिखिए।" if row["can_undo"] else ""))
    if row["status"] == "undone":
        return _L(lang, f"Undone: {row['title']}.", f"Wapas le liya: {row['title']}.", f"वापस ले लिया: {row['title']}।")
    return _L(lang, "Skipped; nothing was changed.", "Chhod diya; kuch nahi badla.", "छोड़ दिया; कुछ नहीं बदला।")


def decided_card(lang: str, row: dict) -> dict:
    return card(lang, _done_text(lang, row), {"kind": "proposal", **row,
                                              "summary": (row.get("preview") or {}).get("summary"),
                                              "changes": (row.get("preview") or {}).get("changes") or [],
                                              "notes": (row.get("preview") or {}).get("notes") or []})


def show(v: Any) -> str:
    if v is None or v == "" or v == []:
        return "—"
    if isinstance(v, bool):
        return "On" if v else "Off"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(i) for i in v) or "—"
    if isinstance(v, dict):
        return ", ".join(f"{k}: {show(x)}" for k, x in v.items())
    return str(v)


# --- Typed commands of the other modules' actions -------------------------------------------------

# Each module that owns a change registers its actions and, here, a reader for its typed commands
# (services/chat_actions_inbox for the bot's FAQ and settings, services/chat_actions_goal for the revenue
# goal); src/main.py imports them, so this platform file never reaches into their modules.
_READERS: List[Callable[..., Optional[dict]]] = []


def reader(fn: Callable[..., Optional[dict]]) -> Callable[..., Optional[dict]]:
    """Registers fn(db, user, text, lang) -> card or None, tried in order after the Bot rules commands."""
    if fn not in _READERS:
        _READERS.append(fn)
    return fn


# --- The chat's entry point -------------------------------------------------------------------------

def command(db: Session, user, question: str) -> Optional[dict]:
    """A change typed in Chat with DISHA (or "yes" / "skip" / "undo"), as a card; None for everything else,
    which the chat answers as before."""
    from src.services import chat_harness
    from src.services.disha_chat import lang_of
    t = " ".join((question or "").split()).strip()
    if not t or len(t) > 600:
        return None
    lang = lang_of(t)
    ws = words(t)
    if not is_demo(user) and (_is_yes(ws) or _is_no(ws)):
        waiting = pending(db, user)
        if waiting is not None:
            try:
                row = decide(db, user, waiting["id"], "apply" if _is_yes(ws) else "skip", audit_here=True)
            except ActionProblem as p:
                return refusal_card(lang, p.detail) if p.status == 403 else problem_card(lang, p.detail)
            return decided_card(lang, row)
    if _UNDO.match(t):
        last = last_applied(db, user) if not is_demo(user) else None
        if last is None:
            return None if is_demo(user) else problem_card(lang, _L(
                lang, "There is no change of yours from the chat to undo.",
                "Chat se aapka koi badlav nahi hai jise wapas liya jaaye.",
                "चैट से आपका कोई बदलाव नहीं है जिसे वापस लिया जाए।"))
        try:
            row = undo(db, user, last["id"], audit_here=True)
        except ActionProblem as p:
            return refusal_card(lang, p.detail) if p.status == 403 else problem_card(lang, p.detail)
        return decided_card(lang, row)
    out = chat_harness.command(db, user, t, lang)
    if out is not None:
        return out
    for read in _READERS:
        out = read(db, user, t, lang)
        if out is not None:
            return out
    return None


# --- Files dropped into the chat --------------------------------------------------------------------

def upload(db: Session, user, data: bytes, file_name: str) -> dict:
    """Reads a file and proposes what it sets (the bot's rules and FAQ answers), or says where it belongs."""
    from src.models.chat_changes import ChatUpload
    from src.services import chat_harness, setup_classify, setup_files
    lang = "en"
    a = get("harness.change")
    why = refusal(user, a) if a else "Not available."
    if why and not is_demo(user):
        return refusal_card(lang, why)
    try:
        parsed = setup_files.read(data, file_name)
    except setup_files.FileProblem as e:
        return problem_card(lang, str(e))
    result = setup_classify.classify(parsed, kind_hint="harness")
    kind = result.get("kind")
    row = None
    if not is_demo(user):
        row = ChatUpload(id=uuid.uuid4().hex[:16], user_id=_uid(user), file_name=(file_name or "file")[:255],
                         size=len(data), format=parsed.get("format") or "", kind=kind,
                         parsed={"summary": setup_files.summary(parsed), "notes": parsed.get("notes") or []},
                         mapping=result.get("mapping"), status="read")
        db.add(row)
        db.commit()
    if kind not in ("harness", "faqs"):
        where = {"locations": "Configuration → Locations", "categories": "Configuration → Search keywords",
                 "team": "Access Requests", "templates": "Templates"}.get(kind or "", None)
        text = ("DISHA reads the bot's rules and FAQ answers from a file here. "
                + (f"This looks like a {kind} sheet: import it on {where}, which checks it row by row." if where
                   else "Write the rules under headings such as Do, Don't, Never say, Tone, Escalate or Handover message."))
        if row is not None:
            row.status = "failed"
            db.commit()
        return problem_card(lang, text)
    built = chat_harness.from_file(db, user, result, kind)
    if "explain" in built:
        if row is not None:
            row.status = "failed"
            db.commit()
        return problem_card(lang, built["explain"])
    lead = f"From {file_name}:"
    out = offer(db, user, lang, built["action"], built["args"], lead=lead, upload_id=row.id if row else None,
                note=built.get("note", ""))
    if row is not None:
        row.status = "proposed" if (out.get("change") or {}).get("kind") == "proposal" else "failed"
        db.commit()
    return out
