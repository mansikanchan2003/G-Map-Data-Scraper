"""
Scheduled jobs on System health (services/scheduled_jobs): a job that stops
running shows as late and the admin is emailed once, not every ten minutes.
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.models.app_setting import AppSetting
from src.services import scheduled_jobs


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduled_jobs, "CONTEXT_FILE", str(tmp_path / "business_context.json"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _job(db, name):
    return next(j for j in scheduled_jobs.report(db) if j["name"] == name)


def _ran_ago(db, name, ago):
    at = (datetime.now(timezone.utc) - ago).isoformat()
    db.merge(AppSetting(key=scheduled_jobs.KEY + name, value=json.dumps({"at": at, "note": ""})))
    db.commit()


def test_a_job_never_seen_says_so(db):
    assert _job(db, "claude_answers")["status"] == "never"


def test_a_job_that_just_ran_is_on_time(db):
    scheduled_jobs.ran(db, "claude_answers")
    assert _job(db, "claude_answers")["status"] == "ok"


def test_claude_answers_is_late_after_twenty_minutes(db):
    _ran_ago(db, "claude_answers", timedelta(minutes=25))
    job = _job(db, "claude_answers")
    assert job["status"] == "late" and "25 minutes ago" in job["why"]


def test_the_bot_coach_may_wait_a_day(db):
    _ran_ago(db, "bot_coach", timedelta(hours=20))
    assert _job(db, "bot_coach")["status"] == "ok"
    _ran_ago(db, "bot_coach", timedelta(hours=30))
    assert _job(db, "bot_coach")["status"] == "late"


def test_the_tara_export_is_read_from_its_own_file(db):
    with open(scheduled_jobs.CONTEXT_FILE, "w", encoding="utf-8") as f:
        json.dump({"exported_at": (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()}, f)
    job = _job(db, "tara_export")
    assert job["status"] == "late" and "72 hours" in job["why"]


def test_the_autopilot_switched_off_is_not_late(db):
    _ran_ago(db, "autopilot", timedelta(days=5))
    assert _job(db, "autopilot")["status"] == "off"
    db.add(AppSetting(key="discovery_autopilot", value=json.dumps({"enabled": True})))
    db.commit()
    assert _job(db, "autopilot")["status"] == "late"


def test_the_admin_is_emailed_once_per_stoppage(db):
    _ran_ago(db, "claude_answers", timedelta(hours=2))
    with patch("src.services.notifier.notify_team", return_value=True) as send:
        assert scheduled_jobs.alert(db) == ["claude_answers"]
        assert scheduled_jobs.alert(db) == []
        assert send.call_count == 1
        assert "Claude answers" in send.call_args.args[1]
        # It runs again, then stops again: a new email.
        scheduled_jobs.ran(db, "claude_answers")
        _ran_ago(db, "claude_answers", timedelta(hours=1))
        assert scheduled_jobs.alert(db) == ["claude_answers"]
        assert send.call_count == 2


def test_without_mail_it_tries_again_later(db):
    _ran_ago(db, "claude_answers", timedelta(hours=2))
    with patch("src.services.notifier.notify_team", return_value=False):
        assert scheduled_jobs.alert(db) == []
    with patch("src.services.notifier.notify_team", return_value=True):
        assert scheduled_jobs.alert(db) == ["claude_answers"]


def test_the_claude_answers_cron_notes_its_run(db, monkeypatch):
    from src.services import claude_answers
    monkeypatch.setattr("src.database.SessionLocal", lambda: db)
    monkeypatch.setattr(claude_answers, "pending", lambda _db: [])
    monkeypatch.setattr(db, "close", lambda: None)
    assert claude_answers.main(["pending"]) == 0
    assert _job(db, "claude_answers")["status"] == "ok"


def test_a_late_job_makes_system_health_say_needs_a_look(db):
    from src.services import system_health
    _ran_ago(db, "claude_answers", timedelta(hours=3))
    out = system_health.report(db)
    assert any(j["name"] == "claude_answers" and j["status"] == "late" for j in out["jobs"])
    assert out["overall"] in ("warning", "stopped")


def test_system_health_says_when_documents_are_not_encrypted(db, monkeypatch):
    from src.services import system_health
    monkeypatch.delenv("DOCUMENTS_ENCRYPTION_KEY", raising=False)
    out = system_health.documents_check(db)
    assert out["status"] == "warning" and not out["key_set"]
    assert "not set" in out["why"]


def test_system_health_counts_unmasked_and_unsealed_documents(db, monkeypatch):
    import base64, os as _os
    from src.services import document_store, system_health
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", base64.b64encode(_os.urandom(32)).decode())
    document_store.save(db, "+919800000001", "aadhaar_front", b"img", "a.png", "image/png")
    db.commit()
    out = system_health.documents_check(db)
    assert out == {**out, "status": "ok", "unsealed": 0, "aadhaar_unmasked": 1, "aadhaar_auto_unchecked": 0}
    monkeypatch.delenv("DOCUMENTS_ENCRYPTION_KEY")
    document_store.save(db, "+919800000002", "pan", b"plain", "p.png", "image/png")
    db.commit()
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", base64.b64encode(_os.urandom(32)).decode())
    out = system_health.documents_check(db)
    assert out["status"] == "warning" and out["unsealed"] == 1
