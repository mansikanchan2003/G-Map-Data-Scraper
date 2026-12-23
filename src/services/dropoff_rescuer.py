"""
Drop-off Rescuer (24 Dec 2026): leads stuck at one step for days, and what would bring them back.

Each morning it finds people who stopped at the language, PIN, education,
franchise, investment, documents or ESAF registration (payment) step and have
not written for the step's number of days, and proposes either a nudge (an
approved template, or the bot's own text inside the 24-hour window, in the
language they chat in) or a call task.

Nothing is sent by this agent. A person approves each proposal; approving
creates one Follow-up (created_by "dropoff_rescuer:<email>") that the Follow-up
Planner's thread sends with every one of its checks: opt-outs, the 24-hour window
(outside it only an approved template, and only to High or Medium interest),
documents already in, a reply before it was due. Approval itself checks the
switch, the opt-out list and the number guard first, and puts a nudge due outside
quiet hours (QUIET_START to QUIET_END IST) at the next 11:00.

It does not do the Reminder Bot's work (nudges an hour after the bot's question,
inside the window) or the Follow-up Planner's (whatever a disposition planned):
anyone with a pending follow-up is left to the Planner, and anyone the bot asked
within the last day is still the Reminder Bot's.
"""
import hashlib
import uuid
from datetime import datetime, time, timedelta
from typing import Dict, Optional

from sqlalchemy.orm import Session

from src.models.application import ApplicationRemoval
from src.models.inbox import FollowUp, WhatsAppConversation
from src.services import dispositions as dz

IST_MORNING = time(11, 0)
QUIET_START, QUIET_END = 19, 9     # IST hours: nothing is due to a lead from 19:00 to 09:00
RECENT_RESCUE = timedelta(days=7)
CREATED_BY = "dropoff_rescuer"

# Step -> (what it is called, days without a word before it counts as stuck, nudge purpose or None for a call).
STEPS: Dict[str, tuple] = {
    "CHOOSE_LANG": ("Language", 3, "choose_language"),
    "AWAIT_PIN": ("PIN code", 2, "more_info"),
    "AWAIT_EDUCATION": ("Education", 2, "more_info"),
    "AWAIT_FRANCHISE": ("Franchise choice", 2, "more_info"),
    "AWAIT_INVEST": ("Investment", 3, "more_info"),
    "AWAIT_DOCS": ("Documents", 2, "docs_reminder"),
    "AWAIT_UPLOAD": ("Document upload", 2, "docs_reminder"),
    "ESAF_INTERESTED": ("ESAF registration (payment)", 3, None),
}
LANG_NAMES = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish", "gu": "Gujarati", "pa": "Punjabi",
              "mr": "Marathi", "bn": "Bengali", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
              "ml": "Malayalam", "or": "Odia"}


def _aware(at):
    from src.services.agent_desk import aware
    return aware(at)


def proposal_id(phone: str, step: str) -> str:
    return hashlib.sha1(f"{phone}|{step}".encode()).hexdigest()[:12]


def _variant(db: Session, conv: WhatsAppConversation) -> str:
    from src.services import nudge_messages, reply_language
    try:
        lang, latin = reply_language.last_reply(db, conv)
    except Exception:
        lang, latin = (conv.bot_data or {}).get("lang") or "en", False
    return nudge_messages.variant_for(lang, latin)


def _template(db: Session, purpose: str, variant: str):
    """The approved template for this nudge: the lead's language first, else English."""
    from src.services import nudge_templates
    return nudge_templates.approved(db, purpose, variant) or (
        nudge_templates.approved(db, purpose, "en") if variant != "en" else None)


def build(db: Session, at: datetime, limit: int = 25) -> dict:
    """{"proposals", "considered", "excluded"}: the worker's output."""
    from src.models.agent_runs import AgentRun
    from src.services import inbox, interest_rules, nudge_messages, opt_out

    at = _aware(at)
    excluded = {"opted_out": 0, "documents_in": 0, "removed": 0, "said_no": 0, "with_team": 0,
                "planner_has_it": 0, "rescued_recently": 0, "reminder_bot_still_on_it": 0}
    convs = (db.query(WhatsAppConversation)
             .filter(WhatsAppConversation.bot_step.in_(list(STEPS)),
                     WhatsAppConversation.last_inbound_at.isnot(None),
                     WhatsAppConversation.last_inbound_at <= at - timedelta(days=min(s[1] for s in STEPS.values())),
                     WhatsAppConversation.last_inbound_at >= at - timedelta(days=45)).all())
    phones = [c.phone for c in convs]
    if not phones:
        return {"proposals": [], "considered": 0, "excluded": excluded}
    out_phones = opt_out.phones(db)
    removed = {p for (p,) in db.query(ApplicationRemoval.phone).filter(ApplicationRemoval.phone.in_(phones))}
    pending = {p for (p,) in db.query(FollowUp.phone).filter(FollowUp.phone.in_(phones),
                                                              FollowUp.status.in_(("scheduled", "waiting")))}
    rescued = {p for (p,) in db.query(FollowUp.phone).filter(
        FollowUp.phone.in_(phones), FollowUp.created_by.like(f"{CREATED_BY}:%"),
        FollowUp.created_at >= at - RECENT_RESCUE)}
    turned_down = {s for (s,) in db.query(AgentRun.subject_id).filter(
        AgentRun.agent == "dropoff_rescuer", AgentRun.outcome == "rejected",
        AgentRun.created_at >= at - RECENT_RESCUE)}

    proposals = []
    for conv in convs:
        label, days, purpose = STEPS[conv.bot_step]
        idle = at - _aware(conv.last_inbound_at)
        if idle < timedelta(days=days):
            continue
        if conv.phone in out_phones:
            excluded["opted_out"] += 1
        elif conv.documents_submitted_at:
            excluded["documents_in"] += 1
        elif conv.phone in removed:
            excluded["removed"] += 1
        elif conv.disposition and dz.group(conv.disposition) == "negative":
            excluded["said_no"] += 1
        elif conv.needs_attention or conv.bot_paused or conv.handled_by:
            excluded["with_team"] += 1
        elif conv.phone in pending:
            excluded["planner_has_it"] += 1
        elif conv.phone in rescued or conv.phone in turned_down:
            excluded["rescued_recently"] += 1
        elif _aware(conv.last_message_at) and at - _aware(conv.last_message_at) < timedelta(hours=20):
            excluded["reminder_bot_still_on_it"] += 1
        else:
            interest = (interest_rules.of(db, conv) or {}).get("level", "low")
            if interest == "not_interested":
                excluded["said_no"] += 1
                continue
            variant = _variant(db, conv)
            in_window = _aware(conv.last_inbound_at) + inbox.REPLY_WINDOW > at
            template = _template(db, purpose, variant) if purpose else None
            if purpose and (in_window or (interest in interest_rules.INTERESTED and template is not None)):
                action = "nudge"
                channel = "bot text (inside 24 hours)" if in_window else f"approved template {template.name}"
                preview = nudge_messages.text(purpose, variant)
            else:
                action, channel, preview = "call", "call task for the team", None
            why_call = None
            if action == "call":
                why_call = ("no nudge fits this step" if not purpose else
                            "no approved template in their language" if template is None else
                            f"{interest} interest: after 24 hours only High or Medium get a template")
            days_idle = int(idle.total_seconds() // 86400)
            reason = f"Stuck at {label} for {days_idle} days" + (f"; {why_call}" if why_call else "")
            proposals.append({
                "id": proposal_id(conv.phone, conv.bot_step), "phone": conv.phone,
                "name": conv.profile_name or "Lead", "step": conv.bot_step, "step_label": label,
                "days_stuck": days_idle, "action": action, "purpose": purpose, "variant": variant,
                "language": LANG_NAMES.get(variant, variant), "channel": channel, "preview": preview,
                "interest": interest, "reason": reason,
                "summary": f"{action}: {reason}",
            })
    proposals.sort(key=lambda p: ({"high": 0, "medium": 1}.get(p["interest"], 2), -p["days_stuck"]))
    return {"proposals": proposals[:limit], "considered": len(convs), "excluded": excluded}


def due_at(now: datetime) -> datetime:
    """Now, unless it is quiet hours in India: then the next 11:00 IST."""
    from src.services.agent_desk import IST
    local = now.astimezone(IST)
    if QUIET_END <= local.hour < QUIET_START:
        return now
    day = local.date() if local.hour < QUIET_END else local.date() + timedelta(days=1)
    return datetime.combine(day, IST_MORNING, tzinfo=IST).astimezone(now.tzinfo)


class Refused(Exception):
    """Approval refused, with words for the team."""


def approve(db: Session, proposal: dict, by: str, now: Optional[datetime] = None) -> FollowUp:
    """
    Turn one approved proposal into a Follow-up the Planner's thread carries out.
    Checks the switch, the opt-out list and the number guard first; refuses if
    the lead is no longer stuck where the proposal found them.
    """
    from src.services import agent_controls, number_health, opt_out
    from src.services.agent_desk import now as _now
    now = now or _now()
    if not agent_controls.is_on(db, "dropoff_rescuer"):
        raise Refused("The Drop-off Rescuer is switched off")
    conv = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == proposal["phone"]).first()
    if conv is None:
        raise Refused("This lead's chat is gone")
    if conv.bot_step != proposal["step"] or conv.documents_submitted_at:
        raise Refused("The lead has moved on since this was proposed")
    if proposal["action"] == "nudge":
        if opt_out.blocks_followups(opt_out.entry(db, conv.phone)):
            raise Refused("They asked not to be messaged")
        guard = number_health.check(db)
        if not guard.get("go", True):
            raise Refused("The number guard says wait: " + (guard.get("reason") or "the number needs rest"))
        f = FollowUp(followup_id=uuid.uuid4().hex, phone=conv.phone, disposition=conv.disposition or "dropoff_rescue",
                     purpose=proposal["purpose"], owner=dz.BOT, wants=dz.NUDGE, due_at=due_at(now),
                     status="scheduled", attempt=1, expects_reply=False, cancel_on_reply=True,
                     language=proposal.get("variant"), created_by=f"{CREATED_BY}:{by}", created_at=now,
                     note=f"Drop-off Rescuer: {proposal['reason']}"[:500])
    else:
        task = f"Call: stuck at {proposal['step_label']} for {proposal['days_stuck']} days"
        f = FollowUp(followup_id=uuid.uuid4().hex, phone=conv.phone, disposition=conv.disposition or "dropoff_rescue",
                     purpose="checking_in", owner=dz.HUMAN, wants=dz.TASK, due_at=due_at(now),
                     status="scheduled", attempt=1, expects_reply=False, cancel_on_reply=False,
                     task=task[:300], created_by=f"{CREATED_BY}:{by}", created_at=now,
                     note=f"Drop-off Rescuer: {proposal['reason']}"[:500])
    db.add(f)
    db.commit()
    return f


from src.services import agent_desk as _desk  # noqa: E402  (the platform desk runs it)
_desk.register("dropoff_rescuer", build)
