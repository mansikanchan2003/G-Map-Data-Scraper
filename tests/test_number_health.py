"""
The number guard (services/number_health): campaigns pause before they can
hurt the shared WhatsApp number, and slow down while Meta rates it Medium.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401  (every table, for create_all)
from src.database import Base
from src.models.whatsapp import NumberActivity, WhatsAppCampaign, WhatsAppCampaignRecipient
from src.services import number_health


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


class FakeMeta:
    def __init__(self, quality="GREEN", tier="TIER_1K", status="CONNECTED", ok=True):
        self.answer = ({"status": "success", "quality_rating": quality, "messaging_limit_tier": tier,
                        "number_status": status, "name_status": "APPROVED"}
                       if ok else {"status": "failed", "error": "HTTP 500"})
        self.calls = 0

    def number_status(self):
        self.calls += 1
        return self.answer


def _sent(db, n, *, ago=timedelta(hours=1), code=None):
    db.add(WhatsAppCampaign(campaign_id="c1", name="Punjab", data_source_type="upload", template_id="t1"))
    at = datetime.now(timezone.utc) - ago
    for i in range(n):
        db.add(WhatsAppCampaignRecipient(
            recipient_id=uuid.uuid4().hex, campaign_id="c1", phone=f"+9198{i:08d}",
            status="FAILED" if code else "SENT",
            sent_at=None if code else at, failed_at=at if code else None, failure_code=code))
    db.commit()


def test_a_green_number_sends_as_before(db):
    out = number_health.check(db, meta=FakeMeta())
    assert out["go"] and out["level"] == "ok"
    assert out["quality_label"] == "High" and out["daily_limit"] == 1000 and out["stop_at"] == 900
    assert out["delay"] == number_health.NORMAL_DELAY


def test_a_red_number_pauses_campaigns(db):
    out = number_health.check(db, meta=FakeMeta(quality="RED"))
    assert not out["go"] and out["level"] == "stop"
    assert "Low (red)" in out["reason"]


def test_a_flagged_number_pauses_campaigns(db):
    out = number_health.check(db, meta=FakeMeta(status="FLAGGED"))
    assert not out["go"] and "flagged" in out["reason"]


def test_a_yellow_number_sends_slowly(db):
    out = number_health.check(db, meta=FakeMeta(quality="YELLOW"))
    assert out["go"] and out["level"] == "slow"
    assert out["delay"] == number_health.SLOW_DELAY


def test_near_the_daily_limit_campaigns_wait(db):
    _sent(db, 225)
    out = number_health.check(db, meta=FakeMeta(tier="TIER_250"))
    assert out["used_24h"]["ours"] == 225
    assert not out["go"] and "daily limit of 250" in out["reason"]


def test_under_the_limit_they_go_on(db):
    _sent(db, 100)
    out = number_health.check(db, meta=FakeMeta(tier="TIER_250"))
    assert out["go"] and out["stop_at"] == 225 and out["used_24h"]["total"] == 100


def test_sends_older_than_a_day_no_longer_count(db):
    _sent(db, 240, ago=timedelta(hours=25))
    out = number_health.check(db, meta=FakeMeta(tier="TIER_250"))
    assert out["go"] and out["used_24h"]["total"] == 0


def test_other_apps_business_messages_count_towards_the_limit(db):
    now = datetime.now(timezone.utc)
    for i in range(5):
        db.add(NumberActivity(message_id=f"o{i}", first_seen_at=now, origin="business_initiated"))
    db.add(NumberActivity(message_id="u1", first_seen_at=now, origin="user_initiated"))
    db.commit()
    out = number_health.check(db, meta=FakeMeta())
    assert out["used_24h"] == {"ours": 0, "others": 5, "total": 5}


def test_a_spam_block_in_the_last_hour_pauses_campaigns(db):
    _sent(db, 1, ago=timedelta(minutes=10), code="131048")
    out = number_health.check(db, meta=FakeMeta())
    assert not out["go"] and "131048" in out["reason"]


def test_an_old_spam_block_is_forgotten(db):
    _sent(db, 1, ago=timedelta(hours=2), code="131048")
    assert number_health.check(db, meta=FakeMeta())["go"]


def test_when_meta_cannot_be_read_campaigns_go_on(db):
    out = number_health.check(db, meta=FakeMeta(ok=False))
    assert out["go"] and out["level"] == "unknown" and not out["read_ok"]


def test_a_failed_read_keeps_the_last_red_rating(db):
    number_health.check(db, meta=FakeMeta(quality="RED"))
    out = number_health.check(db, refresh=True, meta=FakeMeta(ok=False))
    assert not out["go"] and out["quality"] == "RED"


def test_meta_is_read_once_per_quarter_hour(db):
    meta = FakeMeta()
    number_health.check(db, meta=meta)
    number_health.check(db, meta=meta)
    assert meta.calls == 1
    number_health.check(db, refresh=True, meta=meta)
    assert meta.calls == 2


def test_metas_quality_update_makes_the_next_check_read_again(db):
    meta = FakeMeta()
    number_health.check(db, meta=meta)
    number_health.on_webhook(db, {"event": "DOWNGRADE", "current_limit": "TIER_250"})
    out = number_health.check(db, meta=FakeMeta(quality="YELLOW", tier="TIER_250"))
    assert out["level"] == "slow" and out["tier"] == "TIER_250"
    assert out["last_event"]["event"] == "DOWNGRADE"


def test_the_guard_can_be_turned_off(db, monkeypatch):
    monkeypatch.setenv("NUMBER_GUARD", "off")
    out = number_health.check(db, meta=FakeMeta(quality="RED"))
    assert out["go"] and out["level"] == "off"


# --- The campaign sender asks the guard before each batch ------------------------------------

def _campaign_db(recipients):
    from src.models.whatsapp import WhatsAppTemplate
    mock_db = MagicMock()
    camp = MagicMock(campaign_id="camp1", status="PENDING", template_id="temp1", locked_to_phone=None)
    template = MagicMock(template_id="temp1", meta_template_name=None, language_code="en_US",
                         body="hello {{name}}", header_type=None, buttons=None)
    template.name = "hello_world"
    q_rec = MagicMock()
    q_rec.filter.return_value.with_for_update.return_value.limit.return_value.all.side_effect = [recipients, []]
    q_rec.filter.return_value.all.return_value = recipients

    def query(model):
        q = MagicMock()
        if model == WhatsAppCampaign:
            q.filter.return_value.first.return_value = camp
            return q
        if model == WhatsAppTemplate:
            q.filter.return_value.first.return_value = template
            return q
        if model == WhatsAppCampaignRecipient:
            return q_rec
        return q

    mock_db.query.side_effect = query
    return mock_db, camp, q_rec


def _recipient(i):
    r = MagicMock(recipient_id=f"rec{i}", campaign_id="camp1", status="PENDING", phone=f"+91999999999{i}")
    r.name = "Test"
    return r


@pytest.fixture
def approved():
    with patch("src.services.meta_whatsapp_service.MetaWhatsAppService.find_approved_template",
               return_value={"ok": True, "error": None, "available": []}):
        yield


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
@patch("src.database.SessionLocal")
def test_a_red_number_pauses_the_campaign_before_it_sends(session_local, _sleep, approved):
    from src.services.whatsapp_service import WhatsAppCampaignService
    mock_db, camp, _ = _campaign_db([_recipient(1)])
    session_local.return_value = mock_db
    service = WhatsAppCampaignService(mock_db)
    stop = {"go": False, "level": "stop", "reason": "Meta rates the number's quality Low (red).", "delay": 0.05}
    with patch("src.services.number_health.check", return_value=stop), \
            patch.object(service.meta_service, "send_template_message") as send:
        service.execute_campaign("camp1")
    assert send.call_count == 0
    assert camp.status == "CANCELLED"
    logged = [c.args[0] for c in mock_db.add.call_args_list if getattr(c.args[0], "error_reason", None)]
    assert any("Paused to protect the WhatsApp number" in l.error_reason for l in logged)


def _sqlite_provider(**send):
    from unittest.mock import Mock
    from src.services.meta_whatsapp_service import MetaWhatsAppService
    provider = Mock(spec=MetaWhatsAppService)
    provider.find_approved_template.return_value = {"ok": True, "error": None, "available": []}
    for key, value in send.items():
        setattr(provider.send_template_message, key, value)
    return provider


# On a real (SQLite) database since the dispatch reservation (22 Dec 2026): the guard
# runs before each batch, the reservation before each send, and both must hold.
@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_a_spam_block_stops_the_rest_of_the_batch(sleep, whatsapp_campaign_db):
    from src.models.whatsapp import WhatsAppDispatchAttempt
    from src.services.whatsapp_service import WhatsAppCampaignService
    _, sessions = whatsapp_campaign_db
    seed = sessions()
    for i in (2, 3):
        seed.add(WhatsAppCampaignRecipient(recipient_id=f"rec-{i}", campaign_id="camp-test",
                                           phone=f"+91988888888{i}", name="Synthetic", status="PENDING"))
    camp = seed.get(WhatsAppCampaign, "camp-test")
    camp.total_contacts = camp.pending_count = 3
    seed.commit(); seed.close()
    provider = _sqlite_provider(return_value=(False, None, "400", "Spam rate limit hit", 131048))
    go = {"go": True, "level": "slow", "delay": 2.0, "stop_at": None}
    # The guard then sees Meta's block (as number_health.check does from the logs).
    stop = {"go": False, "level": "stop", "reason": "Meta blocked a send for spam.", "delay": 0}
    with patch("src.database.SessionLocal", side_effect=sessions), \
            patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider), \
            patch("src.services.number_health.check", side_effect=[go, stop, stop]):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    # The first refusal ends the batch: the other two are never sent...
    assert provider.send_template_message.call_count == 1
    check = sessions()
    try:
        statuses = sorted(r.status for r in check.query(WhatsAppCampaignRecipient).all())
        # ...and go back in the queue.
        assert statuses == ["FAILED", "PENDING", "PENDING"]
        attempts = check.query(WhatsAppDispatchAttempt).all()
        assert len(attempts) == 1 and attempts[0].state == "FAILED"
        assert check.get(WhatsAppCampaign, "camp-test").status == "CANCELLED"
    finally:
        check.close()


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_a_yellow_number_waits_between_messages(sleep, whatsapp_campaign_db):
    from src.services.whatsapp_service import WhatsAppCampaignService
    _, sessions = whatsapp_campaign_db
    provider = _sqlite_provider(return_value=(True, "m1", "200", None, None))
    slow = {"go": True, "level": "slow", "delay": 2.0, "stop_at": None}
    with patch("src.database.SessionLocal", side_effect=sessions), \
            patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider), \
            patch("src.services.number_health.check", return_value=slow):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()
    sleep.assert_any_call(2.0)
