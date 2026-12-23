"""
Daily Brief Agent (24 Dec 2026): yesterday in six numbers, and what to do today.

Counted for yesterday (an IST day) against the day before, with the last seven
days for a small trend line:
- messages sent by campaigns, replies (and how many people replied),
  documents uploaded, applications (documents submitted), follow-ups sent and
  the agents' own runs (agent_runs).
Then today's list: overdue team tasks, open questions waiting for the team,
the Lead Priority Agent's top leads, the Drop-off Rescuer's proposals waiting
for approval and the Campaign Planner's first pick (the brief runs after them).

Fixed rules, no AI model. Its one agent_runs row per day takes the team's "Useful"
or "Not useful".
"""
from datetime import date, datetime, timedelta
from typing import Callable, List

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.models.agent_runs import AgentRun
from src.models.inbox import AttentionTicket, FollowUp, OnboardingDocument, WhatsAppConversation, WhatsAppMessage
from src.models.whatsapp import WhatsAppCampaignRecipient

TREND_DAYS = 7


def _counters(db: Session) -> List[dict]:
    """Each card: key, label, icon, and how to count it between two UTC instants."""
    def count(col, *extra) -> Callable:
        def run(a, b):
            q = db.query(func.count()).select_from(col.class_).filter(col >= a, col < b, *extra)
            return int(q.scalar() or 0)
        return run

    def distinct_repliers(a, b):
        return int(db.query(func.count(func.distinct(WhatsAppMessage.phone)))
                   .filter(WhatsAppMessage.direction == "IN", WhatsAppMessage.created_at >= a,
                           WhatsAppMessage.created_at < b).scalar() or 0)

    return [
        {"key": "sent", "label": "Messages sent", "icon": "send", "count": count(WhatsAppCampaignRecipient.sent_at)},
        {"key": "replies", "label": "Replies", "icon": "forum",
         "count": count(WhatsAppMessage.created_at, WhatsAppMessage.direction == "IN"), "people": distinct_repliers},
        {"key": "documents", "label": "Documents uploaded", "icon": "upload_file",
         "count": count(OnboardingDocument.uploaded_at)},
        {"key": "applications", "label": "Applications", "icon": "assignment_turned_in",
         "count": count(WhatsAppConversation.documents_submitted_at)},
        {"key": "followups", "label": "Follow-ups sent", "icon": "event_repeat", "count": count(FollowUp.sent_at)},
        {"key": "agent_actions", "label": "Agent actions", "icon": "smart_toy",
         "count": count(AgentRun.created_at, AgentRun.outcome != "failed")},
    ]


def _delta(y: int, b: int):
    if b == 0:
        return None if y == 0 else 1.0
    return round((y - b) / b, 3)


def _today(db: Session, at: datetime) -> List[dict]:
    from src.services import agent_desk, dispositions as dz
    todo = []
    overdue = int(db.query(func.count()).select_from(FollowUp).filter(
        FollowUp.status.in_(("scheduled", "waiting")), FollowUp.wants == dz.TASK, FollowUp.due_at < at).scalar() or 0)
    due_today = int(db.query(func.count()).select_from(FollowUp).filter(
        FollowUp.status.in_(("scheduled", "waiting")), FollowUp.wants == dz.TASK, FollowUp.due_at >= at,
        FollowUp.due_at < at + timedelta(hours=14)).scalar() or 0)
    tickets = int(db.query(func.count()).select_from(AttentionTicket)
                  .filter(AttentionTicket.resolved_at.is_(None)).scalar() or 0)
    if overdue:
        todo.append({"key": "overdue", "icon": "alarm", "tone": "bad", "count": overdue,
                     "text": f"{overdue} team task{'s' if overdue != 1 else ''} overdue", "tab": "dispositions"})
    if due_today:
        todo.append({"key": "due_today", "icon": "event_available", "tone": "warn", "count": due_today,
                     "text": f"{due_today} task{'s' if due_today != 1 else ''} due today", "tab": "dispositions"})
    if tickets:
        todo.append({"key": "tickets", "icon": "support_agent", "tone": "warn", "count": tickets,
                     "text": f"{tickets} question{'s' if tickets != 1 else ''} waiting for the team", "tab": "whatsapp-inbox"})
    snap = agent_desk.load(db, "lead_priority")
    items = ((snap or {}).get("result") or {}).get("items") or []
    if items:
        todo.append({"key": "priority", "icon": "local_fire_department", "tone": "good", "count": len(items),
                     "text": f"Call the top {min(5, len(items))} on the Lead Priority list first", "tab": "applications"})
    snap = agent_desk.load(db, "dropoff_rescuer")
    props = ((snap or {}).get("result") or {}).get("proposals") or []
    if snap and props:
        decided = agent_desk.outcomes(db, [p.get("run_id") for p in props])
        waiting = sum(1 for p in props if (decided.get(p.get("run_id")) or {}).get("outcome", "pending") == "pending")
        if waiting:
            todo.append({"key": "rescues", "icon": "health_and_safety", "tone": "info", "count": waiting,
                         "text": f"Approve or reject {waiting} drop-off rescue{'s' if waiting != 1 else ''}",
                         "tab": "applications"})
    snap = agent_desk.load(db, "campaign_planner")
    plans = ((snap or {}).get("result") or {}).get("proposals") or []
    if plans:
        p = plans[0]
        todo.append({"key": "campaign", "icon": "campaign", "tone": "info", "count": p["messages"],
                     "text": f"Plan: {p['category']} in {p['district']}, {p['messages']} messages", "tab": "whatsapp-campaign"})
    return todo


def build(db: Session, at: datetime, limit: int = 1) -> dict:
    """{"day", "cards", "today"}: the worker's output."""
    from src.services.agent_desk import aware, ist_day, ist_day_bounds
    at = aware(at)
    yesterday: date = ist_day(at) - timedelta(days=1)
    cards = []
    for c in _counters(db):
        series = []
        for back in range(TREND_DAYS - 1, -1, -1):
            a, b = ist_day_bounds(yesterday - timedelta(days=back))
            series.append(c["count"](a, b))
        a, b = ist_day_bounds(yesterday - timedelta(days=1))
        before = c["count"](a, b)
        y = series[-1]
        card = {"key": c["key"], "label": c["label"], "icon": c["icon"], "yesterday": y, "before": before,
                "delta": _delta(y, before), "series": series}
        if "people" in c:
            ya, yb = ist_day_bounds(yesterday)
            card["people"] = c["people"](ya, yb)
        cards.append(card)
    return {"day": yesterday.isoformat(), "cards": cards, "today": _today(db, at)}


from src.services import agent_desk as _desk  # noqa: E402  (the platform desk runs it)
_desk.register("daily_brief", build)
