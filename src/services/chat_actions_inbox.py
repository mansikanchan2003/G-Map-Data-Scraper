"""
Change it by chat, the Inbox's part (1 Jan 2027; services/chat_changes): teach the bot a question and
forget it again (the Inbox's "teach the bot", services/faq_learning), and the WhatsApp bot's settings (on or
off, its starting buttons; onboarding_bot.save_settings). The same roles and tabs as the Inbox; every
change is a preview card first and is saved only on Apply. Registered when src/main.py imports this file.
"""
from __future__ import annotations

import difflib
import re
from typing import Optional

from sqlalchemy.orm import Session

from src.services import chat_changes as cc


# --- Teach the bot (the Inbox's "teach the bot", faq_learning) -------------------------------------

def _faq_title(faq_id: str) -> str:
    from src.services import eko_knowledge
    f = eko_knowledge._BY_ID.get(faq_id) or {}
    return f.get("question") or faq_id


def find_faq(name: str) -> Optional[str]:
    """An FAQ by its id or by the words of its question ("earnings", "how much will I earn")."""
    from src.services import eko_knowledge
    n = " ".join((name or "").lower().replace("_", " ").split()).strip(" .?\"'“”")
    if not n:
        return None
    for f in eko_knowledge.FAQ:
        if n in (f["id"].lower(), f["id"].lower().replace("_", " ")):
            return f["id"]
    best, score = None, 0.0
    for f in eko_knowledge.FAQ:
        q = (f.get("question") or "").lower()
        s = difflib.SequenceMatcher(None, n, q).ratio()
        if n in q or n in f["id"].lower().replace("_", " "):
            s += 0.5
        if s > score:
            best, score = f["id"], s
    return best if score >= 0.55 else None


def _teach_args(args: dict) -> tuple:
    from src.services import eko_knowledge
    faq_id = (args or {}).get("faq_id") or ""
    question = " ".join(((args or {}).get("question") or "").split())[:300]
    if faq_id not in eko_knowledge._BY_ID:
        raise cc.ActionProblem("DISHA could not find that answer. Name it as the Inbox's “teach the bot” list does.")
    if not question:
        raise cc.ActionProblem("The question is empty.")
    return faq_id, question


def _teach_preview(db: Session, user, args: dict) -> dict:
    from src.services import faq_learning
    faq_id, question = _teach_args(args)
    before = faq_learning.taught(db).get(faq_id, [])
    if any(q.lower() == question.lower() for q in before):
        raise cc.ActionProblem("The bot already knows this question for that answer.")
    return {"summary": f"Teach the bot: “{question}” → {_faq_title(faq_id)}",
            "changes": [{"label": f"Questions taught for “{_faq_title(faq_id)}”", "before": cc.show(before),
                         "after": cc.show(before + [question])}],
            "notes": ["The bot answers this question, and questions like it, with that answer from now on."]}


def _teach_apply(db: Session, user, args: dict) -> dict:
    from src.services import faq_learning
    faq_id, question = _teach_args(args)
    faq_learning.teach(db, faq_id, question)
    return {"result": {"faq_id": faq_id}, "undo": {"faq_id": faq_id, "question": question}}


def _teach_undo(db: Session, user, undo: dict) -> dict:
    from src.services import faq_learning
    faq_learning.forget(db, undo["faq_id"], undo["question"])
    return {"forgot": undo["question"]}


def _forget_preview(db: Session, user, args: dict) -> dict:
    from src.services import faq_learning
    faq_id, question = _teach_args(args)
    before = faq_learning.taught(db).get(faq_id, [])
    if question not in before:
        raise cc.ActionProblem("The bot was not taught that question for that answer.")
    return {"summary": f"Forget: “{question}” → {_faq_title(faq_id)}",
            "changes": [{"label": f"Questions taught for “{_faq_title(faq_id)}”", "before": cc.show(before),
                         "after": cc.show([q for q in before if q != question])}]}


def _forget_apply(db: Session, user, args: dict) -> dict:
    from src.services import faq_learning
    faq_id, question = _teach_args(args)
    faq_learning.forget(db, faq_id, question)
    return {"result": {"faq_id": faq_id}, "undo": {"faq_id": faq_id, "question": question}}


def _forget_undo(db: Session, user, undo: dict) -> dict:
    from src.services import faq_learning
    faq_learning.teach(db, undo["faq_id"], undo["question"])
    return {"taught": undo["question"]}


# --- Bot settings (Inbox → Bot settings, onboarding_bot.save_settings) -----------------------------

def _bot_after(db: Session, args: dict) -> tuple:
    from src.services import onboarding_bot
    now = onboarding_bot.get_settings(db)
    enabled = bool(now.get("enabled"))
    triggers = list(now.get("triggers") or [])
    if "enabled" in args:
        enabled = bool(args["enabled"])
    for t in args.get("add_triggers") or []:
        t = (t or "").strip()[:25]
        if t and t not in triggers:
            triggers.append(t)
    gone = {(t or "").strip().lower() for t in args.get("remove_triggers") or []}
    triggers = [t for t in triggers if t.lower() not in gone]
    if enabled and not triggers:
        raise cc.ActionProblem("Name at least one button that starts the bot.")
    return now, enabled, triggers


def _bot_preview(db: Session, user, args: dict) -> dict:
    now, enabled, triggers = _bot_after(db, args or {})
    changes = []
    if bool(now.get("enabled")) != enabled:
        changes.append({"label": "WhatsApp bot", "before": cc.show(bool(now.get("enabled"))), "after": cc.show(enabled)})
    if list(now.get("triggers") or []) != triggers:
        changes.append({"label": "Buttons that start the bot", "before": cc.show(now.get("triggers") or []),
                        "after": cc.show(triggers)})
    if not changes:
        raise cc.ActionProblem("Nothing changes: the bot's settings already say this.")
    notes = ["With the bot off, every new message waits for the team in the Inbox."] if not enabled else []
    return {"summary": "Bot settings: " + ", ".join(c["label"] for c in changes), "changes": changes, "notes": notes}


def _bot_apply(db: Session, user, args: dict) -> dict:
    from src.services import onboarding_bot
    now, enabled, triggers = _bot_after(db, args or {})
    onboarding_bot.save_settings(db, enabled, triggers)
    return {"result": {"enabled": enabled, "triggers": triggers},
            "undo": {"enabled": bool(now.get("enabled")), "triggers": list(now.get("triggers") or [])}}


def _bot_undo(db: Session, user, undo: dict) -> dict:
    from src.services import onboarding_bot
    onboarding_bot.save_settings(db, bool(undo["enabled"]), list(undo["triggers"]))
    return {"restored": undo}


TABS = ("whatsapp-inbox",)

cc.register(cc.Action("faq.teach", "Teach the bot a question", _teach_preview, _teach_apply, _teach_undo,
                      tabs=TABS, open_tab="whatsapp-inbox", schema={"faq_id": "str", "question": "str"}))
cc.register(cc.Action("faq.forget", "Forget a taught question", _forget_preview, _forget_apply, _forget_undo,
                      tabs=TABS, open_tab="whatsapp-inbox", schema={"faq_id": "str", "question": "str"}))
cc.register(cc.Action("bot.settings", "WhatsApp bot settings", _bot_preview, _bot_apply, _bot_undo,
                      tabs=TABS, open_tab="whatsapp-inbox",
                      schema={"enabled": "bool", "add_triggers": "list", "remove_triggers": "list"}))


# --- Typed commands ---------------------------------------------------------------------------------

_C = re.I | re.S
_TEACH = [
    re.compile(r"^(?:please\s+)?teach\s+(?:the\s+)?bot\s*[:\-–]?\s*[\"“'‘](?P<q>[^\"”'’]{2,300})[\"”'’]\s*"
               r"(?:is\s+answered\s+by|=|->|→|means|goes\s+to|with|answer\s+with|ka\s+jawab)\s*(?:the\s+)?(?:answer\s+)?"
               r"[\"“'‘]?(?P<f>[^\"”'’]{2,120}?)[\"”'’]?(?:\s+answer)?[.!]?$", _C),
    re.compile(r"^(?:bot\s+ko\s+)?(?:sikhao|sikha\s+do)\s*[:\-–]?\s*[\"“'‘](?P<q>[^\"”'’]{2,300})[\"”'’]\s*(?:ka\s+jawab|=|->|→)\s*"
               r"[\"“'‘]?(?P<f>[^\"”'’]{2,120}?)[\"”'’]?(?:\s+hai)?[.!]?$", _C),
]
_FORGET = re.compile(r"^(?:please\s+)?(?:forget|unteach)\s+(?:the\s+)?(?:taught\s+)?(?:question\s+)?[\"“'‘](?P<q>[^\"”'’]{2,300})[\"”'’]\s*"
                     r"(?:for|from|->|→)\s*(?:the\s+)?(?:answer\s+)?[\"“'‘]?(?P<f>[^\"”'’]{2,120}?)[\"”'’]?[.!]?$", _C)
_BOT_OFF = re.compile(r"^(?:please\s+)?(?:turn|switch)\s+(?:off|on)\s+(?:the\s+)?(?:whatsapp\s+)?(?:onboarding\s+)?bot[.!]?$"
                      r"|^(?:please\s+)?(?:turn|switch)\s+(?:the\s+)?(?:whatsapp\s+)?(?:onboarding\s+)?bot\s+(?:off|on)[.!]?$"
                      r"|^(?:please\s+)?(?:disable|enable|pause|resume)\s+(?:the\s+)?(?:whatsapp\s+)?(?:onboarding\s+)?bot[.!]?$"
                      r"|^(?:whatsapp\s+)?bot\s+(?:band|chalu|shuru|on|off)\s+(?:karo|kar\s+do)[.!]?$", _C)
_TRIGGER = re.compile(r"^(?:please\s+)?(?P<how>add|remove|delete)\s+(?:a\s+|the\s+)?(?:bot\s+)?(?:start(?:ing)?\s+)?"
                      r"(?:button|trigger)s?\s*(?:that\s+starts\s+the\s+bot)?\s*[:\-–]?\s*(?P<x>.+)$", _C)

@cc.reader
def read(db: Session, user, t: str, lang: str) -> Optional[dict]:
    """The typed commands for teaching the bot and its settings, as a card; None for anything else."""
    for p in _TEACH:
        m = p.match(t)
        if m:
            faq = find_faq(m.group("f"))
            if faq is None:
                return cc.problem_card(lang, cc._L(lang, "DISHA could not find that answer. Use the answer's name as the "
                                                   "Inbox's “teach the bot” list shows it.",
                                             "DISHA ko woh jawab nahi mila. Inbox ki “teach the bot” list wala naam likhiye.",
                                             "DISHA को वह जवाब नहीं मिला। Inbox की “teach the bot” सूची वाला नाम लिखिए।"))
            return cc.offer(db, user, lang, "faq.teach", {"faq_id": faq, "question": m.group("q").strip()})
    m = _FORGET.match(t)
    if m:
        faq = find_faq(m.group("f"))
        if faq is None:
            return cc.problem_card(lang, "DISHA could not find that answer.")
        return cc.offer(db, user, lang, "faq.forget", {"faq_id": faq, "question": m.group("q").strip()})
    if _BOT_OFF.match(t):
        on = bool(re.search(r"\b(on|enable|resume|chalu|shuru)\b", t, re.I))
        return cc.offer(db, user, lang, "bot.settings", {"enabled": on})
    m = _TRIGGER.match(t)
    if m:
        items = [i.strip(" \"'“”‘’") for i in cc.split_items(m.group("x"))]
        key = "add_triggers" if m.group("how").lower() == "add" else "remove_triggers"
        return cc.offer(db, user, lang, "bot.settings", {key: [i for i in items if i]})
    return None
