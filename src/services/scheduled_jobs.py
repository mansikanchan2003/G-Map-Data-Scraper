"""
Scheduled jobs: did each one run when it should have (12 Dec 2026)?

System health (services/system_health) shows whether the website, the worker
and the scraper are alive. The jobs that run on a timetable were not watched:
two of them run from mansi's crontab on the server (Claude answers every
minute, the bot coach at 05:00), the Tara export runs from root's crontab at
04:30, and the scraping autopilot runs batches through the day. When one
stopped, nobody found out (the Tara export failed silently for 12 days from
17 Oct 2026).

Each job notes when it ran in app_settings (ran()); the Tara export is read
from its own file's exported_at. report() says per job: on time, late, never
seen, or switched off. alert() emails the admin once when a job turns late,
and again only after it has run and then turned late again.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from src.models.app_setting import AppSetting

logger = logging.getLogger("gmap_scraper.scheduled_jobs")

KEY = "job_run:"
ALERTED = "job_alerted:"

# name: label, what it does, when it should run, and how long without a run is late.
JOBS: Dict[str, dict] = {
    "claude_answers": {
        "label": "Claude answers",
        "what": "Claude CLI answers the questions the bot could not (mansi's crontab, every minute).",
        "when": "Every minute", "late_after": timedelta(minutes=20),
    },
    "bot_coach": {
        "label": "Bot coach",
        "what": "Claude proposes better nudges and answers for the admin to accept (mansi's crontab).",
        "when": "Daily, 05:00 IST", "late_after": timedelta(hours=26),
    },
    "tara_export": {
        "label": "Tara business data",
        "what": "Tara's figures the growth agent's goal is set from (root's crontab).",
        "when": "Daily, 04:30 IST", "late_after": timedelta(hours=26),
    },
    "autopilot": {
        "label": "Scraping autopilot",
        "what": "Google Maps batches through the day, while the autopilot is on.",
        "when": "Batches every 15 minutes, up to the day's count", "late_after": timedelta(hours=26),
    },
}

CONTEXT_FILE = os.environ.get("BUSINESS_CONTEXT_FILE", os.path.join("data", "business_context.json"))
AUTOPILOT_SETTINGS = "discovery_autopilot"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    if d is not None and d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _get(db: Session, key: str) -> Optional[dict]:
    row = db.get(AppSetting, key)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _put(db: Session, key: str, value: Optional[dict]) -> None:
    row = db.get(AppSetting, key)
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(AppSetting(key=key, value=json.dumps(value)))
    else:
        row.value = json.dumps(value)
    db.commit()


def ran(db: Session, job: str, note: str = "") -> None:
    """Note that a job ran now. Never lets a failure to note it break the job itself."""
    try:
        _put(db, KEY + job, {"at": _now().isoformat(), "note": (note or "")[:200]})
        if _get(db, ALERTED + job):
            _put(db, ALERTED + job, None)
    except Exception:
        logger.warning(f"scheduled_jobs event=NOT_NOTED job={job}", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass


def _last(db: Session, job: str) -> Optional[dict]:
    if job == "tara_export":
        try:
            with open(CONTEXT_FILE, encoding="utf-8") as f:
                at = json.load(f).get("exported_at")
        except (OSError, ValueError, AttributeError):
            at = None
        return {"at": at, "note": ""} if at else None
    return _get(db, KEY + job)


def _switched_off(db: Session, job: str) -> bool:
    if job == "autopilot":
        settings = _get(db, AUTOPILOT_SETTINGS) or {}
        return not settings.get("enabled", False)
    return False


def report(db: Session) -> List[dict]:
    now = _now()
    out = []
    for name, spec in JOBS.items():
        last = _last(db, name)
        at = _parse((last or {}).get("at"))
        row = {"name": name, "label": spec["label"], "what": spec["what"], "when": spec["when"],
               "last_at": at.isoformat() if at else None, "note": (last or {}).get("note") or ""}
        if _switched_off(db, name):
            row.update(status="off", why="Switched off.")
        elif at is None:
            row.update(status="never", why="No run recorded yet. It may not be set up on the server.")
        elif now - at > spec["late_after"]:
            hours = (now - at).total_seconds() / 3600
            ago = f"{round(hours)} hours" if hours >= 2 else f"{round(hours * 60)} minutes"
            row.update(status="late", why=f"Last ran {ago} ago; it should run {spec['when'].lower()}.")
        else:
            row.update(status="ok", why="On time.")
        out.append(row)
    return out


def alert(db: Session) -> List[str]:
    """Email the admin about each job that has just turned late (once per stoppage). Returns the jobs emailed."""
    late = [j for j in report(db) if j["status"] == "late"]
    fresh = [j for j in late if not _get(db, ALERTED + j["name"])]
    if not fresh:
        return []
    from src.services import auth_service, notifier
    lines = [f"- {j['label']}: {j['why']}\n  {j['what']}" for j in fresh]
    body = ("These scheduled jobs in DISHA have not run on time:\n\n" + "\n".join(lines) +
            "\n\nSystem health on the Dashboard shows them. On the server, the job's log in the "
            "crontab owner's home folder says why (for example ~/autogmap_claude_answers.log).")
    try:
        sent = notifier.notify_team(auth_service.BOOTSTRAP_ADMIN,
                                    f"DISHA: {', '.join(j['label'] for j in fresh)} stopped running", body)
    except Exception:
        logger.warning("scheduled_jobs event=ALERT_NOT_SENT", exc_info=True)
        return []
    if not sent:
        # No mail set up: the Dashboard still shows it; try again next time.
        return []
    for j in fresh:
        _put(db, ALERTED + j["name"], {"at": _now().isoformat()})
    logger.warning(f"scheduled_jobs event=LATE jobs={','.join(j['name'] for j in fresh)}")
    return [j["name"] for j in fresh]
