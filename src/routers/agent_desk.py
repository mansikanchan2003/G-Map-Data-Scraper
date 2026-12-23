"""
DISHA's daily agents on the page (24 Dec 2026): Lead Priority, Drop-off Rescuer,
Campaign Planner and Daily Brief (services/agent_desk.py).

Reading is for everyone signed in; what an account sees is narrowed the way
the Inbox narrows it (an account limited to AutoGMap's chats, or to the
others, sees only those leads), and a view-only member sees numbers masked.
Acting (run now, a verdict, approve or reject a rescue) is for operators,
managers and the admin: the API gate already refuses members, the demo
account and inbox-only accounts any write, and each route checks again.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.user import User
from src.routers.auth import current_user
from src.services import agent_controls, agent_desk, audit

router = APIRouter(prefix="/api/v1/agent-desk", tags=["Daily agents"])

VERDICTS = {
    "lead_priority": {"called": "accepted", "not_useful": "rejected"},
    "campaign_planner": {"planned": "accepted", "not_now": "rejected"},
    "daily_brief": {"useful": "accepted", "not_useful": "rejected"},
    "dropoff_rescuer": {},  # approve / reject have their own routes
}
PHONE_ROLES = ("admin", "manager", "operator", "demo")


def _can_act(request: Request, user: User) -> bool:
    return (user.role in agent_desk.ACTING_ROLES and not getattr(request.state, "inbox_scope", None)
            and not getattr(request.state, "demo", False))


def _need_act(request: Request, user: User) -> None:
    if not _can_act(request, user):
        raise HTTPException(status_code=403, detail="View only: an operator, manager or the admin acts on agents")


def _agent(agent: str) -> str:
    if agent not in agent_desk.AGENTS:
        raise HTTPException(status_code=404, detail="No such agent")
    return agent


def _mask(phone: Optional[str]) -> Optional[str]:
    return None if not phone else "•••• " + phone[-4:]


def _visible(db: Session, request: Request, phones: set) -> set:
    """The numbers this account may see, by its inbox scope."""
    scope = getattr(request.state, "inbox_scope", None)
    if not scope or not phones:
        return phones
    from src.services import inbox
    ours = inbox.campaign_phones(db, list(phones))
    return phones & ours if scope == "autogmap" else phones - ours


def view(db: Session, request: Request, user: User, agent: str) -> dict:
    snap = agent_desk.load(db, agent) or {}
    result = dict(snap.get("result") or {})
    list_key = {"lead_priority": "items", "dropoff_rescuer": "proposals", "campaign_planner": "proposals"}.get(agent)
    if list_key:
        rows = [dict(r) for r in result.get(list_key) or []]
        decided = agent_desk.outcomes(db, [r.get("run_id") for r in rows])
        phones = {r["phone"] for r in rows if r.get("phone")}
        allowed = _visible(db, request, phones)
        shown = []
        for r in rows:
            if r.get("phone") and r["phone"] not in allowed:
                continue
            d = decided.get(r.get("run_id")) or {}
            r["outcome"], r["verdict"], r["decided_by"] = d.get("outcome", "pending"), d.get("verdict"), d.get("by")
            if r.get("phone") and user.role not in PHONE_ROLES:
                r["phone"] = _mask(r["phone"])
            shown.append(r)
        result[list_key] = shown
    elif agent == "daily_brief" and result.get("run_id"):
        d = agent_desk.outcomes(db, [result["run_id"]]).get(result["run_id"]) or {}
        result["outcome"], result["verdict"] = d.get("outcome", "pending"), d.get("verdict")
    out = {
        "agent": agent, "label": agent_controls.AGENTS[agent]["label"],
        "does": agent_controls.AGENTS[agent]["does"], "enabled": agent_controls.is_on(db, agent),
        "can_act": _can_act(request, user), "day": snap.get("day"), "generated_at": snap.get("generated_at"),
        "trigger": snap.get("trigger"), "result": result if snap else None,
    }
    if agent == "lead_priority":
        from src.services import lead_priority
        out["factor_stats"] = lead_priority.factor_stats(db)
    return out


@router.get("")
def all_agents(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The four agents' latest results in one call (the Dashboard reads it)."""
    return {a: view(db, request, user, a) for a in agent_desk.AGENTS}


@router.get("/{agent}")
def one_agent(agent: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return view(db, request, user, _agent(agent))


@router.post("/{agent}/run")
def run_now(agent: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Run an agent now, in place of waiting for the morning. Refused while it is switched off."""
    _agent(agent)
    _need_act(request, user)
    if not agent_controls.is_on(db, agent):
        raise HTTPException(status_code=409, detail=f"{agent_controls.AGENTS[agent]['label']} is switched off")
    snap = agent_desk.run(db, agent, "manual", user.email)
    audit.note(request, agent=agent, items=len(((snap or {}).get("result") or {}).get(
        "items" if agent == "lead_priority" else "proposals", []) or []))
    return view(db, request, user, agent)


class Verdict(BaseModel):
    verdict: str = Field(min_length=2, max_length=20)


def _find(db: Session, agent: str, item_id: str) -> dict:
    snap = agent_desk.load(db, agent) or {}
    result = snap.get("result") or {}
    if agent == "daily_brief":
        if item_id != "brief" or not result.get("run_id"):
            raise HTTPException(status_code=404, detail="No brief yet")
        return {"run_id": result["run_id"]}
    for r in result.get("items" if agent == "lead_priority" else "proposals") or []:
        if r.get("id") == item_id:
            return r
    raise HTTPException(status_code=404, detail="This item is no longer on the list")


@router.post("/{agent}/items/{item_id}/feedback")
def feedback(agent: str, item_id: str, body: Verdict, request: Request, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    """The team's verdict on one item: the learning loop's signal (Agent Quality counts it)."""
    _agent(agent)
    _need_act(request, user)
    outcome = VERDICTS[agent].get(body.verdict)
    if not outcome:
        raise HTTPException(status_code=422, detail="Unknown verdict for this agent")
    item = _find(db, agent, item_id)
    if not agent_desk.settle(db, item["run_id"], outcome, body.verdict, user.email):
        raise HTTPException(status_code=409, detail="Already decided")
    audit.note(request, agent=agent, verdict=body.verdict)
    return {"ok": True, "outcome": outcome, "verdict": body.verdict}


@router.post("/dropoff_rescuer/items/{item_id}/approve")
def approve(item_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Approve one rescue: a Follow-up the Planner's thread sends with all its checks, or a call task."""
    from src.services import dropoff_rescuer
    _need_act(request, user)
    item = _find(db, "dropoff_rescuer", item_id)
    if (agent_desk.outcomes(db, [item["run_id"]]).get(item["run_id"]) or {}).get("outcome") != "pending":
        raise HTTPException(status_code=409, detail="Already decided")
    if item["phone"] not in _visible(db, request, {item["phone"]}):
        raise HTTPException(status_code=404, detail="This item is no longer on the list")
    try:
        f = dropoff_rescuer.approve(db, item, user.email)
    except dropoff_rescuer.Refused as e:
        raise HTTPException(status_code=409, detail=str(e))
    agent_desk.settle(db, item["run_id"], "accepted", "approved", user.email)
    audit.note(request, agent="dropoff_rescuer", action=item["action"], followup=f.followup_id)
    return {"ok": True, "followup_id": f.followup_id, "due_at": agent_desk.aware(f.due_at).isoformat(),
            "action": item["action"]}


@router.post("/dropoff_rescuer/items/{item_id}/reject")
def reject(item_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _need_act(request, user)
    item = _find(db, "dropoff_rescuer", item_id)
    if not agent_desk.settle(db, item["run_id"], "rejected", "rejected", user.email):
        raise HTTPException(status_code=409, detail="Already decided")
    audit.note(request, agent="dropoff_rescuer", action="rejected")
    return {"ok": True}
