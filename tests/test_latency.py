"""
The latency review (24 Dec 2026): pages read many leads at once instead of one at a time,
and each batched read gives exactly what the one-at-a-time read gave.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base
from src.models import (  # noqa: F401  (registers the tables on Base)
    Business, WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate,
)
from src.models.app_setting import AppSetting
from src.models.inbox import (AttentionTicket, ChatActivity, FollowUp, OnboardingDocument, WhatsAppConversation,
                              WhatsAppMessage)
from src.models.opt_out import OptOut
from src.services import call_plan, onboarding_bot as bot

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 4, 10, 0, tzinfo=IST)
UTC = timezone.utc


@pytest.fixture
def db():
    session = Session()
    try:
        yield session
    finally:
        session.rollback()
        for model in (OnboardingDocument, ChatActivity, FollowUp, AttentionTicket, OptOut, WhatsAppMessage,
                      WhatsAppConversation, WhatsAppCampaignRecipient, WhatsAppCampaign, WhatsAppTemplate,
                      AppSetting):
            session.query(model).delete()
        session.commit()
        session.close()


def _msg(db, phone, direction, at, status=None, body="ok"):
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=phone, direction=direction, kind="text", body=body,
                           status=status, sent_by="bot" if direction == "OUT" else None,
                           created_at=at.astimezone(UTC)))


def _leads(db):
    """Five leads, each with a different mix of what the call plan reads."""
    steps = [bot.AWAIT_EDUCATION, bot.AWAIT_DOCS, bot.AWAIT_UPLOAD, bot.AWAIT_INVEST, bot.AWAIT_FRANCHISE]
    convs = []
    for i, step in enumerate(steps):
        phone = f"+91980000010{i}"
        c = WhatsAppConversation(phone=phone, profile_name=f"Lead {i}", bot_step=step, bot_data={"lang": "hi"},
                                 last_inbound_at=NOW - timedelta(days=1))
        db.add(c)
        convs.append(c)
    db.flush()
    for i, c in enumerate(convs):
        _msg(db, c.phone, "IN", NOW - timedelta(days=1, hours=i), body="Interested, kitna paisa lagega?")
        _msg(db, c.phone, "OUT", NOW - timedelta(minutes=30 + i), status=("READ", "DELIVERED", "FAILED")[i % 3])
    # A callback they asked for (two: the first due is the one), a document, an open ticket, an opt-out.
    for due in (NOW + timedelta(hours=5), NOW + timedelta(hours=2)):
        db.add(FollowUp(followup_id=uuid.uuid4().hex, phone=convs[1].phone, disposition="Call Back",
                        purpose="callback_due", owner="human", wants="call", due_at=due.astimezone(UTC),
                        status="scheduled", created_by="team"))
    db.add(OnboardingDocument(document_id=uuid.uuid4().hex, phone=convs[2].phone, doc_type="aadhaar",
                              stored_path="x", content_type="image/jpeg", size_bytes=1))
    for q, at in (("old", NOW - timedelta(days=3)), ("Kya ye safe hai?", NOW - timedelta(hours=3))):
        db.add(AttentionTicket(phone=convs[3].phone, question=q, latest_question=q, raised_at=at.astimezone(UTC)))
    db.add(OptOut(phone=convs[4].phone, source="said_stop", created_by="bot"))
    db.commit()
    return convs


def test_the_call_plan_read_for_everyone_at_once_is_the_same_as_one_by_one(db):
    convs = _leads(db)
    pre = call_plan._prefetch(db, [c.phone for c in convs])
    for c in convs:
        assert call_plan.for_lead(db, c, NOW, 11, pre) == call_plan.for_lead(db, c, NOW, 11)


def test_the_call_plan_prefetch_takes_the_first_due_callback_and_the_latest_open_ticket(db):
    convs = _leads(db)
    pre = call_plan._prefetch(db, [c.phone for c in convs])
    assert pre["timed"][convs[1].phone].due_at.replace(tzinfo=UTC) == (NOW + timedelta(hours=2)).astimezone(UTC)
    assert pre["ticket"][convs[3].phone].question == "Kya ye safe hai?"
    assert pre["doc_types"] == {convs[2].phone: ["aadhaar"]}
    assert set(pre["opt_out"]) == {convs[4].phone}
    assert call_plan._prefetch(db, [])["messages"] == {}


def test_a_journey_with_everyones_reach_read_at_once_is_the_same(db):
    from src.services import handover, lead_journey
    convs = _leads(db)
    reach = handover.reach_keys(db, [c.phone for c in convs])
    for c in convs:
        assert lead_journey.build(db, c, reach=reach) == lead_journey.build(db, c)


def test_interest_with_the_message_count_given_is_the_same_as_counted_here(db):
    from src.services import interest_rules
    convs = _leads(db)
    for c in convs:
        said = db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == c.phone,
                                                WhatsAppMessage.direction == "IN").count()
        assert interest_rules.of(db, c, said) == interest_rules.of(db, c)


def test_the_applications_list_rates_interest_as_each_lead_alone_would(db, monkeypatch):
    from src.services import applications, interest_rules
    monkeypatch.setattr(applications, "_fill_geography", lambda *a, **k: None)
    monkeypatch.setattr(applications.inbox, "campaign_phones", lambda db, phones: set(phones))
    convs = {c.phone: c for c in _leads(db)}
    for c in convs.values():
        c.bot_data = {"lang": "hi", "education": "12th"}
    db.commit()
    items = applications.list_applications(db, with_kiosk=False)["items"]
    assert items
    for item in items:
        assert item["interest"] == interest_rules.of(db, convs[item["phone"]])


def test_a_pin_that_could_not_be_placed_is_not_looked_up_again_for_a_while(db, monkeypatch):
    from src.services import applications
    calls = []
    monkeypatch.setattr(applications.pincode_coverage, "geography", lambda db, pin: calls.append(pin) or None)
    monkeypatch.setattr(applications, "_pin_coords", lambda db, pin: None)
    applications._geo_misses.clear()
    c = WhatsAppConversation(phone="+919800000200", bot_step=bot.AWAIT_DOCS, bot_data={})
    db.add(c)
    db.commit()
    applications._fill_geography(db, [c], {c.phone: "999999"})
    applications._fill_geography(db, [c], {c.phone: "999999"})
    assert calls == ["999999"]                       # the second load skips it

    # After GEO_RETRY_SECONDS it is tried again, and once placed it is forgotten as a miss.
    applications._geo_misses["999999"] -= applications.GEO_RETRY_SECONDS + 1
    monkeypatch.setattr(applications.pincode_coverage, "geography",
                        lambda db, pin: calls.append(pin) or {"state": "Gujarat"})
    monkeypatch.setattr(applications, "_pin_coords", lambda db, pin: [23.0, 72.5])
    applications._fill_geography(db, [c], {c.phone: "999999"})
    assert calls == ["999999", "999999"]
    assert "999999" not in applications._geo_misses
    assert c.bot_data["typed_pin"]["geo"] == {"state": "Gujarat"}


def test_postgres_sessions_run_without_jit():
    from src import database
    assert database.POSTGRES_CONNECT_ARGS == {"options": "-c jit=off"}


def test_hashed_assets_are_kept_by_browsers_and_other_files_are_not(tmp_path):
    from src.main import _HashedAssets
    (tmp_path / "index-abc123.js").write_text("console.log(1)")
    app = FastAPI()
    app.mount("/assets", _HashedAssets(directory=str(tmp_path)), name="assets")
    client = TestClient(app)
    r = client.get("/assets/index-abc123.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    again = client.get("/assets/index-abc123.js", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and "immutable" in again.headers["cache-control"]
    missing = client.get("/assets/nope.js")
    assert missing.status_code == 404 and "cache-control" not in missing.headers


def test_the_kiosk_form_leads_are_read_ahead_only_when_the_form_is_set_up(monkeypatch):
    from src.services import kiosk_form_api
    started = []

    class FakeThread:
        def __init__(self, target, name, daemon):
            started.append(name)

        def start(self):
            pass

    monkeypatch.setattr(kiosk_form_api.threading, "Thread", FakeThread)
    monkeypatch.setattr(kiosk_form_api, "configured", lambda: False)
    kiosk_form_api.warm_in_background()
    assert started == []
    monkeypatch.setattr(kiosk_form_api, "configured", lambda: True)
    kiosk_form_api.warm_in_background()
    assert started == ["kiosk-form-leads-warm"]


def test_the_stats_counts_in_one_pass_are_the_separate_counts(db):
    from src.database import get_db
    from src.main import app
    from src.models import Job
    statuses = ["PENDING", "RUNNING", "RUNNING", "COMPLETED", "PARTIAL", "FAILED", "BLOCKED", "COMPLETED", "QUEUED"]
    for i, s in enumerate(statuses):
        db.add(Job(job_id=f"j{i}", location_id="l1", category_id="c1", status=s, search_query="q"))
    for i, (phone, email, valid) in enumerate([("+911", None, True), ("", "a@b.in", False), (None, None, True),
                                               ("+912", None, None), ("+913", None, False)]):
        db.add(Business(business_id=f"b{i}", job_id="j0", name="n", phone=phone, email=email, is_valid=valid,
                        category="Kirana", source_query="q", dedup_key=f"d{i}"))
    db.commit()
    from src.models.business import CONTACTABLE, NOT_PARTNER
    reachable = db.query(Business).filter(CONTACTABLE, NOT_PARTNER)
    before = {"total": reachable.count(), "valid": reachable.filter(Business.is_valid == True).count(),  # noqa: E712
              "invalid": reachable.filter(Business.is_valid == False).count()}  # noqa: E712
    app.dependency_overrides[get_db] = lambda: db
    try:
        got = TestClient(app).get("/api/v1/stats").json()
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.query(Business).delete()
        db.query(Job).delete()
        db.commit()
    assert got["jobs"] == {"total": 9, "pending": 1, "running": 2, "completed": 2, "partial": 1, "failed": 1,
                           "blocked": 1}
    # The separate counts as they were made before; reachable (phone or email) only: b0, b1, b3, b4.
    assert got["businesses"] == before and before["total"] == 4 and before["invalid"] == 2


def test_number_usage_still_tells_our_messages_from_the_other_apps(db):
    from src.models.whatsapp import NumberActivity
    from src.services import inbox, number_usage
    at = inbox.now() - timedelta(hours=2)
    db.add(WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="upload"))
    db.add(WhatsAppCampaignRecipient(recipient_id="r0", campaign_id="c1", phone="+919800000300", status="SENT",
                                     provider_message_id="wamid.ours", sent_at=at))
    db.add(WhatsAppMessage(message_id="m1", phone="+919800000301", direction="OUT", kind="text", body="hi",
                           provider_message_id="wamid.bot", created_at=at))
    for mid in ("wamid.ours", "wamid.bot", "wamid.other1", "wamid.other2"):
        db.add(NumberActivity(message_id=mid, first_seen_at=at, sent_at=at, category="marketing", billable=False))
    db.commit()
    try:
        got = number_usage.report(db, days=7)
    finally:
        db.query(NumberActivity).delete()
        db.commit()
    assert got["others_total"] == 2
    assert sum(d["autogmap"] for d in got["days"]) == 2


def test_the_disposition_mix_with_reach_read_at_once_is_the_same(db, monkeypatch):
    from src.services import handover, lead_journey
    convs = _leads(db)
    db.add(WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="upload", total_contacts=50))
    for c in convs:
        c.disposition = "Interested"
        db.add(WhatsAppCampaignRecipient(recipient_id=f"r{c.phone[-3:]}", campaign_id="c1", phone=c.phone, status="READ",
                                         sent_at=(NOW - timedelta(days=2)).astimezone(UTC)))
    db.commit()
    batched = lead_journey.disposition_mix(db)
    original = handover.current
    monkeypatch.setattr(handover, "current", lambda conv, reach=None: original(conv))
    assert batched == lead_journey.disposition_mix(db)
    assert batched["campaign"]
