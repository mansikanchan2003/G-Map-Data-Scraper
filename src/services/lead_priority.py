"""
Lead Priority Agent (24 Dec 2026): every morning, which leads to call first.

Fixed rules over what DISHA already knows of each lead, each worth points
(0-100 in all), and a short reason made of the strongest ones, e.g.
"Replied yesterday + PAN pending + SBI branch 12 km". Unlike the Applications
tab's "Who to call today" (call_plan.ranked_today: callbacks and timing), it
weighs intent and SBI coverage and learns from the team's verdicts: each lead
is one agent_runs row that "Called" accepts and "Not useful" rejects, and the
Agent Quality page shows how often each factor led to a useful call.

Left out: anyone who opted out, whose documents are in (Eko Acquisition's now),
who said no, whose application was removed, or who never wrote to us.
"""
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from src.models.application import ApplicationRemoval, QualifiedLead
from src.models.inbox import FollowUp, OnboardingDocument, WhatsAppConversation, WhatsAppMessage
from src.services import dispositions as dz

LOOKBACK = timedelta(days=30)
BRANCH_NEAR_KM = 50

# Points for each factor, and how they read in a reason.
POINTS = {
    "replied_1d": 30, "replied_3d": 20, "replied_7d": 10,
    "intent_high": 25, "intent_medium": 15, "intent_low": 5,
    "callback_due": 15, "docs_pending": 15, "positive_disposition": 10,
    "can_invest": 10, "branch_near": 10, "awaiting_us": 10,
}
FACTOR_LABELS = {
    "replied_1d": "Replied in the last day", "replied_3d": "Replied in the last 3 days",
    "replied_7d": "Replied this week", "intent_high": "High intent", "intent_medium": "Medium intent",
    "intent_low": "Low intent", "callback_due": "Callback due", "docs_pending": "Documents pending",
    "positive_disposition": "Positive disposition", "can_invest": "Can invest",
    "branch_near": "SBI branch near", "awaiting_us": "Waiting for our reply",
}
REASON_ORDER = ["replied_1d", "replied_3d", "replied_7d", "callback_due", "docs_pending", "branch_near",
                "awaiting_us", "intent_high", "positive_disposition", "can_invest", "intent_medium", "intent_low"]
CLOSED_STEPS = ("NOT_ELIGIBLE", "NOT_SERVED", "NOT_INVESTING", "ESAF_DECLINED", "SUBMITTED")
DOC_STEPS = ("AWAIT_DOCS", "AWAIT_UPLOAD")
SHORT_DOC = {"pan": "PAN", "aadhaar": "Aadhaar", "photo": "photo"}


def _aware(at):
    from src.services.agent_desk import aware
    return aware(at)


def lead_id(phone: str) -> str:
    """An item's id that does not show the number (members see the list too)."""
    import hashlib
    return hashlib.sha1(phone.encode()).hexdigest()[:12]


def _ago(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600
    if hours < 24:
        return "today" if hours < 12 else "yesterday"
    days = int(hours // 24)
    return "yesterday" if days == 1 else f"{days} days ago"


def _missing(db: Session, conv: WhatsAppConversation) -> List[str]:
    from src.services import onboarding_bot as bot
    keys = [k for (k,) in db.query(OnboardingDocument.doc_type).filter(OnboardingDocument.phone == conv.phone)]
    done = bot.rows_done(keys)
    return [SHORT_DOC.get(d["key"], d["label"]) for d in bot.required_for(conv) if d["key"] not in done]


def score(db: Session, conv: WhatsAppConversation, at: datetime, qualified: Optional[QualifiedLead],
          last_in: bool, callback: bool) -> Dict:
    """{"score", "factors": [keys], "reasons": [short words]} for one lead."""
    from src.services import interest_rules
    factors, reasons = [], []

    def add(key, words):
        factors.append(key)
        reasons.append(words)

    since = at - _aware(conv.last_inbound_at)
    if since <= timedelta(days=1):
        add("replied_1d", f"replied {_ago(since)}")
    elif since <= timedelta(days=3):
        add("replied_3d", f"replied {_ago(since)}")
    elif since <= timedelta(days=7):
        add("replied_7d", f"replied {_ago(since)}")
    if last_in:
        add("awaiting_us", "waiting for our reply")
    if callback:
        add("callback_due", "callback due")
    if conv.bot_step in DOC_STEPS:
        missing = _missing(db, conv)
        if missing:
            add("docs_pending", " + ".join(missing[:2]) + " pending")
    data = conv.bot_data or {}
    if data.get("can_invest") is True:
        add("can_invest", "can invest")
    if conv.disposition and dz.group(conv.disposition) == "positive":
        add("positive_disposition", (dz.label(conv.disposition) or "interested").lower())
    if qualified is not None and qualified.branch_distance_km is not None \
            and qualified.branch_distance_km <= BRANCH_NEAR_KM:
        add("branch_near", f"SBI branch {round(qualified.branch_distance_km)} km")
    level = interest_rules.rate(db, conv)["level"]
    if level in ("high", "medium", "low"):
        add(f"intent_{level}", f"{level} intent")
    total = min(100, sum(POINTS[f] for f in factors))
    # The reason leads with what a caller needs most: recency, what is pending, the branch.
    ordered = [r for _, r in sorted(zip(factors, reasons), key=lambda fr: REASON_ORDER.index(fr[0]))]
    return {"score": total, "factors": factors, "reasons": ordered, "intent": level}


def build(db: Session, at: datetime, limit: int = 20) -> dict:
    """The morning's ranked list: {"items", "considered", "excluded"} (the worker's output)."""
    from src.services import opt_out
    at = _aware(at)
    excluded = {"opted_out": 0, "documents_in": 0, "said_no": 0, "removed": 0, "closed": 0}
    convs = (db.query(WhatsAppConversation)
             .filter(WhatsAppConversation.last_inbound_at.isnot(None),
                     WhatsAppConversation.last_inbound_at >= at - LOOKBACK).all())
    if not convs:
        return {"items": [], "considered": 0, "excluded": excluded}
    phones = [c.phone for c in convs]
    out_phones = opt_out.phones(db)
    removed = {p for (p,) in db.query(ApplicationRemoval.phone).filter(ApplicationRemoval.phone.in_(phones))}
    qualified = {q.phone: q for q in db.query(QualifiedLead).filter(QualifiedLead.phone.in_(phones))}
    callbacks = {p for (p,) in db.query(FollowUp.phone).filter(
        FollowUp.phone.in_(phones), FollowUp.status.in_(("scheduled", "waiting")),
        FollowUp.purpose.in_(("callback_due", "callback_confirm")), FollowUp.due_at <= at + timedelta(hours=14))}

    items = []
    for conv in convs:
        if conv.phone in out_phones:
            excluded["opted_out"] += 1
            continue
        if conv.documents_submitted_at:
            excluded["documents_in"] += 1
            continue
        if conv.phone in removed:
            excluded["removed"] += 1
            continue
        if conv.disposition and dz.group(conv.disposition) == "negative":
            excluded["said_no"] += 1
            continue
        if (conv.bot_step or "") in CLOSED_STEPS:
            excluded["closed"] += 1
            continue
        last = (db.query(WhatsAppMessage.direction).filter(WhatsAppMessage.phone == conv.phone)
                .order_by(WhatsAppMessage.created_at.desc()).first())
        s = score(db, conv, at, qualified.get(conv.phone), bool(last and last[0] == "IN"),
                  conv.phone in callbacks)
        q = qualified.get(conv.phone)
        reason = " + ".join(s["reasons"][:3]) or "wrote to us recently"
        items.append({
            "id": lead_id(conv.phone), "phone": conv.phone, "name": conv.profile_name or "Lead",
            "score": s["score"], "factors": s["factors"], "intent": s["intent"],
            "reason": reason[:1].upper() + reason[1:], "step": conv.bot_step,
            "stage": (conv.bot_data or {}).get("stage"),
            "disposition": dz.label(conv.disposition) if conv.disposition else None,
            "district": q.district if q else None, "state": q.state if q else None,
            "branch_km": round(q.branch_distance_km, 1) if q and q.branch_distance_km is not None else None,
            "last_reply_at": _aware(conv.last_inbound_at).isoformat(),
            "summary": f"{s['score']} points: {reason}",
        })
    # Highest score first; the most recent reply first among equal scores.
    items.sort(key=lambda i: (-i["score"], -datetime.fromisoformat(i["last_reply_at"]).timestamp()))
    for rank, it in enumerate(items[:limit], start=1):
        it["rank"] = rank
    return {"items": items[:limit], "considered": len(convs), "excluded": excluded}


def factor_stats(db: Session, days: int = 30) -> List[dict]:
    """How often a lead with each factor was called (accepted) against marked not useful (rejected)."""
    from src.models.agent_runs import AgentRun
    from src.services.agent_desk import now
    since = now() - timedelta(days=days)
    runs = (db.query(AgentRun.evaluation, AgentRun.outcome)
            .filter(AgentRun.agent == "lead_priority", AgentRun.created_at >= since,
                    AgentRun.outcome.in_(("accepted", "rejected"))).all())
    stats: Dict[str, Dict[str, int]] = {}
    for ev, outcome in runs:
        for f in (ev or {}).get("factors") or []:
            s = stats.setdefault(f, {"called": 0, "not_useful": 0})
            s["called" if outcome == "accepted" else "not_useful"] += 1
    return [{"factor": f, "label": FACTOR_LABELS.get(f, f), **v,
             "useful_rate": round(v["called"] / (v["called"] + v["not_useful"]), 2)}
            for f, v in sorted(stats.items(), key=lambda kv: -(kv[1]["called"] + kv[1]["not_useful"]))]


from src.services import agent_desk as _desk  # noqa: E402  (the platform desk runs it)
_desk.register("lead_priority", build)
