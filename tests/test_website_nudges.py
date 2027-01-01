"""
Kiosk-website lead nudges: which step, when, how often, and when never.

The form is stood in for by plain lead dicts (the leads API's own shape); Meta by a stub.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base
from src.models import (  # noqa: F401  (registers the tables on Base)
    OptOut, WebsiteNudge, WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppConversation,
    WhatsAppMessage, WhatsAppTemplate,
)
from src.services import inbox, opt_out, website_nudge_catalog as catalog, website_nudges as wn

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

# 11:00 IST on a weekday: outside quiet hours.
NOON = datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
PHONE = "+919812300001"


class StubMeta:
    sent = []

    def send_template_message(self, to, name, language="en_US", components=None):
        StubMeta.sent.append({"to": to, "name": name, "language": language, "components": components})
        return True, f"wamid.{uuid.uuid4().hex}", "200", None, None

    def send_text_message(self, to, body):
        StubMeta.sent.append({"to": to, "text": body})
        return True, f"wamid.{uuid.uuid4().hex}", "200", None, None

    def send_button_message(self, to, body, buttons):
        return self.send_text_message(to, body)


@pytest.fixture
def db(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    StubMeta.sent = []
    monkeypatch.setattr(inbox, "MetaWhatsAppService", StubMeta)
    monkeypatch.setenv("WEBSITE_NUDGES_ENABLED", "1")
    monkeypatch.setenv("WEBSITE_NUDGES_CONSENT_FIELD", "whatsapp_consent")
    s = Session()
    yield s
    s.close()


def lead(**kw):
    base = {"id": "lead-1", "first_name": "ravi", "mobile": "9812300001", "whatsapp": "9812300001",
            "mobile_verified": True, "stage": "Qualifying", "partner_bank": "sbi", "utm_source": "googleads",
            "document_count": 0, "visit_count": 1, "submitted_at": None,
            "created_at": (NOON - timedelta(hours=3)).isoformat(),
            "changed_at": (NOON - timedelta(hours=2)).isoformat(), "whatsapp_consent": True}
    base.update(kw)
    return base


def approve(db, source="googleads", bank="sbi", step="incomplete", language="hinglish", *, by_name=True):
    e = catalog.entry(source, bank, step, language)
    t = WhatsAppTemplate(template_id=uuid.uuid4().hex, name=e["meta_name"], status="APPROVED",
                         meta_template_name=e["meta_name"] if by_name else "auto_abc123",
                         language_code="en", category="UTILITY", header_type="NONE",
                         body=e["body"] if by_name else catalog.typed_body(e["body"]),
                         origin="website_nudge" if by_name else "sheet")
    db.add(t)
    db.commit()
    return t


def run(db, leads, at=NOON):
    return wn.tick(db, now=at, leads=leads)


def decision(db, one, at=NOON):
    out = wn.plan(db, [one], at)
    db.rollback()
    return out[0]


# --- Step, bank, source, language ------------------------------------------------------

def test_the_step_follows_the_forms_stage():
    assert wn.step_of(lead(stage="Qualifying")) == ("incomplete", None)
    assert wn.step_of(lead(stage="Ready to submit")) == ("pending_step", "submit")
    assert wn.step_of(lead(stage="Needs documents")) == ("pending_step", "documents")
    assert wn.step_of(lead(stage="Submitted", document_count=2)) == ("received", None)
    assert wn.step_of(lead(stage="Submitted", document_count=0)) == ("pending_step", "documents")
    assert wn.step_of(lead(stage="Not pursuing")) == (None, None)


def test_bank_source_and_number_are_read_from_the_lead():
    assert wn.bank_of(lead(partner_bank="HDFC")) == "hdfc"
    assert wn.bank_of(lead(partner_bank=None)) == "sbi"
    assert wn.bank_of(lead(partner_bank="axis")) is None
    assert wn.source_of(lead(utm_source="instagram"))[1] == "instagram"
    assert wn.source_of(lead(utm_source="google"))[1] == "direct"
    assert wn.source_of(lead(utm_source=None, fbclid="x"))[1] == "facebook"
    assert wn.source_of(lead(utm_source="DISHA"))[1] is None
    assert wn.phone_of(lead(whatsapp="+91 98123 00009")) == "+919812300009"
    assert wn.phone_of(lead(whatsapp="", mobile="12345")) == ""


def test_hinglish_unless_they_chatted_in_english(db):
    assert wn.language_of(None) == "hinglish"
    assert wn.language_of(WhatsAppConversation(phone=PHONE, bot_data={"lang": "en"})) == "en"
    assert wn.language_of(WhatsAppConversation(phone=PHONE, bot_data={"lang": "gu"})) == "hinglish"


def test_an_unknown_bank_or_source_is_held_and_disha_leads_are_left_to_disha(db):
    assert decision(db, lead(partner_bank="axis"))["reason"] == "no_bank"
    assert decision(db, lead(utm_source="newsletter"))["reason"] == "no_source"
    assert decision(db, lead(utm_source="DISHA"))["reason"] == "disha_lead"
    assert decision(db, lead(stage="Not pursuing"))["reason"] == "not_pursuing"
    assert decision(db, lead(mobile_verified=False))["reason"] == "not_verified"


# --- Sending -------------------------------------------------------------------------

def test_a_quiet_lead_gets_its_approved_template_with_name_and_link(db):
    approve(db)
    assert run(db, [lead()]) == 1
    sent = StubMeta.sent[-1]
    assert sent["name"] == "kiosk_googleads_sbi_incomplete_hinglish" and sent["to"] == PHONE
    params = [p["text"] for p in sent["components"][0]["parameters"]]
    assert params == ["Ravi", "https://kiosk.eko.in/apply?bank=sbi"]
    row = db.get(WebsiteNudge, "lead-1")
    assert row.sent_count == 1 and row.status == "active"
    msg = db.query(WhatsAppMessage).filter_by(phone=PHONE, direction="OUT").one()
    assert msg.sent_by == "website_nudge" and "Ravi" in msg.body and "{{" not in msg.body


def test_the_pending_step_carries_the_pending_item_in_metas_order(db):
    approve(db, step="pending_step", language="hinglish")
    run(db, [lead(stage="Needs documents")])
    params = [p["text"] for p in StubMeta.sent[-1]["components"][0]["parameters"]]
    assert params == ["Ravi", "documents upload", "https://kiosk.eko.in/apply?bank=sbi"]


def test_a_template_uploaded_by_sheet_is_found_by_its_wording(db):
    approve(db, source="instagram", bank="hdfc", step="incomplete", language="hinglish", by_name=False)
    run(db, [lead(utm_source="instagram", partner_bank="hdfc")])
    assert StubMeta.sent[-1]["name"] == "auto_abc123"


def test_an_unapproved_template_is_held_and_nothing_is_sent(db):
    d = decision(db, lead())
    assert d["outcome"] == "held" and d["reason"] == "not_approved"
    assert d["template"] == "kiosk_googleads_sbi_incomplete_hinglish"
    assert run(db, [lead()]) == 0 and StubMeta.sent == []


def test_consent_is_checked_only_when_a_field_is_named(db, monkeypatch):
    # The owner's decision (30 Dec 2026): no consent field by default, so nobody is held for it.
    approve(db)
    monkeypatch.setenv("WEBSITE_NUDGES_CONSENT_FIELD", "")
    assert decision(db, lead(whatsapp_consent=False))["outcome"] == "send"
    monkeypatch.setenv("WEBSITE_NUDGES_CONSENT_FIELD", "whatsapp_consent")
    assert decision(db, lead(whatsapp_consent=False))["reason"] == "no_consent"
    assert run(db, [lead(whatsapp_consent=False)]) == 0 and StubMeta.sent == []


def test_with_the_kill_switch_off_nothing_is_sent_but_the_preview_shows_it(db, monkeypatch):
    approve(db)
    monkeypatch.delenv("WEBSITE_NUDGES_ENABLED", raising=False)
    assert run(db, [lead()]) == 0
    assert StubMeta.sent == [] and db.query(WebsiteNudge).count() == 0
    items = wn.preview(db, leads=[lead()], now=NOON)
    assert items[0]["outcome"] == "send" and items[0]["phone"] == "•••• 0001"


# --- Schedule ------------------------------------------------------------------------

def test_day_0_waits_an_hour_after_the_last_change(db):
    approve(db)
    fresh = lead(changed_at=(NOON - timedelta(minutes=20)).isoformat())
    assert decision(db, fresh)["outcome"] == "deferred"
    assert run(db, [fresh]) == 0


def test_nothing_goes_in_quiet_hours_it_waits_for_9_am_ist(db):
    approve(db)
    night = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc)      # 22:30 IST
    d = decision(db, lead(changed_at=(night - timedelta(hours=3)).isoformat()), at=night)
    assert d["outcome"] == "deferred" and d["reason"] == "quiet_hours"
    assert d["due_at"] == datetime(2026, 12, 31, 3, 30, tzinfo=timezone.utc).isoformat()   # 09:00 IST
    early = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)       # 07:30 IST
    assert wn.quiet(early) and wn.next_morning(early) == datetime(2026, 12, 30, 3, 30, tzinfo=timezone.utc)


def test_day_2_and_day_5_then_no_more_than_three(db):
    approve(db)
    one = lead()
    assert run(db, [one]) == 1
    assert run(db, [one], NOON + timedelta(days=1)) == 0
    assert run(db, [one], NOON + timedelta(days=2)) == 1
    assert run(db, [one], NOON + timedelta(days=4)) == 0
    assert run(db, [one], NOON + timedelta(days=5)) == 1
    for day in (7, 9, 12):
        assert run(db, [one], NOON + timedelta(days=day)) == 0
    row = db.get(WebsiteNudge, "lead-1")
    assert row.sent_count == 3 and row.status == "exhausted"
    assert len([s for s in StubMeta.sent if "name" in s]) == 3
    listed = wn.summary(db, leads=[one], now=NOON + timedelta(days=12))["no_movement"]
    assert [x["lead_id"] for x in listed] == ["lead-1"]


def test_an_old_application_does_not_start_a_series(db):
    approve(db)
    old = lead(changed_at=(NOON - timedelta(days=30)).isoformat(), created_at=(NOON - timedelta(days=31)).isoformat())
    assert decision(db, old)["reason"] == "old"


def test_received_goes_once_soon_after_submitting(db):
    approve(db, step="received")
    sub = lead(stage="Submitted", document_count=3, submitted_at=(NOON - timedelta(hours=2)).isoformat(),
               changed_at=(NOON - timedelta(hours=2)).isoformat())
    assert run(db, [sub]) == 1
    assert run(db, [sub], NOON + timedelta(days=2)) == 0
    assert db.get(WebsiteNudge, "lead-1").status == "done"
    late = lead(id="lead-2", stage="Submitted", document_count=3,
                submitted_at=(NOON - timedelta(days=4)).isoformat(), changed_at=(NOON - timedelta(days=4)).isoformat())
    assert decision(db, late)["reason"] == "too_late"


def test_the_daily_cap_holds_the_rest_for_tomorrow(db, monkeypatch):
    approve(db)
    monkeypatch.setenv("WEBSITE_NUDGES_DAILY_CAP", "1")
    two = [lead(), lead(id="lead-2", mobile="9812300002", whatsapp="9812300002")]
    assert run(db, two) == 1
    assert wn.plan(db, [two[1]], NOON)[0]["reason"] == "daily_cap"


# --- Movement and stopping -----------------------------------------------------------

def test_movement_on_the_form_ends_the_series_and_counts_as_moved(db):
    approve(db)
    run(db, [lead()])
    visited = lead(visit_count=2, changed_at=(NOON + timedelta(hours=5)).isoformat())
    assert run(db, [visited], NOON + timedelta(days=2)) == 0
    row = db.get(WebsiteNudge, "lead-1")
    assert row.status == "moved" and row.moved_after_nudge
    assert wn.summary(db, leads=[visited], now=NOON + timedelta(days=2))["totals"]["moved"] == 1


def test_a_new_step_starts_a_new_series_within_the_three(db):
    approve(db)
    approve(db, step="pending_step")
    run(db, [lead()])
    ready = lead(stage="Ready to submit", changed_at=(NOON + timedelta(hours=3)).isoformat())
    # Not twice in a day to one number, even for a new step.
    assert run(db, [ready], NOON + timedelta(hours=5)) == 0
    assert db.get(WebsiteNudge, "lead-1").status == "active" and db.get(WebsiteNudge, "lead-1").step == "pending_step"
    # A visit before the new series' first nudge does not end it.
    ready = lead(stage="Ready to submit", visit_count=4, changed_at=(NOON + timedelta(hours=6)).isoformat())
    assert run(db, [ready], NOON + timedelta(hours=7)) == 0
    assert run(db, [ready], NOON + timedelta(hours=25)) == 1
    assert StubMeta.sent[-1]["name"] == "kiosk_googleads_sbi_pending_step_hinglish"
    params = [p["text"] for p in StubMeta.sent[-1]["components"][0]["parameters"]]
    assert params[1] == "final submit"
    assert db.get(WebsiteNudge, "lead-1").sent_count == 2


def test_an_opted_out_number_gets_nothing(db):
    approve(db)
    opt_out.record(db, PHONE, opt_out.SAID_STOP, "test")
    db.commit()
    assert decision(db, lead())["reason"] == "opted_out"
    assert run(db, [lead()]) == 0


def _reply(db, body, kind="text"):
    from src.services import onboarding_bot
    conv = inbox.conversation(db, PHONE)
    conv.last_inbound_at = inbox.now()
    msg = WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="IN", kind=kind, body=body,
                          created_at=inbox.now())
    db.add(msg)
    db.flush()
    onboarding_bot.handle(db, conv, msg)
    db.commit()
    return conv


def test_the_stop_button_opts_out_from_every_disha_campaign_and_confirms(db):
    approve(db)
    run(db, [lead()])
    _reply(db, "Messages band karein", kind="button")
    assert opt_out.is_out(db, PHONE)
    assert db.get(WebsiteNudge, "lead-1").status == "stopped"
    assert "STOP" not in StubMeta.sent[-1]["text"] and "START" in StubMeta.sent[-1]["text"]
    assert run(db, [lead(visit_count=9)], NOON + timedelta(days=2)) == 0


def test_typed_stop_also_stops(db):
    approve(db)
    run(db, [lead()])
    _reply(db, "STOP")
    assert opt_out.is_out(db, PHONE) and db.get(WebsiteNudge, "lead-1").status == "stopped"


def test_need_help_is_answered_with_their_next_step_not_a_ticket(db):
    approve(db)
    run(db, [lead()])
    conv = _reply(db, "Help chahiye", kind="button")
    assert not conv.needs_attention and _open_ticket(db) is None
    said = StubMeta.sent[-1]["text"]
    assert "https://kiosk.eko.in/apply?bank=sbi" in said and "SBI Kiosk Operator" in said and "Call me" in said
    assert db.get(WebsiteNudge, "lead-1").status == "active"
    assert not opt_out.is_out(db, PHONE)


def test_a_number_that_heard_from_us_in_the_last_day_is_put_off(db):
    approve(db)
    inbox.conversation(db, PHONE)
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="OUT", kind="text",
                           body="reminder", sent_by="bot", created_at=NOON - timedelta(hours=3)))
    db.commit()
    assert decision(db, lead())["reason"] == "other_message"
    assert run(db, [lead()]) == 0


def test_a_number_mid_way_in_disha_s_own_flow_is_left_to_it(db, monkeypatch):
    from src.services.onboarding_bot import NUDGE_STEPS
    approve(db)
    monkeypatch.setattr(inbox, "campaign_phones", lambda _db, phones=None: {PHONE})
    conv = inbox.conversation(db, PHONE)
    conv.bot_step = sorted(NUDGE_STEPS)[0]
    conv.last_message_at = NOON - timedelta(days=1)
    db.commit()
    assert decision(db, lead())["reason"] == "in_disha_flow"
    conv.last_message_at = NOON - timedelta(days=4)
    db.commit()
    assert decision(db, lead())["outcome"] == "send"


def test_the_same_application_or_number_is_never_sent_twice_in_one_pass(db):
    approve(db)
    approve(db, bank="hdfc")
    hdfc = lead(id="lead-9", partner_bank="hdfc")   # the same person's second application
    assert run(db, [lead(), lead(), hdfc]) == 1
    assert wn.plan(db, [hdfc], NOON)[0]["reason"] == "nudged_recently"
    db.rollback()
    # A second pass at once sends nothing more.
    assert run(db, [lead()]) == 0
    assert db.get(WebsiteNudge, "lead-1").sent_count == 1


def test_the_summary_counts_by_source_and_bank(db, monkeypatch):
    approve(db)
    s = wn.summary(db, leads=[lead(), lead(id="l2", partner_bank="esaf", utm_source="instagram", mobile="9812300002",
                                           whatsapp="9812300002", whatsapp_consent=False)], now=NOON)
    assert s["grid"]["googleads"]["sbi"]["held_no_consent"] == 0
    assert s["grid"]["instagram"]["esaf"]["held_no_consent"] == 1
    assert s["enabled"] is True and s["templates"]["total"] == 90 and s["templates"]["approved"] == 1


def test_submitting_creates_rows_with_quick_replies_and_declared_variables(db, monkeypatch):
    calls = []

    class StubService:
        def __init__(self, _db):
            pass

        def submit(self, row, category):
            from src.services.whatsapp_service import template_placeholders
            calls.append((row.meta_template_name, template_placeholders(row), row.buttons, category))
            row.status = "PENDING"
            return {"status": "success"}

    monkeypatch.setattr("src.services.whatsapp_service.WhatsAppTemplateSubmissionService", StubService)
    out = wn.submit(db, "ops@test", source="chatgpt")
    assert len(out) == 18 and all(o["status"] == "PENDING" for o in out)
    pending = [c for c in calls if c[0] == "kiosk_chatgpt_hdfc_pending_step"][0]
    assert pending[1] == ["{{name}}", "{{pending_item}}", "{{link}}"]
    assert [b["text"] for b in pending[2]] == ["Need help", "Stop messages"] and pending[3] == "UTILITY"
    # Pressed again, nothing already submitted goes twice.
    calls.clear()
    wn.submit(db, "ops@test", source="chatgpt")
    assert calls == []


def test_the_dashboard_routes_answer_and_mask_nothing_for_the_admin(db, monkeypatch):
    from fastapi.testclient import TestClient
    from src.database import get_db
    from src.main import app
    from src.models.user import User
    from src.routers.auth import current_user
    from src.services import kiosk_form_api

    approve(db)
    monkeypatch.setattr(kiosk_form_api, "leads", lambda force=False: {"configured": True, "leads": [lead()],
                                                                      "error": None, "read_at": None})
    admin = User(user_id="u1", email="a@eko.co.in", full_name="A", password_hash="!", role="admin", status="APPROVED")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: admin
    try:
        client = TestClient(app)
        s = client.get("/api/v1/website-nudges/summary")
        assert s.status_code == 200 and s.json()["templates"]["total"] == 90
        p = client.get("/api/v1/website-nudges/preview")
        assert p.status_code == 200
        t = client.get("/api/v1/website-nudges/templates")
        assert t.status_code == 200 and len(t.json()) == 90
        member = User(user_id="u2", email="m@eko.co.in", full_name="M", password_hash="!", role="member", status="APPROVED")
        app.dependency_overrides[current_user] = lambda: member
        assert client.post("/api/v1/website-nudges/templates/submit").status_code == 403
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(current_user, None)
    assert StubMeta.sent == []


def test_templates_already_on_meta_are_adopted_once_with_their_review_state(db):
    from src.models.whatsapp import WhatsAppTemplate
    listing = [{"name": "kiosk_googleads_sbi_incomplete_hinglish", "language": "en", "status": "APPROVED"},
               {"name": "kiosk_instagram_esaf_received", "language": "en", "status": "PENDING"},
               {"name": "kiosk_googleads_sbi_incomplete_hinglish", "language": "hi", "status": "APPROVED"},
               {"name": "someone_elses_template", "language": "en", "status": "APPROVED"}]
    assert wn.adopt(db, listing) == 2
    assert wn.adopt(db, listing) == 0                      # never twice
    rows = {t.name: t for t in db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == wn.ORIGIN)}
    assert set(rows) == {"kiosk_googleads_sbi_incomplete_hinglish", "kiosk_instagram_esaf_received"}
    assert rows["kiosk_googleads_sbi_incomplete_hinglish"].status.upper() == "APPROVED"
    assert rows["kiosk_instagram_esaf_received"].status.upper() != "APPROVED"
    assert decision(db, lead())["outcome"] == "send"       # the adopted, approved one is sent


def test_a_template_meta_moved_to_marketing_is_still_sent(db):
    # The owner's decision (30 Dec 2026): Marketing-filed catalog templates send too.
    from src.models.whatsapp import WhatsAppTemplate
    listing = [{"name": "kiosk_googleads_sbi_incomplete_hinglish", "language": "en", "status": "APPROVED",
                "category": "MARKETING"}]
    wn.adopt(db, listing)
    row = db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == wn.ORIGIN).one()
    assert row.category == "MARKETING"
    assert decision(db, lead())["outcome"] == "send"
    listing[0]["status"] = "PENDING"                       # but never before Meta approves it
    row.status = "PENDING"; db.commit()
    assert decision(db, lead())["reason"] == "not_approved"


# --- Replies are answered our way (31 Dec 2026) ----------------------------------------

def _open_ticket(db):
    from src.services import tickets
    return tickets.open_ticket(db, PHONE)


def _nudged(db, bank="sbi", language="hinglish"):
    # The first nudge goes in Hinglish (no chat yet); the row then holds the language they read.
    approve(db, bank=bank, language="hinglish")
    if language != "hinglish":
        approve(db, bank=bank, language=language)
    run(db, [lead(partner_bank=bank)])
    row = db.get(WebsiteNudge, "lead-1")
    if row.language != language:
        row.language = language
        db.commit()
    return row


def _not_in_disha_s_journey(db, conv):
    from src.models import FollowUp
    assert conv.bot_step is None and conv.disposition is None
    assert "campaign" not in (conv.bot_data or {}) and "partner" not in (conv.bot_data or {})
    assert db.query(FollowUp).filter(FollowUp.phone == PHONE).count() == 0


def test_an_english_question_is_answered_from_the_faq_and_no_ticket_is_left_open(db):
    from src.models import AttentionTicket
    _nudged(db, language="en")
    conv = _reply(db, "How much investment is needed?")
    said = StubMeta.sent[-1]["text"]
    assert "₹3–5 lakh" in said
    assert not conv.needs_attention and _open_ticket(db) is None
    # Counted as a ticket the bot solved itself, as for our own leads.
    solved = db.query(AttentionTicket).filter(AttentionTicket.phone == PHONE).one()
    assert solved.resolved_by == "bot" and solved.bot_answer == said
    assert db.get(WebsiteNudge, "lead-1").status == "active"
    _not_in_disha_s_journey(db, conv)


def test_a_hindi_question_is_answered_in_hindi(db):
    _nudged(db)
    conv = _reply(db, "इसमें कितना निवेश लगेगा?")
    said = StubMeta.sent[-1]["text"]
    assert "₹3–5" in said and "लाख" in said
    assert not conv.needs_attention and _open_ticket(db) is None


def test_a_hinglish_question_gets_hinglish(db):
    _nudged(db, language="en")
    conv = _reply(db, "apply karne ki fees kitni hai?")
    said = StubMeta.sent[-1]["text"]
    assert "Apply karne ki koi fee nahi" in said and "free" not in said.lower()
    assert not conv.needs_attention


def test_an_esaf_lead_gets_esaf_s_figures_and_never_sbi_s(db):
    _nudged(db, bank="esaf")
    conv = _reply(db, "registration fee kitni hai?")
    said = StubMeta.sent[-1]["text"]
    assert "₹2,100" in said and "₹1,300 + GST" in said and "10th" in said
    assert "3–5 lakh" not in said and "zero" not in said.lower() and "free" not in said.lower()
    assert not conv.needs_attention
    # Earnings: never a commission figure for ESAF.
    _reply(db, "kitni kamaai hogi?")
    said = StubMeta.sent[-1]["text"]
    assert "commission" in said.lower() and "₹" not in said


def test_an_hdfc_lead_gets_hdfc_s_set_up_and_a_call_for_the_rest(db):
    """31 Dec 2026: HDFC's ₹1–3 lakh set-up and 12th pass; earnings only on a call."""
    _nudged(db, bank="hdfc", language="en")
    conv = _reply(db, "How much investment is needed?")
    said = StubMeta.sent[-1]["text"]
    assert "HDFC Bank Kiosk Operator" in said and "₹1–3 lakh" in said and "Call me" in said
    assert "3–5" not in said and "Touch" not in said and not conv.needs_attention
    _reply(db, "kitni kamaai hogi?")
    said = StubMeta.sent[-1]["text"]
    assert "HDFC Bank Kiosk Operator" in said and "₹" not in said and "Call me" in said


def test_asking_for_a_person_still_raises_a_ticket(db):
    _nudged(db, language="en")
    conv = _reply(db, "I want to talk to a person")
    assert conv.needs_attention and _open_ticket(db) is not None
    assert "team" in StubMeta.sent[-1]["text"]
    assert db.get(WebsiteNudge, "lead-1").status == "replied"
    _not_in_disha_s_journey(db, conv)


def test_call_me_in_hindi_raises_a_ticket_and_says_we_will_call(db):
    _nudged(db)
    conv = _reply(db, "mujhe call karo")
    assert conv.needs_attention and _open_ticket(db) is not None
    assert "call" in StubMeta.sent[-1]["text"].lower()
    _not_in_disha_s_journey(db, conv)


def test_an_upset_reply_goes_to_the_team(db):
    _nudged(db)
    conv = _reply(db, "link nahi khul raha, bahut problem ho rahi hai")
    assert conv.needs_attention and _open_ticket(db) is not None


def test_a_question_nothing_can_answer_goes_to_the_team_and_to_claude_for_a_draft(db):
    _nudged(db, bank="esaf", language="en")
    conv = _reply(db, "Can my brother in Dubai run the counter for me while I travel?")
    assert conv.needs_attention and _open_ticket(db) is not None
    ask = conv.bot_data["claude_ask"]
    assert ask["state"] == "waiting" and ask["programme"] == "esaf"
    assert "Our team will answer" in StubMeta.sent[-1]["text"]
    assert db.get(WebsiteNudge, "lead-1").status == "replied"
    _not_in_disha_s_journey(db, conv)


def test_an_sbi_only_answer_is_never_sent_to_an_hdfc_lead(db):
    _nudged(db, bank="hdfc", language="en")
    conv = _reply(db, "What is the CIBIL score needed?")
    assert "700" not in StubMeta.sent[-1].get("text", "")


def test_ok_and_thanks_get_a_warm_line_once_and_never_a_ticket(db):
    _nudged(db, language="en")
    before = len(StubMeta.sent)
    conv = _reply(db, "ok thanks")
    assert len(StubMeta.sent) == before + 1 and "kiosk.eko.in/apply" in StubMeta.sent[-1]["text"]
    _reply(db, "ok")
    assert len(StubMeta.sent) == before + 1
    assert not conv.needs_attention and _open_ticket(db) is None
    assert db.get(WebsiteNudge, "lead-1").status == "active"


def test_not_interested_is_closed_politely_and_the_series_ends(db):
    _nudged(db, language="en")
    conv = _reply(db, "not interested")
    assert "not message you about this application again" in StubMeta.sent[-1]["text"]
    assert not conv.needs_attention and _open_ticket(db) is None
    assert db.get(WebsiteNudge, "lead-1").status == "replied"
    assert not opt_out.is_out(db, PHONE)


def test_after_an_answer_only_their_own_nudges_go_on_by_their_own_rules(db):
    from src.services import followups, nudges
    _nudged(db, language="en")
    conv = _reply(db, "How much investment is needed?")
    # Pin the reply and our answer to known times.
    conv.last_inbound_at = NOON + timedelta(hours=1)
    for m in db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == PHONE,
                                              WhatsAppMessage.sent_by == "website_reply").all():
        m.created_at = NOON + timedelta(hours=1)
    db.commit()
    # Nothing of DISHA's own is due or sent to them.
    sent = len(StubMeta.sent)
    nudges.tick(db, now=NOON + timedelta(days=2, hours=2))
    followups.tick(db, now=NOON + timedelta(days=2, hours=2))
    assert len(StubMeta.sent) == sent
    _not_in_disha_s_journey(db, conv)
    # Their own series: waits a day after their message, then Day 2 goes as planned.
    assert decision(db, lead(), NOON + timedelta(hours=3))["reason"] in ("replied_recently", "waiting")
    assert run(db, [lead()], NOON + timedelta(days=2, hours=2)) == 1
    assert StubMeta.sent[-1]["name"] == catalog.meta_name("googleads", "sbi", "incomplete", "en")
    assert db.get(WebsiteNudge, "lead-1").sent_count == 2


def test_a_disha_campaign_lead_is_left_to_disha_s_bot(db, monkeypatch):
    _nudged(db, language="en")
    monkeypatch.setattr(inbox, "campaign_phones", lambda _db, phones=None: {PHONE})
    conv = inbox.conversation(db, PHONE)
    msg = WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="IN", kind="text",
                          body="How much investment is needed?", created_at=inbox.now())
    db.add(msg)
    db.flush()
    assert wn.handle_reply(db, conv, msg, msg.body) is False


# --- Claude drafts for website leads left with the team (1 Jan 2027) -----------------------

def test_a_bare_call_me_or_an_upset_reply_gets_no_claude_draft(db):
    _nudged(db, language="en")
    conv = _reply(db, "I want to talk to a person")
    assert conv.needs_attention and "claude_ask" not in (conv.bot_data or {})
    conv = _reply(db, "link nahi khul raha, bahut problem ho rahi hai")
    assert conv.needs_attention and "claude_ask" not in (conv.bot_data or {})


def test_asking_for_the_team_with_a_real_question_also_gets_a_claude_draft(db):
    from src.services import claude_answers
    _nudged(db, bank="esaf", language="en")
    conv = _reply(db, "Please call me, what documents are needed for the bank agent?")
    assert conv.needs_attention and _open_ticket(db) is not None
    ask = conv.bot_data["claude_ask"]
    assert ask["state"] == "waiting" and ask["source"] == "website_team" and ask["programme"] == "esaf"
    assert "team" in StubMeta.sent[-1]["text"].lower() or "call" in StubMeta.sent[-1]["text"].lower()
    assert [w["id"] for w in claude_answers.pending(db)] == [ask["id"]]
    _not_in_disha_s_journey(db, conv)


def test_an_upset_reply_with_a_question_gets_a_claude_draft(db):
    _nudged(db)
    conv = _reply(db, "link nahi khul raha, problem ho rahi hai, kya karna hoga?")
    assert conv.needs_attention and _open_ticket(db) is not None
    assert conv.bot_data["claude_ask"]["source"] == "website_upset"


def test_a_website_lead_in_a_paused_chat_gets_a_ticket_and_a_claude_draft(db):
    from src.services import claude_answers
    _nudged(db, language="en")
    conv = inbox.conversation(db, PHONE)
    conv.bot_paused = True
    db.commit()
    sent = len(StubMeta.sent)
    conv = _reply(db, "Can my brother in Dubai run the counter for me while I travel?")
    assert len(StubMeta.sent) == sent                     # nobody automatic answers
    assert conv.needs_attention and _open_ticket(db) is not None
    ask = conv.bot_data["claude_ask"]
    assert ask["source"] == "website_paused" and ask["programme"] == "sbi"
    assert [w["id"] for w in claude_answers.pending(db)] == [ask["id"]]
    assert db.get(WebsiteNudge, "lead-1").status == "replied"


def test_a_website_question_is_labelled_with_its_source(db):
    _nudged(db, bank="esaf", language="en")
    conv = _reply(db, "Can my brother in Dubai run the counter for me while I travel?")
    assert conv.bot_data["claude_ask"]["source"] == "website"
