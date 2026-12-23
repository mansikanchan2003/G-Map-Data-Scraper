"""
The desk DISHA's four daily agents share (24 Dec 2026).

Lead Priority, Drop-off Rescuer, Campaign Planner and Daily Brief each run
once a morning (after RUN_AFTER_HOUR IST, from the follow-ups thread) or when
a person presses "Run now". Each run:

- is refused while the agent's admin switch (agent_controls) is off;
- goes through its own typed worker contract (template_workers), so the
  result is validated before anything is kept;
- records one agent_runs row per item it shows or proposes, so a person's
  verdict on that item (called / not useful, approve / reject, useful...) is
  the item's outcome on the Agent Quality page;
- keeps its latest result in app_settings under "agent_desk:<agent>", so the
  page reads a snapshot and never waits on the work.

They are fixed rules, no AI model: the WhatsApp bot's Claude budget is not touched.
"""
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Optional

from sqlalchemy.orm import Session

from src.models.agent_runs import AgentRun
from src.models.app_setting import AppSetting
from src.services import agent_controls, agent_telemetry, template_workers

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
KEY_PREFIX = "agent_desk:"
RUN_AFTER_HOUR = 7          # IST: the morning's runs happen once the day has begun
AGENTS = ("daily_brief", "lead_priority", "dropoff_rescuer", "campaign_planner")
LIMITS = {"lead_priority": 20, "dropoff_rescuer": 25, "campaign_planner": 3, "daily_brief": 1}

# Roles that act on an item (approve, feedback, run now). Members and the demo
# account look only; the API gate refuses their writes as well.
ACTING_ROLES = ("admin", "manager", "operator")
REUSE_DAYS = 7


def now() -> datetime:
    return datetime.now(timezone.utc)


def ist_day(at: datetime) -> date:
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return at.astimezone(IST).date()


def ist_day_bounds(day: date):
    """[start, end) of an IST day, in UTC."""
    start = datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def aware(at: Optional[datetime]) -> Optional[datetime]:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


# --- Snapshots ---------------------------------------------------------------------------------

def _key(agent: str) -> str:
    return KEY_PREFIX + agent


def load(db: Session, agent: str) -> Optional[dict]:
    row = db.query(AppSetting).filter(AppSetting.key == _key(agent)).first()
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def save(db: Session, agent: str, snapshot: dict) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == _key(agent)).first()
    if row is None:
        row = AppSetting(key=_key(agent))
        db.add(row)
    row.value = json.dumps(snapshot, default=str)
    db.commit()


def outcomes(db: Session, run_ids) -> Dict[str, dict]:
    """Each run's outcome and who settled it, for marking items already decided."""
    ids = [r for r in run_ids if r]
    if not ids:
        return {}
    rows = (db.query(AgentRun.run_id, AgentRun.outcome, AgentRun.finalized_by, AgentRun.final_output)
            .filter(AgentRun.run_id.in_(ids)).all())
    return {r.run_id: {"outcome": r.outcome, "by": r.finalized_by, "verdict": r.final_output} for r in rows}


def settle(db: Session, run_id: str, outcome: str, verdict: str, by: str) -> bool:
    """A person's verdict on one item: accepted or rejected. False when there is no such pending run."""
    run = db.query(AgentRun).filter(AgentRun.run_id == run_id).first()
    if run is None or run.outcome != "pending":
        return False
    run.outcome = outcome
    run.final_output = verdict
    run.finalized_by = by
    run.finalized_at = now()
    db.commit()
    return True


# --- Running -----------------------------------------------------------------------------------

# Each agent's build(db, as_of, limit), registered by its own module when it is imported
# (src.main and src.background import all four), so this platform desk imports no business module.
_BUILDERS: Dict[str, Callable] = {}


def register(agent: str, build: Callable) -> None:
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent}")
    _BUILDERS[agent] = build


def _builders() -> Dict[str, Callable]:
    missing = [a for a in AGENTS if a not in _BUILDERS]
    if missing:
        raise RuntimeError(f"daily agents not registered: {', '.join(missing)}")
    return _BUILDERS


def _items_of(agent: str, result: dict) -> list:
    return result.get("items") if agent == "lead_priority" else \
        result.get("proposals") if agent in ("dropoff_rescuer", "campaign_planner") else []


def run(db: Session, agent: str, trigger: str = "schedule", by: str = "system",
        at: Optional[datetime] = None) -> Optional[dict]:
    """
    One run of an agent: None while its switch is off. The items are
    recorded in agent_runs, one each, and the snapshot replaces the last one.
    Items still pending from an earlier run stay pending: the person may yet decide them.
    """
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent}")
    if not agent_controls.is_on(db, agent):
        return None
    at = at or now()
    started = now()
    task = template_workers.WorkerTask(
        parent_id=f"{agent}-{ist_day(at).isoformat()}",
        parent_agent=agent,
        worker_type=template_workers.DAILY_AGENT_WORKERS[agent],
        input={"as_of": at, "trigger": trigger, "limit": LIMITS[agent]},
    )
    build = _builders()[agent]
    try:
        result = template_workers.execute(task, lambda data: build(db, data.as_of, data.limit)).output.model_dump()
    except Exception as exc:
        db.rollback()
        logger.exception(f"agent_desk event=RUN_FAILED agent={agent}")
        agent_telemetry.log(db, agent, "day", ist_day(at).isoformat(), "", outcome="failed",
                            error=str(exc)[:500], model="rules")
        db.commit()
        raise
    latency = int((now() - started).total_seconds() * 1000)
    subject = {"lead_priority": "lead", "dropoff_rescuer": "lead", "campaign_planner": "place"}.get(agent, "day")

    if agent == "daily_brief":
        run_id = agent_telemetry.log(db, agent, "day", result["day"], json.dumps(result["cards"], default=str)[:4000],
                                     context=[agent_telemetry.chunk("trigger", f"{trigger} by {by}")], model="rules",
                                     latency_ms=latency,
                                     evaluation={"cards": len(result["cards"]), "today": len(result["today"])})
        result["run_id"] = run_id
    else:
        # An item still waiting for a person's verdict keeps its run: one lead, one open question.
        open_runs = {r.subject_id: r.run_id for r in db.query(AgentRun.subject_id, AgentRun.run_id).filter(
            AgentRun.agent == agent, AgentRun.outcome == "pending",
            AgentRun.created_at >= at - timedelta(days=REUSE_DAYS))}
        for item in _items_of(agent, result):
            subject_id = str(item.get("phone") or item.get("id"))[:64]
            if subject_id in open_runs:
                item["run_id"] = open_runs[subject_id]
                continue
            item["run_id"] = agent_telemetry.log(
                db, agent, subject, subject_id,
                item.get("summary") or item.get("reason") or "",
                context=[agent_telemetry.chunk("evidence", "; ".join(item.get("evidence") or [item.get("reason") or ""]))],
                model="rules", latency_ms=latency,
                evaluation={"score": item.get("score"), "kind": item.get("action") or item.get("kind"),
                            "factors": item.get("factors"), "trigger": trigger, "by": by})
    snapshot = {"agent": agent, "day": ist_day(at).isoformat(), "generated_at": at.isoformat(),
                "trigger": trigger, "by": by, "latency_ms": latency, "task_id": task.task_id, "result": result}
    save(db, agent, snapshot)
    logger.info(f"agent_desk event=RAN agent={agent} trigger={trigger} items={len(_items_of(agent, result) or [])}")
    return snapshot


def due(db: Session, agent: str, at: Optional[datetime] = None) -> bool:
    at = at or now()
    if at.astimezone(IST).hour < RUN_AFTER_HOUR or not agent_controls.is_on(db, agent):
        return False
    snap = load(db, agent)
    return not snap or snap.get("day") != ist_day(at).isoformat()


def run_due(db: Session, at: Optional[datetime] = None) -> int:
    """Each agent that has not run today (IST) and is on, once. Called by the follow-ups thread."""
    ran = 0
    # The brief last: its "today" part reads what the others found this morning.
    for agent in ("lead_priority", "dropoff_rescuer", "campaign_planner", "daily_brief"):
        try:
            if due(db, agent, at):
                run(db, agent, "schedule", "system", at)
                ran += 1
        except Exception:
            db.rollback()
            logger.exception(f"agent_desk event=DUE_RUN_FAILED agent={agent}")
    return ran


def new_id() -> str:
    return uuid.uuid4().hex[:16]
