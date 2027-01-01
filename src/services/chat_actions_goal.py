"""
Change it by chat, Campaign Insights' part (1 Jan 2027; services/chat_changes): the revenue goal the growth
agent plans from (business_context.set_revenue_goal). The same roles and tabs as Campaign Insights; a
preview card first, saved only on Apply. Registered when src/main.py imports this file.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from src.services import chat_changes as cc


# --- Revenue goal (Campaign Insights, business_context.set_revenue_goal) ---------------------------

def _inr(v: Optional[int]) -> str:
    if not v:
        return "No goal"
    if v >= 10_000_000:
        return f"₹{v / 10_000_000:g} crore"
    if v >= 100_000:
        return f"₹{v / 100_000:g} lakh"
    return f"₹{v:,}"


def _goal_show(g: Optional[dict]) -> str:
    return f"{_inr(g['inr'])}, {g['from']} to {g['to']}" if g else "No goal"


def _goal_args(args: dict) -> tuple:
    inr = args.get("inr")
    start, end = args.get("start"), args.get("end")
    if inr:
        try:
            s, e = date.fromisoformat(start), date.fromisoformat(end)
        except (TypeError, ValueError):
            raise cc.ActionProblem("A goal needs a start and an end date, like 2026-10-01 to 2026-12-31.")
        if e < s:
            raise cc.ActionProblem("The goal ends before it starts.")
        return int(inr), s.isoformat(), e.isoformat()
    return None, None, None


def _goal_preview(db: Session, user, args: dict) -> dict:
    from src.services import business_context
    inr, start, end = _goal_args(args or {})
    before = business_context.revenue_goal(db)
    after = {"inr": inr, "from": start, "to": end} if inr else None
    if before == after:
        raise cc.ActionProblem("Nothing changes: the revenue goal already says this.")
    return {"summary": "Revenue goal", "changes": [{"label": "Revenue goal", "before": _goal_show(before),
                                                    "after": _goal_show(after)}],
            "notes": ["The growth agent plans from this goal."]}


def _goal_apply(db: Session, user, args: dict) -> dict:
    from src.services import business_context
    inr, start, end = _goal_args(args or {})
    before = business_context.revenue_goal(db)
    business_context.set_revenue_goal(db, inr, start, end)
    return {"result": {"inr": inr, "from": start, "to": end}, "undo": {"before": before}}


def _goal_undo(db: Session, user, undo: dict) -> dict:
    from src.services import business_context
    b = undo.get("before")
    business_context.set_revenue_goal(db, b["inr"] if b else None, b["from"] if b else None, b["to"] if b else None)
    return {"restored": b}


TABS = ("whatsapp-insights",)

cc.register(cc.Action("goal.revenue", "Revenue goal", _goal_preview, _goal_apply, _goal_undo,
                      tabs=TABS, open_tab="whatsapp-insights", schema={"inr": "int", "start": "date", "end": "date"}))


# --- Typed commands ---------------------------------------------------------------------------------

_C = re.I | re.S
_GOAL = re.compile(r"^(?:please\s+)?(?:set|change|make|update)\s+(?:the\s+|our\s+)?revenue\s+goal\s*(?:to|:|=)?\s*"
                   r"(?P<amt>(?:₹|rs\.?|inr)?\s*[\d,.]+\s*(?:crore|cr|lakh|lac|l|k)?)\s*"
                   r"(?:from|between)\s+(?P<s>\d{4}-\d{2}-\d{2})\s+(?:to|and|until|till|-)\s+(?P<e>\d{4}-\d{2}-\d{2})[.!]?$", _C)
_GOAL_CLEAR = re.compile(r"^(?:please\s+)?(?:clear|remove|delete)\s+(?:the\s+|our\s+)?revenue\s+goal[.!]?$", _C)



def _amount(text: str) -> Optional[int]:
    m = re.match(r"(?:₹|rs\.?|inr)?\s*([\d,.]+)\s*(crore|cr|lakh|lac|l|k)?", text.strip(), re.I)
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    n *= {"crore": 1e7, "cr": 1e7, "lakh": 1e5, "lac": 1e5, "l": 1e5, "k": 1e3}.get(unit, 1)
    return int(round(n)) if n > 0 else None



@cc.reader
def read(db: Session, user, t: str, lang: str) -> Optional[dict]:
    """"Set/clear revenue goal ..." as a card; None for anything else."""
    m = _GOAL.match(t)
    if m:
        inr = _amount(m.group("amt"))
        if not inr:
            return cc.problem_card(lang, "DISHA could not read the amount.")
        return cc.offer(db, user, lang, "goal.revenue", {"inr": inr, "start": m.group("s"), "end": m.group("e")})
    if _GOAL_CLEAR.match(t):
        return cc.offer(db, user, lang, "goal.revenue", {"inr": None})
    return None


