"""
The inbox and the onboarding bot.

Inbound messages of every kind are recorded once, however often Meta
redelivers them. The bot walks someone from an "Interested" tap to uploaded
documents, says nothing it was not asked for, and stays quiet when paused.
The upload page accepts only real PDFs and images, and only on a live link.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import (  # noqa: F401  (registers the tables on Base)
    AppSetting, AttentionTicket, ChatActivity, DocumentFile, Location, OnboardingDocument,
    WhatsAppButtonClick, WhatsAppCampaign, WhatsAppInboundEffect, WhatsAppInboundTask,
    WhatsAppInboundTaskReview, WhatsAppOutboundIntent, WhatsAppTemplate,
    WhatsAppCampaignRecipient, WhatsAppConversation, WhatsAppMessage, WhatsAppReply,
)
from src.routers.auth import current_user
from src.routers import onboarding
from src.services import bot_messages, campaign_buttons, document_store, inbox, onboarding_bot, pincode_coverage

engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

PHONE = "+919000000001"
SERVED_PIN = "110001"

PDF = b"%PDF-1.4\n%test\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class StubMeta:
    """Stands in for the Cloud API, and remembers what it was asked to send."""
    sent = []
    ok = True

    def _result(self):
        if StubMeta.ok:
            return True, f"wamid.{uuid.uuid4().hex}", "200", None, None
        return False, None, "400", "Meta API rejection: test", "131047"

    def send_text_message(self, to, body):
        StubMeta.sent.append(("text", to, body, None))
        return self._result()

    def send_button_message(self, to, body, buttons):
        StubMeta.sent.append(("buttons", to, body, buttons))
        return self._result()

    media = {}

    def download_media(self, media_id):
        if media_id in StubMeta.media:
            return StubMeta.media[media_id] + (None,)
        return None, None, "Media not found"

    def upload_media(self, path, kind, timeout=30):
        StubMeta.uploads.append((path, kind))
        return "media123"

    def send_media_message(self, to, kind, media_id, caption=None, filename=None):
        StubMeta.sent.append((kind, to, caption, {"media_id": media_id, "filename": filename}))
        return self._result()

    uploads = []

    def send_link_message(self, to, body, text, url):
        StubMeta.sent.append(("link", to, body, {"text": text, "url": url}))
        return self._result()

    def send_template_message(self, to, name, language="en_US", components=None):
        StubMeta.sent.append(("template", to, name, {"language": language}))
        return self._result()


@pytest.fixture(autouse=True)
def stub_meta(monkeypatch, tmp_path):
    StubMeta.sent = []
    StubMeta.ok = True
    StubMeta.media = {}
    monkeypatch.setattr(inbox, "MetaWhatsAppService", StubMeta)
    monkeypatch.setattr(inbox, "MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setattr(onboarding, "DOCS_DIR", str(tmp_path))
    monkeypatch.setenv("WHATSAPP_BUSINESS_NUMBER", "+91 80000 00000")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://link.example.in")
    # Nothing in these tests may reach a real geocoder.
    monkeypatch.setattr(pincode_coverage, "_locate_or_none", lambda pin: None)
    # Nor send the documents report by email (it opens its own session); tested on its own.
    from src.services import documents_report
    monkeypatch.setattr(documents_report, "send", lambda phone, url, session_factory=None: True)
    # Personal guidance is offered for tomorrow whatever the hour the tests
    # run at; the tests of "today" set the hour themselves.
    monkeypatch.setattr(onboarding_bot, "GUIDANCE_TODAY_UNTIL", 0)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    session.add(Location(location_id=uuid.uuid4().hex[:12], pincode=SERVED_PIN,
                         latitude=28.6328, longitude=77.2197, district="New Delhi", state="Delhi"))
    # The bot answers only people a campaign reached, so the test number
    # was sent one; the test that it ignores others uses another number.
    campaign_id = uuid.uuid4().hex
    session.add(WhatsAppCampaign(campaign_id=campaign_id, name="Delhi CSP", data_source_type="scraped",
                                 status="COMPLETED", total_contacts=50))
    session.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id,
                                          phone=PHONE, status="READ", provider_message_id="wamid.campaign.base"))
    session.commit()
    try:
        yield session
    finally:
        session.rollback()
        from src.models.inbox import FollowUp
        from src.models.agent_runs import AgentRun
        from src.models.opt_out import OptOut
        for model in (OptOut, AgentRun, FollowUp, ChatActivity, AttentionTicket, DocumentFile,
                      OnboardingDocument, WhatsAppInboundEffect, WhatsAppOutboundIntent, WhatsAppInboundTaskReview,
                      WhatsAppInboundTask, WhatsAppMessage, WhatsAppConversation, WhatsAppReply,
                      WhatsAppButtonClick, WhatsAppCampaignRecipient, WhatsAppCampaign,
                      WhatsAppTemplate, Location, AppSetting):
            session.query(model).delete()
        session.commit()
        session.close()


@pytest.fixture
def client(db):
    def override():
        yield db
    class Admin:
        email = "admin@eko.co.in"
        role = "admin"

    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override
    app.dependency_overrides[current_user] = lambda: Admin()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


_seq = iter(range(10**6))


def inbound(db, kind="text", **fields):
    """Deliver one inbound message the way the webhook does, and let the bot answer it."""
    message = {"from": PHONE.lstrip("+"), "id": f"wamid.in{next(_seq)}",
               "timestamp": str(int(inbox.now().timestamp())), "type": kind, **fields}
    msg = inbox.record_inbound(db, message, "Ravi Kumar")
    db.commit()
    if msg is not None:
        conv = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == PHONE).one()
        onboarding_bot.handle(db, conv, msg)
        db.commit()
    return msg


def tap_campaign(db, text="Interested?", lang="en"):
    """Tap a campaign button and, when the bot asks, choose a language."""
    msg = inbound(db, "button", button={"text": text, "payload": text})
    c = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == PHONE).first()
    if lang and c is not None and c.bot_step == onboarding_bot.CHOOSE_LANG:
        tap(db, f"lang:{lang}")
    return msg


def tap(db, button_id):
    return inbound(db, "interactive", interactive={
        "type": "button_reply", "button_reply": {"id": button_id, "title": button_id}})


def qualify(db, education="12"):
    """Answer the education question that follows a served PIN."""
    tap(db, f"edu:{education}")


def say(db, text):
    return inbound(db, "text", text={"body": text})


def conv(db):
    c = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == PHONE).one()
    db.refresh(c)
    return c


# --- Recording -------------------------------------------------------------

def test_every_inbound_kind_is_recorded_once(db):
    message = {"from": "919000000001", "id": "wamid.X", "timestamp": "1760000000",
               "type": "image", "image": {"id": "m1", "caption": "my shop", "mime_type": "image/jpeg"}}
    first = inbox.record_inbound(db, message, "Ravi")
    again = inbox.record_inbound(db, message, "Ravi")
    db.commit()

    assert first is not None and again is None
    assert first.phone == PHONE
    assert first.body == "[Photo] my shop"
    c = conv(db)
    assert c.profile_name == "Ravi"
    assert c.last_inbound_at is not None


def test_status_updates_move_inbox_ticks_forward_only(db):
    inbound(db, "text", text={"body": "hello"})
    sent = inbox.send(db, PHONE, "Hi!", sent_by="me@eko.co.in")
    db.commit()
    pid = sent.provider_message_id

    assert inbox.apply_status(db, {"id": pid, "status": "read"})
    assert inbox.apply_status(db, {"id": pid, "status": "delivered"})
    assert sent.status == "READ"
    assert not inbox.apply_status(db, {"id": "wamid.campaign", "status": "read"})


# --- The bot ---------------------------------------------------------------

def test_full_onboarding_flow(db, client):
    tap_campaign(db)
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_PIN
    assert conv(db).bot_step == onboarding_bot.AWAIT_PIN

    say(db, "my pin is 110 001")
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert (kind, body) == ("buttons", onboarding_bot.ASK_EDUCATION)
    assert [b["id"] for b in buttons] == ["edu:12", "edu:grad", "edu:other"]
    assert [b["title"] for b in buttons] == ["12th/Diploma", "Graduate/Post-Grad", "Other"]

    tap(db, "edu:grad")
    kind, _to, body, buttons = StubMeta.sent[-1]
    # One question covers the investment and the franchise.
    assert (kind, body) == ("buttons", onboarding_bot.ASK_INVEST)
    assert body.startswith("Are you able to invest ₹3–5 lakh (depending on your location) to set up a Franchise Business?")
    assert "A franchise business means" in body
    assert [b["id"] for b in buttons] == ["invest:yes", "invest:no"]
    assert conv(db).bot_data["education"] == "grad"

    tap(db, "invest:yes")
    kind, _to, body, _b = StubMeta.sent[-1]
    assert kind == "buttons" and "Aadhaar Card" in body

    tap(db, "docs:yes")
    kind, _to, body, link = StubMeta.sent[-1]
    assert kind == "link"
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_UPLOAD
    assert link["url"] == f"https://link.example.in/onboard/{c.upload_token}"

    page = client.get(f"/onboard/{c.upload_token}")
    assert page.status_code == 200
    assert "Upload your documents" in page.text and '"state": "open"' in page.text

    # Not everything is in yet.
    files = f"/onboard/{c.upload_token}/files"
    assert client.post(files, data={"doc_type": "pan"}, files={"file": ("pan.pdf", PDF)}).status_code == 200
    assert client.post(f"/onboard/{c.upload_token}/submit").status_code == 400

    for d in onboarding_bot.DOCUMENTS:
        r = client.post(files, data={"doc_type": d["key"]}, files={"file": (f"{d['key']}.png", PNG)})
        assert r.status_code == 200, r.text
    # A re-upload replaces rather than adds.
    assert db.query(OnboardingDocument).count() == len(onboarding_bot.DOCUMENTS)

    assert client.post(f"/onboard/{c.upload_token}/submit").json() == {"status": "submitted"}
    assert StubMeta.sent[-1][2] == onboarding_bot.THANKS
    c = conv(db)
    assert c.bot_step == onboarding_bot.SUBMITTED and c.documents_submitted_at is not None

    # The inbox shows all of it, and the files can be read back.
    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    assert detail["bot_step"] == onboarding_bot.SUBMITTED
    assert len(detail["document_files"]) == len(onboarding_bot.DOCUMENTS)
    doc_id = detail["document_files"][0]["document_id"]
    assert client.get(f"/api/v1/inbox/documents/{doc_id}").content in (PDF, PNG)


def test_a_pin_within_twenty_km_is_served(db, monkeypatch):
    # About 9 km from the served PIN.
    monkeypatch.setattr(pincode_coverage, "_locate_or_none", lambda pin: (28.55, 77.25))
    tap_campaign(db)
    say(db, "110017")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_EDUCATION
    assert conv(db).bot_data["coverage"]["nearest_pincode"] == SERVED_PIN


def test_a_real_pin_further_away_carries_on_to_education(db, monkeypatch):
    # 2026-10-23: no longer the end of the journey; not qualified for SBI branch code instead.
    from src.services import applications
    monkeypatch.setattr(pincode_coverage, "_locate_or_none", lambda pin: (19.07, 72.87))  # Mumbai
    tap_campaign(db)
    say(db, "400001")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_EDUCATION
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_EDUCATION and c.bot_data["coverage"]["served"] is False
    q = applications.qualify(c)
    assert q["verdict"] == "Not qualified for SBI branch code" and q["other_proposal"]


def test_no_pin_three_times_hands_over_to_a_person(db):
    tap_campaign(db)
    say(db, "hello")
    assert StubMeta.sent[-1][2] == onboarding_bot.BAD_PIN
    say(db, "999")
    say(db, "nope")
    assert StubMeta.sent[-1][2] == onboarding_bot.HANDOVER_TEXT
    assert conv(db).bot_step == onboarding_bot.HANDOVER


def test_saying_no_to_investing_ends_politely(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["en"]["esaf_offer"]
    tap(db, "esaf:no")                                # ESAF is declined too
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["en"]["esaf_no"]
    assert conv(db).bot_step == onboarding_bot.ESAF_DECLINED
    say(db, "ok thanks")  # answered politely, once
    assert StubMeta.sent[-1][2] == onboarding_bot.ACKNOWLEDGE
    count = len(StubMeta.sent)
    say(db, "bye")  # not again straight away
    assert len(StubMeta.sent) == count


def test_typed_yes_works_like_the_button(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    say(db, "Haan")
    assert "Aadhaar Card" in StubMeta.sent[-1][2]


def test_another_button_is_acknowledged_without_starting_the_flow(db):
    tap_campaign(db, "Not interested")
    assert [m[2] for m in StubMeta.sent] == [onboarding_bot.ACKNOWLEDGE]
    assert conv(db).bot_step is None


def test_a_pin_sent_out_of_the_blue_is_checked(db):
    say(db, SERVED_PIN)
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_EDUCATION


def test_someone_writing_first_is_greeted_and_can_start(db):
    say(db, "Hi")
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert "Thank you for contacting Eko" in body
    assert [b["id"] for b in buttons] == [onboarding_bot.START_INTERESTED, onboarding_bot.START_WEBINAR]
    say(db, "hello")  # greeted once a day, not on every line
    assert len(StubMeta.sent) == 1
    tap(db, "start:interested")
    tap(db, "lang:en")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_PIN


def test_someone_told_earlier_we_were_not_there_carries_on_when_they_write(db):
    tap_campaign(db)
    c = conv(db)
    c.bot_step, c.bot_data = onboarding_bot.NOT_SERVED, {**(c.bot_data or {}), "coverage": {"pincode": "400001", "served": False}}
    db.commit()
    say(db, "ok")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_EDUCATION
    assert conv(db).bot_step == onboarding_bot.AWAIT_EDUCATION


def test_an_unclear_answer_gets_the_question_again(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    say(db, "hmm maybe")
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body == onboarding_bot.REMIND_INVEST and [b["id"] for b in buttons] == ["invest:yes", "invest:no"]


def test_an_amount_mid_question_is_not_read_as_a_pin(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    say(db, "haan, 500000 hai mere paas")
    assert conv(db).bot_step == onboarding_bot.AWAIT_INVEST


def test_replies_stop_after_a_few_it_did_not_understand(db, monkeypatch):
    # Lines the bot cannot act on are answered a few times, then left be.
    monkeypatch.setattr(onboarding_bot, "FALLBACK_GAP", timedelta(0))
    monkeypatch.setattr(onboarding_bot, "GREETING_GAP", timedelta(0))
    for i in range(6):
        say(db, f"ok ji ({i})")
    assert len(StubMeta.sent) == onboarding_bot.MAX_FALLBACK_STREAK


def test_a_repeating_auto_reply_is_greeted_once(db, monkeypatch):
    # Their bot answering ours must not go on for ever: one greeting, then quiet.
    monkeypatch.setattr(onboarding_bot, "FALLBACK_GAP", timedelta(0))
    monkeypatch.setattr(onboarding_bot, "GREETING_GAP", timedelta(0))
    for i in range(6):
        say(db, f"Thank you for contacting us! ({i})")
    assert len(StubMeta.sent) == 1


def test_a_paused_bot_says_nothing(db):
    tap_campaign(db)
    c = conv(db)
    c.bot_paused = True
    db.commit()
    count = len(StubMeta.sent)
    say(db, SERVED_PIN)
    assert len(StubMeta.sent) == count


def test_a_switched_off_bot_says_nothing(db):
    onboarding_bot.save_settings(db, False, ["Interested"])
    tap_campaign(db)
    assert StubMeta.sent == []


# --- Upload page -----------------------------------------------------------

def _link(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    return conv(db).upload_token


def test_only_real_pdfs_and_images_are_accepted(db, client):
    token = _link(db)
    r = client.post(f"/onboard/{token}/files", data={"doc_type": "pan"},
                    files={"file": ("pan.pdf", b"<html>not a pdf</html>")})
    assert r.status_code == 415
    r = client.post(f"/onboard/{token}/files", data={"doc_type": "passport"},
                    files={"file": ("x.pdf", PDF)})
    assert r.status_code == 400


def test_an_expired_or_unknown_link_is_refused(db, client):
    token = _link(db)
    c = conv(db)
    c.upload_token_expires_at = inbox.now() - timedelta(minutes=1)
    db.commit()
    assert '"state": "invalid"' in client.get(f"/onboard/{token}").text
    assert client.post(f"/onboard/{token}/files", data={"doc_type": "pan"},
                       files={"file": ("pan.pdf", PDF)}).status_code == 404
    assert '"state": "invalid"' in client.get("/onboard/not-a-token").text


# --- Replying from the inbox -----------------------------------------------

def test_reply_inside_the_window_is_sent(db, client):
    say(db, "Is anyone there?")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages",
                    json={"message": "  Yes, how can we help?  "})
    assert r.status_code == 200, r.text
    assert StubMeta.sent[-1][:3] == ("text", PHONE, "Yes, how can we help?")

    listing = client.get("/api/v1/inbox/conversations").json()
    assert listing[0]["phone"] == PHONE and listing[0]["last_direction"] == "OUT"


def test_reply_refused_once_the_window_has_closed(db, client):
    say(db, "hello")
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(hours=25)
    db.commit()
    StubMeta.sent = []  # the bot's greeting to "hello" is not what is tested here
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages", json={"message": "Hi"})
    assert r.status_code == 409
    assert StubMeta.sent == []


def test_unread_counts_clear_when_read(db, client):
    say(db, "one")
    say(db, "two")
    assert client.get("/api/v1/inbox/conversations").json()[0]["unread"] == 2
    client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/read")
    assert client.get("/api/v1/inbox/conversations").json()[0]["unread"] == 0


def test_pin_extraction():
    assert pincode_coverage.extract_pincode("PIN 560 034 please") == "560034"
    assert pincode_coverage.extract_pincode("call 9876543210") is None
    assert pincode_coverage.extract_pincode("012345") is None


# --- Where documents are kept (services/document_store) -------------------------


def _submitted(db, client):
    token = _link(db)
    for d in onboarding_bot.DOCUMENTS:
        client.post(f"/onboard/{token}/files", data={"doc_type": d["key"]},
                    files={"file": (f"{d['key']}.pdf", PDF)})
    client.post(f"/onboard/{token}/submit")
    return conv(db)


def test_documents_are_kept_in_dishas_database_and_never_sent_to_drive(db, client, monkeypatch, tmp_path):
    from src.services import google_drive
    for name in ("session", "create_folder", "upload"):
        monkeypatch.setattr(google_drive, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("Drive was called")))
    _submitted(db, client)
    docs = db.query(OnboardingDocument).filter_by(phone=PHONE).all()
    assert len(docs) == len(onboarding_bot.DOCUMENTS)
    assert all(d.stored_path.startswith(document_store.IN_DB) and d.drive_url is None for d in docs)
    assert db.query(DocumentFile).count() == len(docs)
    assert not any(tmp_path.rglob("*.pdf"))            # nothing written to the disk
    r = client.get(f"/api/v1/inbox/documents/{docs[0].document_id}")
    assert r.status_code == 200 and r.content == PDF and r.headers["content-disposition"].startswith("inline")
    assert "no-store" in r.headers["cache-control"]
    r = client.get(f"/api/v1/inbox/documents/{docs[0].document_id}?download=true")
    assert r.headers["content-disposition"].startswith("attachment")


def test_a_file_whose_only_copy_was_in_drive_says_it_was_removed(db, client):
    _submitted(db, client)
    doc = db.query(OnboardingDocument).first()
    db.query(DocumentFile).filter_by(document_id=doc.document_id).delete()
    doc.stored_path, doc.drive_file_id, doc.drive_url = "/gone/aadhaar.pdf", "file1", "https://drive/file1"
    db.commit()
    r = client.get(f"/api/v1/inbox/documents/{doc.document_id}")
    assert r.status_code == 410 and "upload it again" in r.json()["detail"]
    assert document_store.stored_ids(db, [doc.document_id]) == set()


def test_older_files_on_disk_move_into_the_database(db, client, tmp_path):
    _submitted(db, client)
    doc = db.query(OnboardingDocument).first()
    db.query(DocumentFile).filter_by(document_id=doc.document_id).delete()
    old = tmp_path / "old.pdf"
    old.write_bytes(PDF)
    doc.stored_path = str(old)
    db.commit()
    assert document_store.import_local_files(db) == 1
    assert not old.exists() and db.get(DocumentFile, doc.document_id).data == PDF
    assert document_store.import_local_files(db) == 0


KEY = __import__("base64").b64encode(b"k" * 32).decode()


def test_documents_are_encrypted_in_the_database_with_the_key(db, client, monkeypatch):
    # SBI audit AGM-F02 (11 Dec 2026): a copy of the database shows no one's documents.
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", KEY)
    _submitted(db, client)
    doc = db.query(OnboardingDocument).first()
    blob = db.get(DocumentFile, doc.document_id).data
    assert blob.startswith(document_store.SEALED) and PDF not in blob
    assert client.get(f"/api/v1/inbox/documents/{doc.document_id}").content == PDF
    # Without the key, or with another, it cannot be read; the team is told why.
    monkeypatch.delenv("DOCUMENTS_ENCRYPTION_KEY")
    r = client.get(f"/api/v1/inbox/documents/{doc.document_id}")
    assert r.status_code == 503 and "DOCUMENTS_ENCRYPTION_KEY" in r.json()["detail"]
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", __import__("base64").b64encode(b"x" * 32).decode())
    assert client.get(f"/api/v1/inbox/documents/{doc.document_id}").status_code == 503


def test_files_saved_before_the_key_are_encrypted_once_it_is_set(db, client, monkeypatch):
    _submitted(db, client)
    n = db.query(DocumentFile).count()
    listing = client.get("/api/v1/agents/documents").json()
    assert listing["encryption_on"] is False and listing["not_encrypted"] == n
    assert document_store.encrypt_existing(db) == 0          # no key: nothing to do
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", KEY)
    assert document_store.encrypt_existing(db) == n and document_store.encrypt_existing(db) == 0
    listing = client.get("/api/v1/agents/documents").json()
    assert listing["encryption_on"] is True and listing["encrypted"] == n and listing["not_encrypted"] == 0
    doc = db.query(OnboardingDocument).first()
    assert client.get(f"/api/v1/inbox/documents/{doc.document_id}").content == PDF


def _png(color=(255, 255, 255), size=(100, 50)) -> bytes:
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def _aadhaar_photo(db, client):
    _submitted(db, client)
    doc = document_store.save(db, PHONE, "aadhaar", _png(), "aadhaar.png", "image/png")
    db.commit()
    return doc


def test_an_aadhaar_photo_is_masked_by_hand_and_only_the_masked_one_kept(db, client, monkeypatch):
    import io
    from PIL import Image
    monkeypatch.setenv("DOCUMENTS_ENCRYPTION_KEY", KEY)
    doc = _aadhaar_photo(db, client)
    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    assert [d["needs_mask"] for d in detail["document_files"] if d["doc_type"] == "aadhaar"] == [True]
    _as("op@eko.co.in", "operator")
    box = {"boxes": [{"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.4}]}
    assert client.post(f"/api/v1/inbox/documents/{doc.document_id}/mask", json=box).status_code == 403
    _as("kavya@eko.co.in", "manager")
    r = client.post(f"/api/v1/inbox/documents/{doc.document_id}/mask", json=box)
    assert r.status_code == 200, r.text
    db.expire_all()
    pic = Image.open(io.BytesIO(client.get(f"/api/v1/inbox/documents/{doc.document_id}").content))
    assert pic.getpixel((30, 20)) == (0, 0, 0) and pic.getpixel((90, 45)) == (255, 255, 255)
    assert db.get(DocumentFile, doc.document_id).data.startswith(document_store.SEALED)  # still sealed
    d = db.get(OnboardingDocument, doc.document_id)
    assert d.masked_by == "kavya@eko.co.in" and not document_store.needs_mask(d)


def test_a_pdf_or_a_box_outside_the_picture_is_refused(db, client):
    doc = _aadhaar_photo(db, client)
    _as("mansi@eko.co.in", "admin")
    bad = {"boxes": [{"x": 1.5, "y": 0, "w": 0.2, "h": 0.2}]}
    assert client.post(f"/api/v1/inbox/documents/{doc.document_id}/mask", json=bad).status_code == 400
    pdf = document_store.save(db, PHONE, "pan", PDF, "pan.pdf", "application/pdf")
    db.commit()
    r = client.post(f"/api/v1/inbox/documents/{pdf.document_id}/mask",
                    json={"boxes": [{"x": 0, "y": 0, "w": 0.2, "h": 0.2}]})
    assert r.status_code == 400 and "PDF" in r.json()["detail"]


def test_documents_still_in_drive_are_brought_into_the_table(db, client, monkeypatch):
    from src.services import drive_uploads, google_drive
    doc = _aadhaar_photo(db, client)
    db.query(DocumentFile).filter_by(document_id=doc.document_id).delete()
    doc.stored_path, doc.drive_file_id = "/gone/aadhaar.png", "drive123"
    db.commit()
    assert [d.document_id for d in drive_uploads.waiting(db)] == [doc.document_id]
    trashed = []
    monkeypatch.setattr(google_drive, "download", lambda fid: _png((10, 20, 30)) if fid == "drive123" else None)
    monkeypatch.setattr(google_drive, "trash", lambda fid: trashed.append(fid))
    out = drive_uploads.bring_back(db, trash_after=True)
    assert out == {"moved": 1, "failed": [], "aadhaar_to_mask": 1} and trashed == ["drive123"]
    assert client.get(f"/api/v1/inbox/documents/{doc.document_id}").status_code == 200
    assert drive_uploads.waiting(db) == [] and drive_uploads.bring_back(db)["moved"] == 0


def test_backfill_skips_a_tap_the_webhook_already_recorded(db):
    # The live webhook stores the tap under a new id, and the old leads
    # table keeps its own row for the same tap: copying it again would
    # break the unique Meta id and stop the whole backfill.
    campaign_id, recipient_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name="T", data_source_type="scraped",
                            status="COMPLETED", total_contacts=1))
    db.add(WhatsAppCampaignRecipient(recipient_id=recipient_id, campaign_id=campaign_id,
                                     phone=PHONE, status="READ", provider_message_id="wamid.camp"))
    db.add(WhatsAppButtonClick(click_id=uuid.uuid4().hex, campaign_id=campaign_id,
                               recipient_id=recipient_id, button_text="Interested",
                               provider_message_id="wamid.tap1", clicked_at=inbox.now()))
    db.commit()
    inbox.record_inbound(db, {"from": PHONE.lstrip("+"), "id": "wamid.tap1", "type": "button",
                              "button": {"text": "Interested"}}, None)
    db.commit()

    assert inbox.backfill_from_leads(db) == 0
    assert db.query(WhatsAppMessage).filter(WhatsAppMessage.provider_message_id == "wamid.tap1").count() == 1


# --- Photos, videos and documents people send --------------------------------

def _photo(db, media_id="m1", caption="my shop"):
    msg = inbox.record_inbound(db, {"from": PHONE.lstrip("+"), "id": f"wamid.{media_id}", "type": "image",
                                    "image": {"id": media_id, "mime_type": "image/jpeg", "caption": caption}},
                               "Ravi")
    db.commit()
    return msg


def test_a_photo_is_fetched_and_shown_in_the_thread(db, client):
    StubMeta.media["m1"] = (PNG, "image/png")
    msg = _photo(db)
    inbox.fetch_media(msg)
    db.commit()

    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    shown = next(m for m in detail["messages"] if m["id"] == msg.message_id)
    # The page learns the file is there, never where it is on the server.
    assert shown["payload"]["available"] is True and "stored" not in shown["payload"]

    r = client.get(f"/api/v1/inbox/media/{msg.message_id}")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"].startswith("inline")


def test_a_file_not_fetched_on_arrival_is_fetched_when_opened(db, client):
    msg = _photo(db, "m2")
    assert inbox.fetch_media(msg) == "Media not found"
    db.commit()
    StubMeta.media["m2"] = (PNG, "image/jpeg")

    r = client.get(f"/api/v1/inbox/media/{msg.message_id}")
    assert r.status_code == 200 and r.content == PNG


def test_an_unknown_file_type_is_only_ever_downloaded(db, client):
    # (A web page or an archive is blocked outright; see the malware test.)
    StubMeta.media["d1"] = (b"<b>notes</b>", "application/x-custom-notes")
    msg = inbox.record_inbound(db, {"from": PHONE.lstrip("+"), "id": "wamid.d1", "type": "document",
                                    "document": {"id": "d1", "filename": "notes.xyz", "mime_type": "application/x-custom-notes"}},
                               None)
    db.commit()
    r = client.get(f"/api/v1/inbox/media/{msg.message_id}")
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-type"] == "application/octet-stream"


# --- Only people an AutoGMap campaign reached --------------------------------

OTHER = "+919000000002"


def test_the_bot_leaves_people_from_elsewhere_alone(db, client):
    # Someone writing to the shared number who was never sent our campaign.
    msg = inbox.record_inbound(db, {"from": OTHER.lstrip("+"), "id": "wamid.other1", "type": "button",
                                    "button": {"text": "Interested"}}, "Someone else")
    db.commit()
    onboarding_bot.handle(db, inbox.conversation(db, OTHER), msg)
    db.commit()
    assert StubMeta.sent == []

    # Still shown in the inbox, just not marked as ours.
    listing = {c["phone"]: c for c in client.get("/api/v1/inbox/conversations").json()}
    assert listing[OTHER]["from_campaign"] is False


def test_people_a_campaign_reached_are_marked_from_autogmap(db, client):
    say(db, "hello")
    listing = {c["phone"]: c for c in client.get("/api/v1/inbox/conversations").json()}
    assert listing[PHONE]["from_campaign"] is True
    assert client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()["from_campaign"] is True


def test_only_the_required_documents_hold_up_submitting(db, client):
    token = _link(db)
    for d in onboarding_bot.REQUIRED_DOCUMENTS[:-1]:
        client.post(f"/onboard/{token}/files", data={"doc_type": d["key"]}, files={"file": ("a.pdf", PDF)})
    r = client.post(f"/onboard/{token}/submit")
    assert r.status_code == 400 and onboarding_bot.REQUIRED_DOCUMENTS[-1]["label"] in r.json()["detail"]

    last = onboarding_bot.REQUIRED_DOCUMENTS[-1]
    client.post(f"/onboard/{token}/files", data={"doc_type": last["key"]}, files={"file": ("a.pdf", PDF)})
    assert client.post(f"/onboard/{token}/submit").json() == {"status": "submitted"}


# --- Language, and the webinar ----------------------------------------------

def _punjabi_campaign(db):
    """Send PHONE a campaign whose template is written in Punjabi."""
    template_id, campaign_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=template_id, name="Punjab", body="ਸਤ ਸ੍ਰੀ ਅਕਾਲ {{1}}",
                            language_code="pa", buttons=campaign_buttons.quick_replies("pa")))
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name="Punjab", template_id=template_id,
                            data_source_type="scraped", status="COMPLETED", total_contacts=1))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id,
                                     phone=PHONE, status="READ", provider_message_id="wamid.punjab"))
    db.commit()


def test_interested_first_asks_the_language(db):
    tap_campaign(db, lang=None)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert kind == "buttons" and [b["id"] for b in buttons] == ["lang:en", "lang:hi"]
    assert conv(db).bot_step == onboarding_bot.CHOOSE_LANG


def test_the_campaigns_own_language_is_offered_and_used(db):
    _punjabi_campaign(db)
    tap_campaign(db, lang=None)
    assert [b["id"] for b in StubMeta.sent[-1][3]] == ["lang:en", "lang:hi", "lang:pa"]
    tap(db, "lang:pa")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["pa"]["ask_pin"]
    say(db, SERVED_PIN)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body == bot_messages.MESSAGES["pa"]["ask_education"]
    assert [b["title"] for b in buttons] == ["12ਵੀਂ/ਡਿਪਲੋਮਾ", "ਗ੍ਰੈਜੂਏਟ/ਪੀਜੀ", "ਹੋਰ"]
    qualify(db)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body == bot_messages.MESSAGES["pa"]["ask_invest"]
    assert [b["title"] for b in buttons] == ["ਹਾਂ", "ਨਹੀਂ"]


def test_a_typed_language_name_counts(db):
    tap_campaign(db, lang=None)
    say(db, "Hindi")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["hi"]["ask_pin"]


@pytest.fixture
def told(monkeypatch):
    from src.services import notifier
    calls = []
    monkeypatch.setattr(notifier, "notify_webinar", lambda to, details: calls.append(details))
    return calls





def test_every_language_has_every_message_and_short_buttons():
    keys = set(bot_messages.MESSAGES["en"])
    for lang, msgs in bot_messages.MESSAGES.items():
        assert set(msgs) == keys, lang
        for k in ("yes", "no", "link_button"):
            assert len(msgs[k]) <= 20, (lang, k)
    for lang, label in campaign_buttons.WEBINAR.items():
        # A template's button may be 25 characters; one the bot sends, 20.
        assert len(label) <= 25 and campaign_buttons.is_webinar(label)
        title = campaign_buttons.webinar_title(lang)
        assert len(title) <= 20 and title.split()[0] == label.split()[0]
    # Buttons on templates approved before the rename still start the flow.
    for label in campaign_buttons.OLD_WEBINAR.values():
        assert campaign_buttons.is_webinar(label)
    assert campaign_buttons.is_webinar("પર્સનલ ગાઇડન્સ જોઈએ")
    assert not campaign_buttons.is_webinar("Interested")


def test_a_new_campaign_in_another_language_asks_again(db):
    # Chose Hindi while the newest campaign was English...
    tap_campaign(db, text=campaign_buttons.WEBINAR["en"], lang="hi")
    # ...then a Punjabi campaign arrives, and its button is tapped.
    _punjabi_campaign(db)
    tap_campaign(db, text=campaign_buttons.WEBINAR["pa"], lang=None)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert [b["id"] for b in buttons] == ["lang:en", "lang:hi", "lang:pa"]
    tap(db, "lang:pa")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["pa"]["guidance_open"]


def test_one_stray_letter_does_not_change_a_templates_language():
    class T:
        language_code = "en_US"
        body = "નમસ્તે, આ ગુજરાતી સંદેશ છે ਰ"
    assert onboarding_bot.language_of_template(T()) == "gu"
    T.language_code = "gu"
    assert onboarding_bot.language_of_template(T()) == "gu"


# --- Education and franchise, before the investment question ----------------

def test_below_12th_is_told_politely_and_the_flow_ends(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    tap(db, "edu:other")
    assert StubMeta.sent[-1][2] == onboarding_bot.NOT_ELIGIBLE_TEXT
    assert "12th" in StubMeta.sent[-1][2]
    c = conv(db)
    assert c.bot_step == onboarding_bot.NOT_ELIGIBLE and c.bot_data["education"] == "other"
    count = len(StubMeta.sent)
    tap(db, "invest:yes")  # an old button tapped later does not slip past
    assert conv(db).bot_step == onboarding_bot.NOT_ELIGIBLE
    assert all("Aadhaar" not in m[2] for m in StubMeta.sent[count:])


def test_someone_left_at_the_old_franchise_step_still_goes_on(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.bot_step = onboarding_bot.AWAIT_FRANCHISE  # asked before the questions were joined
    db.commit()
    tap(db, "franchise:no")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_INVEST
    assert conv(db).bot_data["franchise"] is False


def test_typed_education_counts(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Graduate")
    assert StubMeta.sent[-1][2] == onboarding_bot.ASK_INVEST


def test_an_unclear_education_answer_gets_the_buttons_again(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "not sure")
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body == onboarding_bot.ASK_EDUCATION
    assert [b["id"] for b in buttons] == ["edu:12", "edu:grad", "edu:other"]


def test_every_language_has_short_education_buttons():
    for lang, msgs in bot_messages.MESSAGES.items():
        for k in ("edu_12", "edu_grad", "edu_other"):
            assert len(msgs[k]) <= 20, (lang, k, msgs[k])


# --- Questions the bot cannot answer, for a person ---------------------------

def test_a_question_marks_the_conversation_and_is_thanked(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    # Not in Eko's FAQ ("Isme kitna kamaunga?" now is: the bot answers that itself).
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    body = StubMeta.sent[-1][2]
    assert body.startswith((bot_messages.MESSAGES["en"]["question_ack"], bot_messages.HINGLISH["question_ack"]))   # asked in Hinglish: Hinglish (19 Nov 2026)
    assert onboarding_bot.ASK_EDUCATION in body or "padhai" in body  # and the question it left is asked again (in their language)
    c = conv(db)
    assert c.needs_attention and c.attention_reason == "Kya aap Sunday ko bhi baat karte ho?"
    assert c.bot_step == onboarding_bot.AWAIT_EDUCATION


def test_a_question_at_the_pin_step_is_not_a_failed_attempt(db):
    tap_campaign(db)
    say(db, "PIN code kya hota hai?")
    c = conv(db)
    assert c.needs_attention and c.bot_step == onboarding_bot.AWAIT_PIN
    assert c.bot_data.get("pin_attempts", 0) == 0


def test_plain_replies_do_not_need_attention(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "ok")
    assert not conv(db).needs_attention


def test_a_question_while_the_bot_is_paused_still_needs_attention(db):
    say(db, "hello")
    c = conv(db)
    c.bot_paused = True
    db.commit()
    count = len(StubMeta.sent)
    say(db, "When will someone call me?")
    assert conv(db).needs_attention and len(StubMeta.sent) == count


def test_people_from_elsewhere_are_never_marked(db):
    msg = inbox.record_inbound(db, {"from": "919000000002", "id": "wamid.q2", "type": "text",
                                    "text": {"body": "What is this?"}}, None)
    db.commit()
    other = inbox.conversation(db, "+919000000002")
    onboarding_bot.handle(db, other, msg)
    assert not other.needs_attention


def test_three_failed_pins_need_a_person(db):
    tap_campaign(db)
    for text in ("hello", "999", "nope"):
        say(db, text)
    c = conv(db)
    assert c.bot_step == onboarding_bot.HANDOVER and c.needs_attention


def test_attention_can_be_set_by_hand_and_only_resolved_by_hand(db, client):
    say(db, "hello")
    path = f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention"
    assert client.post(path, json={"needed": True}).status_code == 200
    item = client.get("/api/v1/inbox/conversations").json()[0]
    assert item["needs_attention"] and "admin@eko.co.in" in item["attention_reason"]
    # A reply alone does not clear it.
    client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages", json={"message": "Hi!"})
    assert conv(db).needs_attention
    assert client.post(path, json={"needed": False}).status_code == 200
    c = conv(db)
    assert not c.needs_attention and c.attention_resolved_by == "admin@eko.co.in"


def test_attention_cannot_be_set_on_someone_from_elsewhere(db, client):
    inbox.record_inbound(db, {"from": "919000000002", "id": "wamid.q3", "type": "text",
                              "text": {"body": "hi"}}, None)
    db.commit()
    r = client.post("/api/v1/inbox/conversations/919000000002/attention", json={"needed": True})
    assert r.status_code == 409


# --- Nudges, an hour after someone stops answering ---------------------------

from src.services import nudges  # noqa: E402


def _hours_later(h):
    return inbox.now() + timedelta(hours=h)


def test_someone_quiet_for_an_hour_is_nudged_once_with_the_same_question(db):
    tap_campaign(db)
    say(db, SERVED_PIN)          # the bot asks about education, and they go quiet
    count = len(StubMeta.sent)
    assert nudges.tick(db, _hours_later(0.5)) == 0, "not before an hour"
    assert nudges.tick(db, _hours_later(1.1)) == 1
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body.startswith(bot_messages.MESSAGES["en"]["nudge"])
    assert onboarding_bot.ASK_EDUCATION in body
    assert [b["id"] for b in buttons] == ["edu:12", "edu:grad", "edu:other"]
    assert len(StubMeta.sent) == count + 1
    assert nudges.tick(db, _hours_later(3)) == 0, "one reminder per pause"


def test_nudge_tick_uses_one_typed_eligibility_worker_and_preserves_single_send(db, monkeypatch):
    from src.services import template_workers
    tap_campaign(db)
    say(db, SERVED_PIN)
    calls = []
    original_execute = template_workers.execute

    def capture(task, handler):
        calls.append((task.parent_agent, task.worker_type, task.input.phone, task.input.bot_step))
        return original_execute(task, handler)

    monkeypatch.setattr(template_workers, "execute", capture)
    before = len(StubMeta.sent)
    assert nudges.tick(db, _hours_later(1.1)) == 1
    assert calls == [("nudges", template_workers.WorkerType.NUDGE_ELIGIBILITY,
                      PHONE, conv(db).bot_step)]
    assert len(StubMeta.sent) == before + 1
    # If message timestamps tie or sort imperfectly, the old bot question can
    # appear newer than the reminder. The persisted nudge marker still closes
    # this unanswered pause.
    reminder_id = conv(db).bot_data["nudge_message_id"]
    reminder = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == reminder_id).one_or_none()
    assert reminder is not None
    reminder.created_at = inbox.aware(conv(db).last_inbound_at) - timedelta(microseconds=1)
    db.commit()
    assert nudges.tick(db, _hours_later(3)) == 0
    assert len(StubMeta.sent) == before + 1


def _age(db, hours):
    """Move the whole conversation this many hours into the past."""
    for m in db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == PHONE).all():
        m.created_at = inbox.aware(m.created_at) - timedelta(hours=hours)
    c = conv(db)
    c.last_inbound_at = inbox.aware(c.last_inbound_at) - timedelta(hours=hours)
    db.commit()


def test_an_unanswered_reminder_is_followed_by_one_closure_at_20_hours(db):
    from src.services import nudge_messages
    tap_campaign(db)
    say(db, SERVED_PIN)
    assert nudges.tick(db, _hours_later(2.1)) == 1          # the reminder, with the question
    assert onboarding_bot.ASK_EDUCATION in StubMeta.sent[-1][2]
    assert nudges.tick(db, _hours_later(19)) == 0, "not before 20 hours"
    assert nudges.tick(db, _hours_later(20.1)) == 1
    assert StubMeta.sent[-1][2] == nudge_messages.QUIET_CLOSE["en"]
    assert onboarding_bot.ASK_EDUCATION not in StubMeta.sent[-1][2]
    assert nudges.tick(db, _hours_later(22)) == 0, "nothing more after the closure"


def test_no_closure_without_a_reminder_first(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "nudge_message_id": None}
    db.commit()
    # The reminder goes first even this late; the closure only after it.
    assert nudges.tick(db, _hours_later(20.1)) == 1
    assert onboarding_bot.ASK_EDUCATION in StubMeta.sent[-1][2]


def test_a_marker_left_by_an_older_pause_neither_blocks_the_reminder_nor_closes_early(db):
    # Before this release a reply never cleared nudge_message_id, so live chats
    # carry ids from reminders long answered. They must not count for a new pause.
    from src.services import nudge_messages
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "nudge_message_id": "old-reminder-from-an-earlier-pause"}
    db.commit()
    assert nudges.tick(db, _hours_later(2.1)) == 1          # this pause still gets its reminder
    assert onboarding_bot.ASK_EDUCATION in StubMeta.sent[-1][2]
    assert StubMeta.sent[-1][2] != nudge_messages.QUIET_CLOSE["en"]


def test_a_stale_marker_alone_does_not_send_the_closure(db):
    from src.services import nudge_messages
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "nudge_message_id": "old-reminder-from-an-earlier-pause"}
    db.commit()
    # 20 hours in with no reminder sent in this pause: the reminder goes, not the closure.
    assert nudges.tick(db, _hours_later(20.1)) == 1
    assert StubMeta.sent[-1][2] != nudge_messages.QUIET_CLOSE["en"]
    assert onboarding_bot.ASK_EDUCATION in StubMeta.sent[-1][2]


def test_the_closure_is_written_in_every_language():
    from src.services import nudge_messages
    for v in nudge_messages.VARIANTS:
        assert nudge_messages.QUIET_CLOSE[v].strip() and "🙏" in nudge_messages.QUIET_CLOSE[v]


def test_a_reply_and_a_new_pause_gets_a_new_nudge(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    _age(db, 1.1)
    assert nudges.tick(db) == 1
    tap(db, "edu:12")            # they come back, then go quiet again
    assert nudges.tick(db) == 0
    assert nudges.tick(db, _hours_later(1.1)) == 1
    assert onboarding_bot.ASK_INVEST in StubMeta.sent[-1][2]


def test_the_nudge_is_in_their_language(db):
    tap_campaign(db, lang="hi")
    assert nudges.tick(db, _hours_later(1.1)) == 1
    body = StubMeta.sent[-1][2]
    assert body.startswith(bot_messages.MESSAGES["hi"]["nudge"])
    assert bot_messages.MESSAGES["hi"]["bad_pin"] in body


def test_no_nudge_when_waiting_for_a_person_or_after_the_window(db):
    tap_campaign(db)
    c = conv(db)
    c.needs_attention = True
    db.commit()
    assert nudges.tick(db, _hours_later(1.1)) == 0
    c.needs_attention = False
    db.commit()
    assert nudges.tick(db, _hours_later(23.95)) == 0, "too close to the 24-hour limit"


def test_no_nudge_once_the_flow_has_ended(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    tap(db, "edu:other")         # not eligible: nothing left to ask
    assert nudges.tick(db, _hours_later(2)) == 0


# --- Sending files from the inbox ---------------------------------------------

def test_a_photo_is_sent_and_shown_in_the_thread(db, client):
    say(db, "hello")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/media",
                    files={"file": ("shop.png", PNG, "image/png")}, data={"caption": "Our kiosk 😊"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kind"] == "image" and out["payload"]["available"] and "stored" not in out["payload"]
    assert StubMeta.sent[-1][:3] == ("image", PHONE, "Our kiosk 😊")
    # The thread can show it back.
    got = client.get(f"/api/v1/inbox/media/{out['id']}")
    assert got.status_code == 200 and got.content == PNG


def test_an_unknown_type_goes_as_a_document_and_size_is_checked(db, client):
    say(db, "hello")
    path = f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/media"
    r = client.post(path, files={"file": ("list.xlsx", b"PK" + bytes([3, 4]) + b"data", "application/vnd.ms-excel")})
    assert r.status_code == 200 and r.json()["kind"] == "document"
    assert StubMeta.sent[-1][3]["filename"] == "list.xlsx"
    big = bytes([0xFF, 0xD8, 0xFF]) + b"0" * (5 * 1024 * 1024 + 10)
    assert client.post(path, files={"file": ("big.jpg", big, "image/jpeg")}).status_code == 413


def test_no_file_after_the_window_has_closed(db, client):
    say(db, "hello")
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(hours=25)
    db.commit()
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/media",
                    files={"file": ("a.png", PNG, "image/png")})
    assert r.status_code == 409


# --- Voice notes ---------------------------------------------------------------

@pytest.fixture
def heard(monkeypatch):
    """Whisper stands in: what it will hear, and in which language."""
    from src.services import transcribe
    said = {"text": "", "language": "hi", "probability": 0.95}
    monkeypatch.setattr(transcribe, "transcribe", lambda path, fallback_language=None: dict(said))
    return said


def _voice(db, media_id="v1"):
    StubMeta.media[media_id] = (b"OggS" + b"0" * 40, "audio/ogg")
    msg = inbox.record_inbound(db, {"from": PHONE.lstrip("+"), "id": f"wamid.{media_id}", "type": "audio",
                                    "audio": {"id": media_id, "mime_type": "audio/ogg; codecs=opus"}}, None)
    db.commit()
    c = conv(db)
    onboarding_bot.transcribe_voice(db, c, msg)
    onboarding_bot.handle(db, c, msg)
    db.commit()
    return msg


def test_a_spoken_pin_is_understood_and_answered_in_the_language_spoken(db, heard):
    tap_campaign(db)                              # English chosen
    heard.update(text="मेरा पिन कोड 110001 है", language="hi")
    msg = _voice(db)
    assert msg.payload["transcript"] == "मेरा पिन कोड 110001 है"
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["hi"]["ask_education"]
    assert conv(db).bot_data["lang"] == "hi"


def test_a_spoken_question_is_marked_for_a_person(db, heard):
    tap_campaign(db)
    # Not in Eko's FAQ ("इसमें कितना पैसा लगेगा" now is: the bot answers it, and a person still checks).
    heard.update(text="मेरे घर का पता बदलना है, क्या करना होगा", language="hi")
    _voice(db)
    c = conv(db)
    assert c.needs_attention and "पता" in c.attention_reason
    assert StubMeta.sent[-1][2].startswith(bot_messages.MESSAGES["hi"]["question_ack"])


def test_a_voice_note_that_cannot_be_transcribed_is_kept(db, monkeypatch):
    from src.services import transcribe

    def broken(path, fallback_language=None):
        raise RuntimeError("model unavailable")
    monkeypatch.setattr(transcribe, "transcribe", broken)
    tap_campaign(db)
    msg = _voice(db, "v2")
    assert "model unavailable" in msg.payload["transcript_error"]
    assert msg.payload.get("stored")              # still there to listen to


def test_a_voice_note_the_bot_cannot_act_on_always_needs_a_person(db, heard):
    tap_campaign(db)
    say(db, SERVED_PIN)                  # waiting for education
    heard.update(text="Mam nadzieje", language="hi")   # a wrong transcript
    _voice(db, "v9")
    c = conv(db)
    assert c.needs_attention and c.attention_reason.startswith("Voice note")
    assert StubMeta.sent[-1][2].startswith(bot_messages.MESSAGES["hi"]["question_ack"])


def test_wanting_to_ask_counts_as_a_question(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "ok")                        # a plain reply, paced
    say(db, "Mujhe kuch puchna hai")     # straight after: still answered and marked
    assert conv(db).needs_attention
    assert StubMeta.sent[-1][2].startswith((bot_messages.MESSAGES["en"]["question_ack"], bot_messages.HINGLISH["question_ack"]))   # asked in Hinglish: Hinglish (19 Nov 2026)


def test_the_language_is_chosen_among_the_bots_own():
    from src.services import transcribe

    class Model:
        def detect_language(self, audio):
            return "pl", 0.46, [("pl", 0.46), ("ru", 0.13), ("en", 0.05), ("hi", 0.04), ("ur", 0.03)]
    # Polish and Russian are not options; Urdu counts as Hindi, which then leads.
    assert transcribe.choose_language(Model(), None)[0] == "hi"
    # The conversation's own language is preferred when the scores are close.
    assert transcribe.choose_language(Model(), None, fallback_language="en")[0] == "en"


def test_questions_are_answered_past_the_few_in_a_row_limit(db, monkeypatch):
    # Someone whose documents are in is past every question, so all they say
    # is "not understood"; their questions must still be answered.
    monkeypatch.setattr(onboarding_bot, "FALLBACK_GAP", timedelta(0))
    tap_campaign(db)
    for i in range(onboarding_bot.MAX_FALLBACK_STREAK):
        say(db, f"ok {i}")
    sent = len(StubMeta.sent)
    say(db, "Mere kuch sawal hain")
    assert len(StubMeta.sent) == sent + 1
    assert StubMeta.sent[-1][2].startswith((bot_messages.MESSAGES["en"]["question_ack"], bot_messages.HINGLISH["question_ack"]))   # asked in Hinglish: Hinglish (19 Nov 2026)


def test_a_run_of_replies_is_forgotten_after_a_while(db, monkeypatch):
    monkeypatch.setattr(onboarding_bot, "FALLBACK_GAP", timedelta(0))
    tap_campaign(db)
    for i in range(onboarding_bot.MAX_FALLBACK_STREAK + 1):
        say(db, f"ok {i}")
    c = conv(db)
    earlier = inbox.now() - onboarding_bot.STREAK_RESET - timedelta(minutes=1)
    c.bot_data = {**c.bot_data, "fallback_at": earlier.isoformat()}
    db.commit()
    sent = len(StubMeta.sent)
    say(db, "ok again")
    assert len(StubMeta.sent) == sent + 1


def test_a_hindi_note_is_written_out_by_the_hindi_model(monkeypatch):
    from src.services import transcribe

    used = []

    class Model:
        def __init__(self, name):
            self.name = name

        def detect_language(self, audio):
            return "hi", 0.9, [("hi", 0.9)]

        def transcribe(self, audio, **kw):
            used.append(self.name)
            return [type("S", (), {"text": "मुझे सवाल पूछना है"})()], None

    monkeypatch.setattr(transcribe, "_load", lambda name=None: Model(name or transcribe.MODEL))
    monkeypatch.setattr(transcribe, "_audio", lambda path: None)
    assert transcribe.transcribe("x.ogg")["text"] == "मुझे सवाल पूछना है"
    assert used == [transcribe.HINDI_MODEL]


def test_a_draft_with_the_old_webinar_button_is_submitted_with_the_new_one():
    from types import SimpleNamespace

    from src.services import whatsapp_service

    draft = SimpleNamespace(
        language_code="gu", header_type=None, header_content=None, body="Hello", footer=None,
        buttons=[{"type": "QUICK_REPLY", "text": "Interested"},
                 {"type": "QUICK_REPLY", "text": campaign_buttons.OLD_WEBINAR["gu"]}])
    components = whatsapp_service.build_meta_components(draft)
    buttons = next(c for c in components if c["type"] == "BUTTONS")["buttons"]
    assert [b["text"] for b in buttons] == ["Interested", "પર્સનલ ગાઇડન્સ જોઈએ"]


def _tapped_at(monkeypatch, hour, minute):
    """Make it this time of day in India when the button is tapped."""
    from datetime import datetime, timezone

    at = datetime(2026, 10, 14, hour, minute, tzinfo=onboarding_bot.IST).astimezone(timezone.utc)
    monkeypatch.setattr(onboarding_bot, "GUIDANCE_TODAY_UNTIL", 18)
    monkeypatch.setattr(inbox, "now", lambda: at)


def test_a_new_education_answer_after_not_eligible_carries_on(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db, "other")
    assert conv(db).bot_step == onboarding_bot.NOT_ELIGIBLE
    qualify(db, "12")                    # tapped the right one after all
    assert conv(db).bot_step == onboarding_bot.AWAIT_INVEST
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["en"]["ask_invest"]


def test_typing_12_after_not_eligible_carries_on(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db, "other")
    say(db, "12")
    assert conv(db).bot_step == onboarding_bot.AWAIT_INVEST


def test_the_investment_question_explains_a_franchise_business_and_so_does_its_nudge(db):
    for lang, msgs in bot_messages.MESSAGES.items():
        assert msgs["ask_invest"].split("\n\n")[1] == bot_messages._FRANCHISE_MEANING[lang]
    assert "background" not in bot_messages.MESSAGES["en"]["ask_invest"]
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)                  # asked about investing, and they go quiet
    assert nudges.tick(db, _hours_later(1.1)) == 1
    body = StubMeta.sent[-1][2]
    assert "A franchise business means running your own outlet" in body
    assert bot_messages.MESSAGES["en"]["ask_invest"] in body


def test_a_question_the_faq_answers_is_answered_and_the_question_asked_again(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)                                  # now asked about investing
    say(db, "Kitna invest karna hoga?")
    body = StubMeta.sent[-1][2]
    assert body.startswith(("₹3–5 lakh, depending", "INR 3–5 lakh"))  # in the language asked (19 Nov 2026)
    assert bot_messages.MESSAGES["en"]["ask_invest"] in body or bot_messages.HINGLISH["ask_invest"] in body  # and the question follows
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_INVEST
    assert not c.needs_attention, "an answered question needs nobody"
    assert c.bot_data["faq_answered"] == ["investment"]


@pytest.mark.parametrize("said, expected_faq, needs_attention", [
    ("Kitna invest karna hoga?", ["investment"], False),
    ("Mere ghar ka pata badalna hai, kya karna hoga?", [], True),
])
def test_faq_parent_uses_one_resolution_worker_and_keeps_existing_fallback(
        db, monkeypatch, said, expected_faq, needs_attention):
    from src.services import template_workers
    tap_campaign(db)
    calls = []
    original_execute = template_workers.execute

    def capture(task, handler):
        if task.worker_type is template_workers.WorkerType.FAQ_RESOLUTION:
            calls.append((task.parent_agent, task.input.phone, task.input.message_id, task.input.bot_step))
        return original_execute(task, handler)

    monkeypatch.setattr(template_workers, "execute", capture)
    before = len(StubMeta.sent)
    say(db, said)
    assert len(calls) == 1
    assert calls[0][0] == "faq_answer_bot" and calls[0][1] == PHONE
    assert calls[0][2] and calls[0][3] == conv(db).bot_step
    assert conv(db).needs_attention is needs_attention
    assert len(StubMeta.sent) == before + 1
    if expected_faq:
        assert conv(db).bot_data["faq_answered"] == expected_faq
        assert "3–5 lakh" in StubMeta.sent[-1][2]


def test_the_faq_answer_is_in_the_persons_language(db):
    tap_campaign(db, lang="hi")
    say(db, "क्या फिक्स सैलरी मिलेगी?")
    assert StubMeta.sent[-1][2].startswith("नहीं। यह नौकरी नहीं, बिज़नेस है।")


def test_a_question_the_faq_does_not_answer_still_goes_to_a_person(db):
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    c = conv(db)
    assert c.needs_attention
    assert StubMeta.sent[-1][2].startswith((bot_messages.MESSAGES["en"]["question_ack"], bot_messages.HINGLISH["question_ack"]))   # asked in Hinglish: Hinglish (19 Nov 2026)


def test_a_voice_note_answered_from_the_faq_is_still_checked_by_a_person(db, heard):
    tap_campaign(db)
    heard.update(text="apply karne ki fees kitni hai", language="hi")
    _voice(db, "vf")
    # Heard as Hindi in Latin letters, so answered in Hinglish.
    assert StubMeta.sent[-1][2].startswith("Apply karne ki koi fee nahi hai.")
    assert conv(db).needs_attention


def test_what_the_5_lakh_is_for_comes_before_the_investment_question(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    (_k1, _t1, explained, b1), (_k2, _t2, question, b2) = StubMeta.sent[count:count + 2]
    assert explained == bot_messages.MESSAGES["en"]["invest_explained"] and not b1
    assert explained.startswith("💼 *How ₹3–5 lakh (depending on your location) is used*")
    assert "e-wallet" in explained and "₹1–1.5 lakh" in explained and "In the evening, the amount you transacted" in explained and "Some of the money stays with you" in explained and "mini branch" in explained
    assert "security deposit" not in explained
    assert "₹3–5 lakh (depending on your location)" in question
    assert question == bot_messages.MESSAGES["en"]["ask_invest"]
    assert [b["id"] for b in b2] == ["invest:yes", "invest:no"]


def test_asking_how_much_to_invest_also_explains_the_e_wallet(db):
    tap_campaign(db)
    say(db, "Kitna invest karna hoga?")       # asked in Hinglish: answered in Hinglish
    assert bot_messages.HINGLISH["invest_explained"] in StubMeta.sent[-1][2]


@pytest.fixture
def emailed(monkeypatch):
    from src.services import notifier
    sent = []
    monkeypatch.setattr(notifier, "notify_attention",
                        lambda to, summary, text, url: sent.append({"to": to, "summary": summary, "text": text}) or True)
    return sent


def test_a_question_left_for_a_person_is_emailed_with_the_summary(db, emailed):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    assert len(emailed) == 1
    text = emailed[0]["text"]
    assert f"Phone:     {PHONE}" in text and "PIN code:" in text and "District:" in text and "Tehsil:" in text
    # The team reads it in Hinglish (the user, 2026-10-23).
    assert "SHORT MEIN" in text and "AB TAK KI BAATCHEET" in text
    assert "Poocha: “Mere ghar ka pata badalna hai, kya karna hoga?”. Aapke reply ka wait hai." in text
    assert "SAWAAL JO AAPKE REPLY KA WAIT KAR RAHE HAIN" in text and "AAGE KYA KAREIN" in text
    # A second question straight after is one email, not two.
    say(db, "Aur kya documents lagenge?")
    assert len(emailed) == 1 or emailed[-1]["summary"]["attention"]["reason"] != emailed[0]["summary"]["attention"]["reason"]


def test_a_question_the_faq_answers_sends_no_email(db, emailed):
    tap_campaign(db)
    say(db, "Apply karne ki fees kitni hai?")
    assert emailed == []


def test_the_summary_shows_questions_answers_and_what_to_send_next(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)                                   # now at the investment question
    say(db, "Kitna invest karna hoga?")           # answered from the FAQ
    say(db, "Mera naam Ravi hai")                 # something else
    r = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/summary")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["person"]["phone"] == PHONE
    assert any(line.startswith("PIN 110001 diya") for line in s["story"])
    q = s["questions"][-1]
    assert q["text"] == "Kitna invest karna hoga?" and q["answered_by_bot"]
    assert q["answers"][0]["answer"]          # in Hinglish, as it was asked (19 Nov 2026)
    assert [o["text"] for o in s["other_messages"]] == ["Mera naam Ravi hai"]
    assert "Investment" in s["next"]["action"] and s["next"]["reply"] in (
        bot_messages.MESSAGES["en"]["ask_invest"], bot_messages.MESSAGES["hi"]["ask_invest"], bot_messages.HINGLISH["ask_invest"])


def test_attention_alerts_list_waiting_conversations_until_resolved(db, client):
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    alerts = client.get("/api/v1/inbox/attention-alerts").json()
    assert [a["phone"] for a in alerts] == [PHONE]
    assert alerts[0]["reason"].startswith("Mere ghar ka pata")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention", json={"needed": False})
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/inbox/attention-alerts").json() == []


def test_a_ticket_is_raised_once_and_solved_with_question_resolved(db, client, emailed):
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    say(db, "Kya aap Sunday ko bhi baat karte ho?")         # a second question: the same ticket
    open_ = client.get("/api/v1/inbox/tickets?status=open").json()
    assert len(open_) == 1
    t = open_[0]
    first = t["ticket_id"]
    assert re.fullmatch(r"TKT-\d{5}", first) and t["status"] == "Not resolved" and t["phone"] == PHONE
    assert t["question"].startswith("Mere ghar ka pata") and t["latest_question"] == "Kya aap Sunday ko bhi baat karte ho?"
    assert t["questions_count"] == 2 and t["raised_via"] == "bot"
    # The alert, the chat and the email all carry the ticket id.
    assert client.get("/api/v1/inbox/attention-alerts").json()[0]["ticket_id"] == first
    assert client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()["ticket_id"] == first
    assert f"Ticket:    {first}" in emailed[0]["text"]

    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention", json={"needed": False}).json()
    assert r["ticket"]["status"] == "Resolved" and r["ticket"]["resolved_by"]
    assert client.get("/api/v1/inbox/tickets?status=open").json() == []
    assert [x["ticket_id"] for x in client.get("/api/v1/inbox/tickets/recently-resolved").json()] == [first]
    # A new question after that raises a new ticket.
    say(db, "Ek aur sawal hai, aapka office kahan hai?")
    ids = [x["ticket_id"] for x in client.get("/api/v1/inbox/tickets").json()]
    assert len(ids) == 2 and ids[1] == first and ids[0] > first


def test_team_emails_go_to_the_admin_and_kavya_once_each(monkeypatch):
    from src.services import notifier
    monkeypatch.setattr(notifier, "NOTIFY_ALSO", "team.member@eko.co.in, Admin@Eko.in")
    assert notifier.team("admin@eko.in") == "admin@eko.in, team.member@eko.co.in"


def test_a_chat_that_did_not_come_from_a_campaign_is_summarised_for_what_it_is(db, client):
    from src.services import chat_summary
    for i in range(2):
        inbound(db, "image", image={"id": f"m{i}", "mime_type": "image/jpeg"})
    say(db, "isko install karna hai sir")
    c = conv(db)
    assert c.bot_step is None
    s = chat_summary.summarise(db, c)
    assert s["direct"] and s["headline"] == "Seedha humein likha"
    assert "seedha humein likha" in s["in_short"] and "2 photo bheja" in s["in_short"]
    assert "device install ya setup karna" in s["in_short"] and "Abhi tak kisi ne reply nahi kiya" in s["in_short"]
    assert "2 photo bheje" in [t["text"] for t in s["timeline"]]
    assert "Interested" not in s["next"]["action"] and "support team" in s["next"]["action"]
    assert s["next"]["reply"].startswith("Namaste") and s["next"]["reply_language"] == "Hinglish"
    # The team's own reply shows in the conversation and in short.
    inbox.send(db, PHONE, "Ji, hum aapko call karte hain", sent_by="team.member@eko.co.in")
    db.commit()
    s = chat_summary.summarise(db, conv(db))
    assert any(t["kind"] == "team" and t["text"].startswith("Team Member ne reply kiya") for t in s["timeline"])
    assert "Team ne" in s["in_short"] and "reply kiya" in s["in_short"]



# --- Handover between the bot and a person, and dispositions ------------------

def test_a_reply_by_hand_takes_the_chat_over_and_handing_back_asks_again(db, client):
    from src.services import chat_summary, handover
    tap_campaign(db)
    say(db, SERVED_PIN)                                   # now asked for their education
    assert conv(db).bot_step == onboarding_bot.AWAIT_EDUCATION
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages", json={"message": "Main Kavya, bataiye"})
    assert r.status_code == 200, r.text
    c = conv(db)
    assert c.bot_paused and c.handled_by == "admin@eko.co.in"
    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    assert detail["handled_by"] == "admin@eko.co.in"
    # While a person handles it the bot stays quiet; a question waits for them.
    before = len(StubMeta.sent)
    say(db, "Kya training milegi?")
    assert len(StubMeta.sent) == before and conv(db).needs_attention

    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/handover",
                    json={"to": "bot", "disposition": "interested", "note": "Answered about training"})
    assert r.status_code == 200, r.text
    c = conv(db)
    assert not c.bot_paused and c.handled_by is None and not c.needs_attention
    # The bot asks again the question it was waiting on, after a short thank-you.
    body = StubMeta.sent[-1][2]
    assert body.startswith(bot_messages.MESSAGES["en"]["resume"]) and bot_messages.MESSAGES["en"]["ask_education"] in body
    # An old key is still understood, and comes back as today's.
    assert r.json()["disposition"]["key"] == "int_in_bot_flow" and r.json()["disposition"]["source"] == "team"
    kinds = [a["kind"] for a in client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/activity").json()]
    assert kinds == ["to_person", "disposition", "to_bot"]
    lines = [t["text"] for t in chat_summary.summarise(db, conv(db))["timeline"]]
    assert "Admin ne bot se chat le li" in lines
    assert "Admin ne chat wapas bot ko di (Interested: in the bot's questions)" in lines

    # The bot moving the chat on later makes its own outcome the current one.
    qualify(db)
    assert handover.current(conv(db))["source"] == "bot"


def test_every_chat_has_a_disposition_and_the_dashboard_counts_them(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    # Read from the bot's step: in its questions, not yet ready to proceed.
    assert client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()["disposition"]["key"] == "int_in_bot_flow"
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/disposition",
                    json={"disposition": "call_back", "note": "Call after 6 PM"})
    assert r.status_code == 200 and r.json()["label"] == "Asked to call later"
    assert client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/disposition",
                       json={"disposition": "nonsense"}).status_code == 400
    d = client.get("/api/v1/inbox/dispositions/dashboard").json()
    assert d["total"] == 1 and d["by_team"] == 1 and d["recent_count"] == 1
    assert next(g for g in d["groups"] if g["key"] == "busy_later")["count"] == 1
    busy = next(c for c in d["categories"] if c["key"] == "busy")
    assert busy["label"] == "Busy / Callback" and busy["count"] == 1
    assert d["recent"][0]["note"] == "Call after 6 PM"


def test_question_resolved_records_the_disposition(db, client):
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention",
                    json={"needed": False, "disposition": "query_answered"})
    assert r.status_code == 200, r.text
    assert conv(db).disposition == "int_more_info"


def test_the_bot_solves_what_it_knows_and_escalates_the_rest(db, client, emailed):
    tap_campaign(db)
    say(db, "CIBIL score kitna chahiye?")                  # from kiosk.eko.in: the bot answers
    assert "700" in StubMeta.sent[-1][2] and not conv(db).needs_attention
    solved = client.get("/api/v1/inbox/tickets?status=resolved").json()
    assert len(solved) == 1 and solved[0]["resolved_by_bot"] and "700" in solved[0]["bot_answer"]
    assert solved[0]["question"] == "CIBIL score kitna chahiye?"
    # Nobody was waiting on it, so it is not announced as a solved ticket.
    assert client.get("/api/v1/inbox/tickets/recently-resolved").json() == []
    assert emailed == []

    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")   # not in what it knows: to a person
    assert conv(db).needs_attention and len(emailed) == 1
    open_ = client.get("/api/v1/inbox/tickets?status=open").json()
    assert len(open_) == 1 and not open_[0]["resolved_by_bot"]


def test_the_team_emails_go_to_mansi_and_kavya():
    from src.services import auth_service, notifier
    assert "team.member@eko.co.in" in notifier.team(auth_service.BOOTSTRAP_ADMIN)


# --- The bot understands a question however it is put ---------------------------

SAME_QUESTION = {
    "job": ["Ye bank ki naukari hai?", "Kya yeh bank ki naukri hai?", "kya ye nokri hai", "Kya main bank ka employee banunga?",
            "क्या ये बैंक की नौकरी है?", "ਕੀ ਇਹ ਬੈਂਕ ਦੀ ਨੌਕਰੀ ਹੈ?", "શું આ બેંકની નોકરી છે?", "is this a bank job?"],
    "investment": ["Eko ke saath SBI CSP kholne ke liye kuch paisa lagega?", "Kuch invest krna hoga?", "kitna paisa lagana padega", "कितना निवेश करना होगा", "ਕਿੰਨਾ ਨਿਵੇਸ਼ ਕਰਨਾ ਪਵੇਗਾ", "કેટલું રોકાણ કરવું પડશે"],
    "earnings": ["Kamayi kitni hogi mahine ki?", "कितनी कमाई होगी", "ਕਿੰਨੀ ਕਮਾਈ ਹੋਵੇਗੀ", "કેટલી કમાણી થશે", "how much can I earn"],
    "documents": ["kaun se kagaz lagenge", "कौन से दस्तावेज चाहिए", "ਕਿਹੜੇ ਦਸਤਾਵੇਜ਼ ਚਾਹੀਦੇ", "aadhar card chahiye?"],
    "real": ["kya ye sach me hai", "Eko kya company hai?", "is this genuine or scam"],
    "salary": ["fix salary milegi?", "kya har mahine pakka paisa milega"],
    # The rest of kiosk.eko.in.
    "what_csp": ["CSP kya hota hai?", "सीएसपी क्या है", "Ye CSP ka kya matlab hai?", "csp ka meaning batao"],
    "setup_cost": ["setup ka kharcha kitna", "machine ke paise lagenge?"],
    "who_fits": ["banking experience chahiye?", "housewife kar sakti hai?"],
    "schemes": ["atal pension yojana kar sakte", "pmjjby kya hai"],
    "security": ["data surakshit hai?", "क्या ये सुरक्षित है"],
    "audit": ["koi check karne aayega?"],
    "ngo": ["hamari NGO kaise jude"],
    "apply_online": ["aap call kab karenge", "form kahan bharna hai"],
    "process": ["Eko ke saath me SBI ki CSP kese ban sakti hoon?", "Eko ke saath me Kiosk Operator kese ban sakti hoon?",
                "How do I become a Kiosk Operator?", "SBI CSP kaise milega", "सीएसपी कैसे बनें"],
}
NOT_IN_THE_FAQ = ["Mere ghar ka pata badalna hai, kya karna hoga?", "mera account kaise ban jayega", "Kya aap Sunday ko bhi baat karte ho?",
                  "aapka office kahan hai?", "ATM card kab tak milega sir?", "Thank you", "Namaste sar aaj ki chutti hai kya",
                  "Shivani madam contact number account list problem", "Thank you for contacting Aditya mobile store!"]


@pytest.mark.parametrize("faq_id,question", [(f, q) for f, qs in SAME_QUESTION.items() for q in qs])
def test_the_same_question_asked_another_way_finds_the_same_answer(faq_id, question):
    from src.services import eko_knowledge
    assert eko_knowledge.match(question)[:1] == [faq_id]


@pytest.mark.parametrize("question", NOT_IN_THE_FAQ)
def test_a_question_the_faq_does_not_cover_is_not_forced_onto_it(question):
    from src.services import eko_knowledge
    assert eko_knowledge.match(question) == []


def test_naukari_spelt_differently_is_answered_by_the_bot(db):
    tap_campaign(db)
    say(db, "Ye bank ki naukari hai?")       # Hinglish: answered in Hinglish (19 Nov 2026)
    assert not StubMeta.sent[-1][2].startswith("No. This is your own business.")
    assert "business" in StubMeta.sent[-1][2].lower()
    assert not conv(db).needs_attention


def test_the_site_figures_come_with_the_sites_own_warning():
    from src.services import eko_knowledge
    said = eko_knowledge.reply(eko_knowledge.match("kitni kamai hogi"), "hi", "kitni kamai hogi")
    assert "₹15,000" in said and "₹33,768" in said and "kaafi kam" in said
    assert said.startswith("Har seva aur har enrolment par commission")   # the confirmed answer first
    # The template agents still get the Creator Pack's words, without figures.
    assert "₹33,768" not in eko_knowledge.agent_section()


def test_the_team_can_teach_the_bot_a_new_way_of_asking(db, client):
    from src.services import eko_knowledge
    tap_campaign(db)
    say(db, "Isse bacchon ki school fees nikal aayegi na?")      # not recognised: to a person
    assert conv(db).needs_attention
    r = client.post("/api/v1/inbox/faq/teach", json={"faq_id": "earnings", "phone": PHONE,
                                                       "question": "Isse bacchon ki school fees nikal aayegi na?"})
    assert r.status_code == 200, r.text
    assert r.json()["answer"].startswith("Commission on every service")
    try:
        # Asked again, a little differently, the bot now answers it itself.
        assert eko_knowledge.match("isse bacchon ki school fees nikal aayegi kya") == ["earnings"]
        assert eko_knowledge.match("ghar ka pata badalna hai") == []
        listed = {a["id"]: a for a in client.get("/api/v1/inbox/faq").json()}
        assert listed["earnings"]["taught"] == ["Isse bacchon ki school fees nikal aayegi na?"]
        assert client.post("/api/v1/inbox/faq/teach", json={"faq_id": "nope", "question": "x"}).status_code == 400
    finally:
        client.request("DELETE", "/api/v1/inbox/faq/teach",
                       json={"faq_id": "earnings", "question": "Isse bacchon ki school fees nikal aayegi na?"})
    assert eko_knowledge.LEARNED == {}


def test_a_file_that_can_carry_malware_is_blocked_not_opened(db, client, emailed):
    StubMeta.media["zip1"] = (b"PK\x03\x04 not really", "application/zip")
    tap_campaign(db)
    before = len(StubMeta.sent)
    msg = inbound(db, "document", document={"id": "zip1", "mime_type": "application/x-zip-compressed", "filename": "SOA.zip"})
    m = db.get(WhatsAppMessage, msg.message_id)
    assert "malware" in m.payload["blocked"] and "stored" not in m.payload
    assert inbox.fetch_media(m).startswith("Blocked") and "stored" not in m.payload    # never downloaded
    r = client.get(f"/api/v1/inbox/media/{msg.message_id}")
    assert r.status_code == 403
    thread = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()["messages"]
    shown = next(t for t in thread if t["id"] == msg.message_id)
    assert shown["payload"]["blocked"] and "media_id" not in shown["payload"]
    c = conv(db)
    assert c.needs_attention and c.attention_reason.startswith("Unsafe file blocked: SOA.zip")
    assert len(StubMeta.sent) == before        # the bot says nothing to it
    assert len(emailed) == 1
    # A PDF is still an ordinary document.
    assert inbox.unsafe_reason({"filename": "aadhaar.pdf", "mime_type": "application/pdf"}) is None
    assert inbox.unsafe_reason({"filename": "old.zip", "stored": "data/inbox_media/1/x.zip"})   # stored before the rule


def test_the_teams_solved_test_tickets_are_left_out_not_deleted(db, client, monkeypatch):
    from src.services import campaign_insights
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention", json={"needed": False})
    assert len(client.get("/api/v1/inbox/tickets?status=resolved").json()) == 1
    # The same number turns out to be the team's own test phone.
    monkeypatch.setattr(campaign_insights, "team_phones", lambda db: {PHONE})
    assert client.get("/api/v1/inbox/tickets?status=resolved").json() == []
    assert client.get("/api/v1/inbox/tickets/recently-resolved").json() == []
    assert len(client.get("/api/v1/inbox/tickets?status=resolved&include_tests=true").json()) == 1   # still kept
    # An open ticket from a test number still shows, for testing the flow.
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    assert len(client.get("/api/v1/inbox/tickets?status=open").json()) == 1


# Questions that name the subject (CSP, SBI, Eko, kiosk) but ask different
# things, typed the many ways people type; and complaints from people already
# running a CSP, which are the team's to answer. faq null: goes to a person.
import json as _json
import pathlib as _pathlib

CONFUSING = _json.loads((_pathlib.Path(__file__).parent / "data" / "confusing_questions.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CONFUSING, ids=[c["question"][:40] for c in CONFUSING])
def test_a_confusing_question_finds_the_right_answer_or_a_person(case):
    from src.services import eko_knowledge
    got = eko_knowledge.match(case["question"])
    if case["faq"] is None:
        assert got == []
    else:
        assert got and got[0] == case["faq"]


def test_hindi_written_in_latin_letters_is_answered_in_latin_letters(db):
    tap_campaign(db, lang="hi")
    say(db, SERVED_PIN)
    say(db, "Kuch invest krna hoga?")
    body = StubMeta.sent[-1][2]
    assert body.startswith("INR 3–5 lakh") and "₹3–5 lakh (aapki location ke hisaab se) ka istemal kaise hota hai" in body
    assert not re.search(r"[\u0900-\u097F]{3,}", body)        # no Devanagari sentences left in it
    # Written in Devanagari, the bot answers in Devanagari again.
    say(db, "कितना निवेश करना होगा?")
    assert "₹3–5 लाख (आपकी लोकेशन के अनुसार) का इस्तेमाल" in StubMeta.sent[-1][2]


def test_an_inbox_limited_to_other_chats_never_shows_an_autogmap_one(db, client):
    from src.routers import inbox as inbox_router
    tap_campaign(db)                                                     # PHONE: an AutoGMap chat
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")            # with a ticket
    inbox.record_inbound(db, {"from": OTHER.lstrip("+"), "id": "wamid.other1", "type": "text",
                              "text": {"body": "ATM card kab milega?"}}, "Other team's contact")
    db.commit()

    async def not_autogmap():
        inbox_router._SCOPE.set("not_autogmap")
    app.dependency_overrides[inbox_router._bind_scope] = not_autogmap
    try:
        phones = [c["phone"] for c in client.get("/api/v1/inbox/conversations").json()]
        assert phones == [OTHER]
        assert client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").status_code == 404
        assert client.get(f"/api/v1/inbox/conversations/{OTHER.lstrip('+')}").status_code == 200
        assert client.get("/api/v1/inbox/attention-alerts").json() == []
        assert client.get("/api/v1/inbox/tickets").json() == []
        assert client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages",
                           json={"message": "hi"}).status_code == 404
    finally:
        app.dependency_overrides.pop(inbox_router._bind_scope, None)
    # Everyone else still sees both.
    assert {c["phone"] for c in client.get("/api/v1/inbox/conversations").json()} == {PHONE, OTHER}



# --- Personal guidance: ask, get answers, start when ready (2026-10-21) -------------

def _guidance(db, lang="hi"):
    tap_campaign(db, text=campaign_buttons.WEBINAR["en"], lang=lang)


def test_personal_guidance_invites_questions_instead_of_booking(db):
    _guidance(db)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body == bot_messages.MESSAGES["hi"]["guidance_open"]
    assert [b["id"] for b in buttons] == [onboarding_bot.START_INTERESTED]
    assert conv(db).bot_step == onboarding_bot.GUIDANCE_QA
    assert "available" not in body.lower() and "उपलब्ध" not in body


def test_a_guidance_question_the_faq_covers_is_answered_kindly(db, emailed):
    _guidance(db)
    say(db, "Kitna invest karna hoga?")
    body = StubMeta.sent[-1][2]
    assert body.startswith("Achha sawaal! 😊") and "5 lakh" in body
    assert body.rstrip().endswith(bot_messages.HINGLISH["guidance_more"])
    c = conv(db)
    assert c.bot_step == onboarding_bot.GUIDANCE_QA and not c.needs_attention and emailed == []


def test_a_guidance_question_it_cannot_answer_goes_to_a_person(db, emailed):
    from src.services import tickets
    _guidance(db, lang="en")
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    body = StubMeta.sent[-1][2]
    assert body.startswith(bot_messages.HINGLISH["question_ack"]) or body.startswith(bot_messages.MESSAGES["en"]["question_ack"])
    c = conv(db)
    assert c.needs_attention and c.bot_step == onboarding_bot.GUIDANCE_QA
    assert tickets.open_ticket(db, PHONE) is not None and len(emailed) == 1


@pytest.mark.parametrize("said", ["Haan main interested hoon", "mujhe judna hai", "I want to start", "मुझे शुरू करना है"])
def test_saying_they_are_interested_starts_the_application(db, said):
    _guidance(db)
    say(db, said)
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_PIN
    # In the language they said it in (19 Nov 2026): "I want to start" gets English.
    assert StubMeta.sent[-1][2] in (bot_messages.MESSAGES["hi"]["ask_pin"], bot_messages.HINGLISH["ask_pin"],
                                    bot_messages.MESSAGES["en"]["ask_pin"])


def test_tapping_interested_during_guidance_starts_the_application(db):
    _guidance(db)
    tap(db, onboarding_bot.START_INTERESTED)
    assert conv(db).bot_step == onboarding_bot.AWAIT_PIN


def test_not_interested_does_not_start_it(db):
    _guidance(db)
    say(db, "abhi interested nahi hoon")
    assert conv(db).bot_step == onboarding_bot.GUIDANCE_QA


def test_a_pin_during_guidance_begins_with_that_pin(db):
    _guidance(db)
    say(db, SERVED_PIN)
    assert conv(db).bot_step == onboarding_bot.AWAIT_EDUCATION


def test_the_guidance_button_in_a_regional_language_is_recognised(db):
    _punjabi_campaign(db)
    tap_campaign(db, text=campaign_buttons.WEBINAR["pa"], lang="pa")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["pa"]["guidance_open"]


def test_the_language_is_remembered_for_the_application(db):
    _guidance(db)
    count = len(StubMeta.sent)
    tap_campaign(db, lang=None)              # Interested on the campaign, after guidance
    assert len(StubMeta.sent) == count + 1
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["hi"]["ask_pin"]


def test_someone_left_at_the_old_availability_question_is_answered_the_new_way(db):
    _guidance(db, lang="en")
    c = conv(db)
    c.bot_step = onboarding_bot.AWAIT_AVAILABILITY
    db.commit()
    say(db, "Kitna invest karna hoga?")
    assert conv(db).bot_step == onboarding_bot.GUIDANCE_QA
    assert "5 lakh" in StubMeta.sent[-1][2]


def test_every_language_has_the_guidance_messages():
    for lang, msgs in bot_messages.MESSAGES.items():
        assert msgs["guidance_open"] and msgs["guidance_more"] and msgs["guidance_intro"], lang



# --- The dispositions sheet, and nudges standing in for calls (2026-10-21) ----

from src.services import dispositions as dz, followups, nudge_messages, reply_language  # noqa: E402


def _followups(db):
    from src.models.inbox import FollowUp
    return db.query(FollowUp).filter(FollowUp.phone == PHONE).order_by(FollowUp.created_at, FollowUp.due_at).all()


def _a_day_ago(db):
    """Move the chat's messages back two days, as if the nudge had been sent a day ago after them."""
    from datetime import timedelta
    for m in db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == PHONE).all():
        m.created_at = inbox.aware(m.created_at) - timedelta(days=2)
    db.commit()


def _record(client, key, **extra):
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/disposition", json={"disposition": key, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_sheet_has_its_eleven_categories_and_every_sub_category():
    sheet = [c for c in dz.CATEGORIES if c.key != "other"]
    assert [c.label for c in sheet] == [
        "Interested", "Not Interested", "Rejected", "Busy / Callback", "RNR", "Unreachable", "Invalid Lead",
        "Duplicate / Existing", "Not Decision Maker", "Hold / Future Prospect", "Language Barrier"]
    labels = {s.label for c in sheet for s in c.subs}
    for wanted in ("Physical visit required", "More information required", "Callback requested",
                   "Documents pending", "Investment issue", "Applied by mistake", "No requirement",
                   "Not interested currently", "Low credit score", "Eligibility criteria not met",
                   "Busy", "Asked to call later", "Call at specific time", "No answer", "Ringing but not picked",
                   "Switched off", "Out of coverage", "Number not reachable",
                   "Person denied applying", "Incorrect customer details", "Duplicate lead", "Already in process",
                   "Existing customer / existing CSP", "Person contacted is not applicant",
                   "Decision maker not available", "Interested later", "Financial constraint currently",
                   "Wants to proceed after certain date", "Cannot communicate due to language mismatch"):
        assert wanted in labels, wanted
    # Off the list in the user's sheet of 23 Oct 2026; the hand-over is the bot's alone.
    assert not {"Wrong number", "Invalid number", "Replacement not available in current AO"} & labels
    picks = {o["key"] for o in dz.options()}
    assert "int_visit" not in picks and "int_not_sbi" in picks
    assert dz.normalise("inv_wrong_number") == "inv_incorrect" and dz.normalise("hold_no_replacement") == "hold_financial"
    # Every older key still means something.
    assert all(dz.normalise(k) in dz.SUBS for k in dz.LEGACY)


def test_every_nudge_is_written_in_every_language_without_blanks():
    for purpose in nudge_messages.PURPOSES:
        for v in nudge_messages.VARIANTS:
            text = nudge_messages.TEXT[purpose].get(v)
            assert text, (purpose, v)
            assert "{{" not in text and "Eko" in text
    # Every message step of every disposition has its nudge (a task is for a person).
    assert {st.purpose for s in dz.SUBS.values() for st in s.steps
            if st.wants not in (dz.API, dz.TASK, dz.ESCALATE)} <= set(nudge_messages.PURPOSES)


@pytest.mark.parametrize("text,chat,expected", [
    ("મને વધુ માહિતી જોઈએ છે", "en", ("gu", False)),
    ("ਮੈਨੂੰ ਹੋਰ ਜਾਣਕਾਰੀ ਚਾਹੀਦੀ ਹੈ", "en", ("pa", False)),
    ("मुझे और जानकारी चाहिए", "en", ("hi", False)),
    ("मला अधिक माहिती हवी आहे", "mr", ("mr", False)),
    # Each language mixed with English (the user, 2026-11-05).
    ("mare documents ready che", "hi", ("gu", False)),
    ("mere documents ready hai", "gu", ("hi", True)),
    ("maze documents ready aahet", "hi", ("mr", False)),
    ("bahut maze aaye yaar", "hi", ("hi", True)),
    ("Mujhe aur jankari chahiye bhai", "en", ("hi", True)),
    ("Please call me in the evening", "hi", ("en", False)),
    ("ok", "hi", None),
    # Other languages typed in Latin letters, mixed with English (5 Nov 2026): their own language.
    ("Mare potano business 6 aena mate Kai batao", "gu", ("gu", False)),
    ("Commission ketlu malse?", "en", ("gu", False)),
    ("Mala kiti paise lagtil sanga", "hi", ("mr", False)),
    ("Mainu kinne paise lagne aa, dasso", "hi", ("pa", False)),
    ("Ami koto taka lagbe janate chai", "en", ("bn", False)),
    # English's own words make it English; borrowed ones ("details", "business") do not.
    ("Please send me the details", "gu", ("en", False)),
    ("Business details batao", "gu", ("gu", False)),
    ("Investment details", "en", ("en", False)),
])
def test_the_language_of_a_reply_is_read_from_its_letters(text, chat, expected):
    assert reply_language.of_text(text, chat) == expected


@pytest.mark.parametrize("asked", ["Commission ketlu malse?", "Commission kiti milel?", "Commission kinna milu?",
                                   "Commission koto pabo?"])
def test_a_question_typed_in_another_language_and_english_is_understood(asked):
    from src.services import eko_knowledge
    assert eko_knowledge.match(asked) == eko_knowledge.match("Commission kitna milega?") == ["earnings"]


def test_the_cost_asked_in_gujarati_or_marathi_latin_letters_is_the_investment_question():
    from src.services import eko_knowledge
    assert eko_knowledge.match("CSP kholva mate ketla paisa lagse") == ["investment"]
    assert eko_knowledge.match("CSP sathi kiti paise lagtil") == ["investment"]


def test_a_nudge_goes_in_the_language_of_their_last_message(db, client):
    tap_campaign(db, lang="en")
    # "Call me later, I am busy now": the bot records it itself, and answers in Gujarati.
    say(db, "મને પછી ફોન કરજો, અત્યારે હું વ્યસ્ત છું")
    assert conv(db).disposition == "busy_later" and conv(db).disposition_by == "bot"
    assert StubMeta.sent[-1][2] == nudge_messages.text("callback_confirm", "gu")
    callback = [f for f in _followups(db) if f.purpose == "callback_due"][0]
    assert callback.status == "scheduled" and callback.wants == dz.CALL


def test_a_disposition_count_opens_the_leads_behind_it(db, client):
    # 5 Nov 2026: a card on the Dispositions tab lists its candidates, with what the team needs to act.
    tap_campaign(db)
    _record(client, "busy_later", note="Busy in the shop")
    for key in ("busy", "busy_later"):
        r = client.get(f"/api/v1/inbox/dispositions/{key}/leads")
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["count"] == 1 and out["group"] == "follow_up"
        lead = out["leads"][0]
        assert lead["phone"] == PHONE and lead["disposition"] == "Asked to call later"
        assert lead["next"]["text"] and lead["next"]["owner"]
        assert {"category", "district", "state", "pincode", "branch", "campaign"} <= set(lead)
    assert client.get("/api/v1/inbox/dispositions/rnr/leads").json()["count"] == 0
    assert client.get("/api/v1/inbox/dispositions/nonsense/leads").status_code == 404


def test_gujarati_in_latin_letters_gets_the_gujarati_nudge(db, client):
    # 4 Nov 2026: chose Gujarati, wrote Gujarati in Latin letters with English, and the nudge went in English.
    tap_campaign(db, lang="gu")
    say(db, "Mare potano business 6 aena mate Kai batao")
    _record(client, "ni_currently")
    assert StubMeta.sent[-1][2] == nudge_messages.text("closing_later", "gu")


def test_hindi_in_latin_letters_gets_the_hinglish_nudge(db, client):
    tap_campaign(db, lang="hi")
    say(db, "Abhi paisa nahi hai mere paas")
    _record(client, "ni_investment")
    assert StubMeta.sent[-1][2] == nudge_messages.text("lower_investment", nudge_messages.HINGLISH)


def test_a_callback_at_a_set_time_is_due_then(db, client):
    from datetime import timedelta
    tap_campaign(db)
    when = inbox.now() + timedelta(hours=3)
    _record(client, "busy_at_time", at=when.isoformat())
    due = [f for f in _followups(db) if f.purpose == "callback_due"][0]
    assert abs((inbox.aware(due.due_at) - when).total_seconds()) < 2


def test_calls_the_sheet_asks_for_go_as_nudges_until_calling_is_on(db, client):
    tap_campaign(db)
    say(db, "I have a few questions about the setup")
    _record(client, "int_more_info")
    f = _followups(db)[0]
    assert f.wants == "whatsapp_call" and f.channel == "whatsapp_nudge" and f.status == "sent"
    assert "WhatsApp call: WhatsApp calling is not switched on yet" in f.note


def test_no_answer_in_a_day_is_rnr_and_tried_again_the_next_day(db, client):
    from datetime import timedelta
    tap_campaign(db)
    say(db, "I have a few questions about the setup")
    _record(client, "int_more_info")
    _a_day_ago(db)
    f = _followups(db)[0]
    f.sent_at = inbox.now() - timedelta(hours=25)
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert conv(db).disposition == "rnr_no_answer" and conv(db).disposition_by == "bot"
    retry = [x for x in _followups(db) if x.purpose == "missed_you"][0]
    assert retry.attempt == 2 and retry.status == "scheduled"
    assert inbox.aware(retry.due_at) > inbox.now()


def test_a_reply_answers_it_and_cancels_the_next_day_retry(db, client):
    tap_campaign(db)
    _record(client, "rnr_no_answer")
    retry = _followups(db)[0]
    assert retry.status == "scheduled"
    # Meta stamps messages to the second; the reply comes a while after.
    from datetime import timedelta
    retry.created_at = inbox.now() - timedelta(minutes=5)
    db.commit()
    say(db, "Sorry, I missed your message")
    followups.tick(db)
    db.expire_all()
    assert _followups(db)[0].status == "cancelled"


def test_an_undelivered_nudge_is_unreachable_and_tried_again(db, client):
    tap_campaign(db)
    StubMeta.ok = False
    _record(client, "int_more_info")
    db.expire_all()
    assert conv(db).disposition == "unr_not_reachable"
    assert any(x.purpose == "missed_you" and x.attempt == 2 for x in _followups(db))


def test_retries_stop_after_three_attempts(db, client):
    from datetime import timedelta
    tap_campaign(db)
    say(db, "I have a few questions about the setup")
    _record(client, "int_more_info")
    _a_day_ago(db)
    f = _followups(db)[0]
    f.attempt, f.sent_at = followups.MAX_ATTEMPTS, inbox.now() - timedelta(hours=25)
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert conv(db).disposition == "int_more_info"            # not chased again
    assert "Stopped after 3 attempts" in _followups(db)[0].note


def test_outside_the_window_it_waits_for_an_approved_template_then_sends_it(db, client):
    from datetime import timedelta
    from src.models.whatsapp import WhatsAppTemplate
    tap_campaign(db)
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(days=2)
    db.commit()
    _record(client, "hold_later", at=(inbox.now() - timedelta(days=1)).isoformat())   # due already
    followups.tick(db)
    f = [x for x in _followups(db) if x.purpose == "checking_in"][0]
    assert f.status == "waiting" and "not approved" in f.note
    db.add(WhatsAppTemplate(template_id=uuid.uuid4().hex, name="nudge_checking_in_en", status="APPROVED",
                            meta_template_name="eko_nudge_checking_in", language_code="en", body="x", origin="nudge"))
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert [x for x in _followups(db) if x.purpose == "checking_in"][0].status == "sent"
    assert StubMeta.sent[-1][:3] == ("template", PHONE, "eko_nudge_checking_in")


def test_a_closing_disposition_cancels_everything_pending(db, client):
    tap_campaign(db)
    _record(client, "lang_barrier")
    _record(client, "inv_wrong_number")
    assert not any(f.status in ("scheduled", "waiting") for f in _followups(db))


def test_nudge_templates_are_listed_for_review_and_kept_out_of_campaigns(db, client):
    from src.models.whatsapp import WhatsAppTemplate
    listed = [p for p in client.get("/api/v1/inbox/dispositions/nudge-templates").json() if not p["utility_v2"]]
    assert len(listed) == len(nudge_messages.PURPOSES)
    assert all(len(p["variants"]) == 12 and all(v["status"] == "NOT_SUBMITTED" for v in p["variants"]) for p in listed)
    assert {v["meta_name"] for v in listed[0]["variants"]} == {"eko_nudge_more_info", "eko_nudge_more_info_hinglish"}
    db.add(WhatsAppTemplate(template_id=uuid.uuid4().hex, name="nudge_missed_you_en", status="APPROVED",
                            meta_template_name="eko_nudge_missed_you", language_code="en", body="x", origin="nudge"))
    db.commit()
    assert all(t["name"] != "nudge_missed_you_en" for t in client.get("/api/v1/whatsapp/templates").json())



def test_the_interested_journey_sets_nothing_in_motion(db):
    # Tapping Interested and answering the bot records no disposition and plans no follow-up:
    # only a person recording one does.
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    assert conv(db).disposition is None and _followups(db) == []
    from src.services import handover
    assert handover.current(conv(db))["key"] == "int_in_bot_flow"



# --- Where AutoGMap's part ends, and every lead's journey (2026-10-21) --------

def _upload(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    c = conv(db)
    assert client.post(f"/onboard/{c.upload_token}/submit").status_code in (200, 400)
    c.documents_submitted_at = c.documents_submitted_at or inbox.now()
    c.bot_step = onboarding_bot.SUBMITTED
    db.commit()


def test_ready_to_proceed_and_cat_1_are_eko_acquisitions_not_ours():
    labels = {s.label for s in dz.SUBS.values()}
    assert "Ready to proceed" not in labels and not any(s.stage == "CAT 1" for s in dz.SUBS.values())
    assert "BM not agree" not in labels
    for gone in ("next_steps", "visit_planned", "other_bank"):
        assert gone not in nudge_messages.PURPOSES


def test_physical_visit_required_hands_over_and_sets_nothing_in_motion(db, client):
    tap_campaign(db)
    _record(client, "int_docs_pending")
    assert any(f.status == "scheduled" for f in _followups(db))
    _record(client, "int_visit")
    # Nothing goes to the person any more; the lead is queued for Eko Acquisition's API.
    assert not any(f.status in ("scheduled", "waiting") and f.wants != dz.API for f in _followups(db))
    assert not any(f.wants == dz.TASK for f in _followups(db))
    to_them = [f for f in _followups(db) if f.wants == dz.API]
    assert len(to_them) == 1 and to_them[0].status == "waiting" and "not set up yet" in to_them[0].note
    d = client.get("/api/v1/inbox/dispositions/dashboard").json()
    assert d["handed_over"] == 1 and "cat1" not in d


def test_uploading_documents_ends_our_part_and_stops_reminders(db, client):
    tap_campaign(db)
    _record(client, "int_docs_pending")                    # a reminder due in 2 days
    c = conv(db)
    c.documents_submitted_at = inbox.now()
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert all(f.status != "scheduled" for f in _followups(db))
    from src.services import handover
    assert handover.current(conv(db))["key"] == "int_visit"


def test_a_leads_journey_has_each_step_with_its_date_and_our_action(db, client):
    from src.services import lead_journey
    _upload(db, client)
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    stages = [s for s in j["steps"] if s["kind"] == "stage"]
    keys = [s["key"] for s in stages]
    for k in ("interested", "pin", "education", "investment", "docs_ready", "uploaded", "handed_over"):
        assert k in keys, (k, keys)
    assert keys.index("interested") < keys.index("pin") < keys.index("investment") < keys.index("handed_over")
    pin = next(s for s in stages if s["key"] == "pin")
    assert pin["at"] and pin["action"] == "Asked about their education" and pin["action_at"]
    last = stages[-1]
    assert last["key"] == "handed_over" and last["by"] == "Eko Acquisition"
    assert "Assign to DC, schedule visit, DC will give report to Eko" in last["action"]
    assert j["outcome"] == "handed_over" and j["furthest"] == lead_journey.FUNNEL.index("handed_over")


def test_the_journey_shows_negative_turns_and_team_actions(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")                                    # cannot invest
    _record(client, "ni_investment", note="Asked about EMI")
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    whats = [s["what"] for s in j["steps"] if s["what"]]
    assert "Cannot invest right now" in whats
    # The bot records "Investment issue" itself; the team's own record follows it.
    rec = [s for s in j["steps"] if s["key"] == "disposition:ni_investment"][-1]
    assert rec["detail"] == "Asked about EMI" and rec["by"] == "admin@eko.co.in"
    assert any(s["key"] == "nudge" and "lower-investment" in s["action"] for s in j["steps"])
    assert j["outcome"] == "closed"


def test_the_journeys_list_has_every_lead_that_did_something(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    rows = client.get("/api/v1/inbox/dispositions/journeys").json()
    assert [r["phone"] for r in rows] == [PHONE]
    assert rows[0]["furthest"] >= 3 and rows[0]["outcome"] == "in_progress"


def test_bot_messages_are_recognised_in_every_language():
    from src.services import lead_journey
    for lang, msgs in bot_messages.MESSAGES.items():
        assert lead_journey.classify(msgs["ask_education"]) == "ask_education", lang
        assert lead_journey.classify(msgs["nudge"] + "\n\n" + msgs["ask_pin"]) == "nudge", lang
    assert lead_journey.classify(bot_messages.HINGLISH["ask_pin"]) == "ask_pin"
    assert lead_journey.classify("Training is given free by Eko.") is None


def test_steps_planned_before_the_handover_rules_are_cancelled(db):
    from src.models.inbox import FollowUp
    tap_campaign(db)
    db.add(FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, disposition="int_visit", purpose="visit_planned",
                    owner="dc", wants=dz.TASK, due_at=inbox.now(), status="scheduled", created_by="x", task="Visit"))
    db.add(FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, disposition="int_ready", purpose="next_steps",
                    owner="bot", wants=dz.NUDGE, due_at=inbox.now(), status="waiting", created_by="x"))
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert {f.status for f in _followups(db)} == {"cancelled"}



# --- Who hears about a disposition, and the hand-over to Eko Acquisition ------

@pytest.fixture
def team_mail(monkeypatch):
    """The team emails, sent at once rather than on a thread."""
    sent = []

    class Now:
        def __init__(self, target, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(followups.threading, "Thread", Now)
    monkeypatch.setattr(followups, "_email_team", lambda subject, body: sent.append((subject, body)))
    return sent


def test_only_dispositions_the_sheet_gives_a_person_email_the_team():
    human = {k for k, s in dz.SUBS.items() if dz.needs_team(s)}
    # The sheet's "Ticket + email" column (the user's sheet, 2026-10-23).
    # int_esaf (11 Nov 2026, not in the sheet): the team calls to register them for ESAF;
    # int_sbi (18 Nov 2026), its counterpart: the team confirms the investment for SBI.
    # int_hdfc (30 Dec 2026, the owner's decision): the team calls about HDFC Bank's CSP.
    assert human == {"int_more_info", "rej_credit", "rej_eligibility", "inv_denied",
                     "ndm_not_applicant", "ndm_unavailable", "hold_later", "hold_financial", "hold_after_date",
                     "int_esaf", "int_sbi", "int_hdfc", "int_dc_visit"}


def test_a_disposition_for_a_person_raises_a_ticket_and_emails_the_team(db, client, team_mail):
    from src.services import tickets
    tap_campaign(db)
    say(db, SERVED_PIN)
    _record(client, "rej_credit", note="CIBIL 580")
    assert conv(db).needs_attention and tickets.open_ticket(db, PHONE) is not None
    [(subject, body)] = team_mail
    assert "Low credit score" in subject
    assert "Connect for BT/other proposal" in body and "CIBIL 580" in body and "Journey so far:" in body


def test_a_disposition_for_the_bot_emails_nobody(db, client, team_mail):
    tap_campaign(db)
    _record(client, "busy_busy")
    _record(client, "lang_barrier")
    assert team_mail == [] and not conv(db).needs_attention


def test_uploaded_documents_go_to_eko_acquisitions_api(db, client, monkeypatch):
    from src.services import acquisition_handover
    posted = []

    class Resp:
        status_code, text = 201, "created"

    import requests
    monkeypatch.setattr(requests, "post", lambda url, json=None, headers=None, timeout=None: posted.append((url, json, headers)) or Resp())
    tap_campaign(db)
    c = conv(db)
    onboarding_bot.documents_submitted(db, c)
    db.commit()
    f = [x for x in _followups(db) if x.wants == dz.API][0]
    assert f.status == "scheduled"
    followups.tick(db)
    assert f.status == "waiting" and "not set up yet" in f.note and posted == []
    monkeypatch.setenv("EKO_ACQUISITION_API_URL", "https://acquisition.example/leads")
    monkeypatch.setenv("EKO_ACQUISITION_API_KEY", "secret")
    followups.tick(db)
    db.expire_all()
    assert [x for x in _followups(db) if x.wants == dz.API][0].status == "sent"
    url, body, headers = posted[0]
    assert url == "https://acquisition.example/leads" and headers["Authorization"] == "Bearer secret"
    assert body["phone"] == PHONE and body["requested_action"].startswith("Assign to DC")
    assert any(s["stage"] == "handed_over" for s in body["journey"])
    assert acquisition_handover.configured()


def test_resolving_with_a_persons_disposition_emails_but_opens_no_new_ticket(db, client, team_mail):
    from src.services import tickets
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")          # a ticket for the team
    team_mail.clear()
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/attention",
                    json={"needed": False, "disposition": "hold_later"})
    assert r.status_code == 200, r.text
    assert not conv(db).needs_attention and tickets.open_ticket(db, PHONE) is None
    assert len(team_mail) == 1 and "Interested later" in team_mail[0][0]


def test_the_journeys_are_stored_for_sql(db, client):
    from src.models.inbox import LeadJourney, LeadJourneyStep
    from src.services import lead_journey_store
    _upload(db, client)
    try:
        assert lead_journey_store.sync_all(db) == 1
        row = db.get(LeadJourney, PHONE)
        assert row.outcome == "handed_over" and row.furthest_stage == "handed_over"
        assert row.interested_at and row.pin_at and row.uploaded_at and row.handed_over_at
        steps = db.query(LeadJourneyStep).filter(LeadJourneyStep.phone == PHONE).order_by(LeadJourneyStep.seq).all()
        assert len(steps) == row.steps_count and "handed_over" in {x.key for x in steps}
        # Refreshing again replaces the steps rather than adding to them.
        lead_journey_store.sync_all(db)
        assert db.query(LeadJourneyStep).filter(LeadJourneyStep.phone == PHONE).count() == row.steps_count
    finally:
        db.query(LeadJourneyStep).delete()
        db.query(LeadJourney).delete()
        db.commit()


def test_submit_all_sends_every_nudge_only_when_pressed(db, client, monkeypatch):
    from src.services import nudge_templates
    sent = []
    monkeypatch.setattr(nudge_templates, "submit", lambda db, purpose, by: sent.append((purpose, by)) or [])
    r = client.post("/api/v1/inbox/dispositions/nudge-templates/submit-all")
    assert r.status_code == 200
    assert [p for p, _ in sent] == list(nudge_messages.PURPOSES) + [p + "_v2" for p in nudge_messages.UTILITY_TEXT]
    assert {b for _, b in sent} == {"admin@eko.co.in"}


def test_a_nudge_meta_filed_as_marketing_goes_in_as_marketing_in_every_language(db, monkeypatch):
    from src.services import nudge_templates, whatsapp_service
    asked = []

    def fake_submit(self, template, category="MARKETING"):
        asked.append(category)
        if category == "UTILITY" and len(asked) > 1:
            return {"status": "failed", "error": "Template category doesn't match: The category UTILITY doesn't match "
                                                 "the one that's already associated with this template, MARKETING."}
        template.status = "PENDING"
        template.category = category
        return {"status": "success"}

    monkeypatch.setattr(whatsapp_service.WhatsAppTemplateSubmissionService, "submit", fake_submit)
    out = nudge_templates.submit(db, "more_info", "admin@eko.co.in")
    assert all(r["status"] == "PENDING" and not r.get("error") for r in out)
    assert asked[:3] == ["UTILITY", "UTILITY", "MARKETING"]


@pytest.mark.parametrize("typed,step", [
    ("13", "AWAIT_INVEST"), ("12 th", "AWAIT_INVEST"), ("ધોરણ ૧૨", "AWAIT_INVEST"), ("BCom", "AWAIT_INVEST"),
    ("बारहवीं पास", "AWAIT_INVEST"), ("10th pass", "NOT_ELIGIBLE"), ("I am interested", "AWAIT_EDUCATION"),
])
def test_an_education_typed_in_their_own_words_moves_on(db, typed, step):
    tap_campaign(db, lang="gu")
    say(db, SERVED_PIN)
    say(db, typed)
    assert conv(db).bot_step == step


def test_cannot_invest_offers_the_lower_investment_option_and_tells_the_team(db, client, team_mail):
    from src.services import tickets
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")
    c = conv(db)
    assert c.bot_step == onboarding_bot.ESAF_OFFERED
    body = StubMeta.sent[-1][2]
    # Since 11 Nov 2026 the lower-investment option is ESAF's banking agent, offered at once.
    assert body == bot_messages.MESSAGES["en"]["esaf_offer"] and "ESAF Small Finance Bank" in body
    assert [b["id"] for b in StubMeta.sent[-1][3]] == ["esaf:yes", "esaf:no"]
    # Recorded as the sheet's "Investment issue": the bot first (no ticket or email since the
    # user's sheet of 23 Oct), and the reply counts as the nudge, so nothing more is sent now.
    assert c.disposition == "ni_investment" and tickets.open_ticket(db, PHONE) is None and team_mail == []
    nudge = [f for f in _followups(db) if f.purpose == "lower_investment"]
    assert len(nudge) == 1 and nudge[0].status == "sent" and nudge[0].note == "Said in the bot's reply"
    assert StubMeta.sent[-1][2] == body


# --- Open action items on a lead, and the missing-step alert (2026-10-22) -----

def test_a_leads_open_action_items_list_everything_still_to_do(db, client):
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")       # a question for the team
    _record(client, "lang_barrier")                                # a nudge now and a task for the team
    _record(client, "hold_later", at=(inbox.now() + __import__("datetime").timedelta(days=5)).isoformat())
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    kinds = {o["kind"] for o in j["open"]}
    assert {"ticket", "task", "nudge"} <= kinds
    assert any("check back" in o["text"] for o in j["open"] if o["kind"] == "nudge")
    row = client.get("/api/v1/inbox/dispositions/journeys").json()[0]
    assert len(row["open"]) == len(j["open"])


def _recipient(db):
    return db.query(WhatsAppCampaignRecipient).filter(WhatsAppCampaignRecipient.phone == PHONE).one()


def test_a_reply_to_a_campaign_never_sent_is_flagged(db, client):
    tap_campaign(db)
    checks = {f["check"] for f in client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"]}
    assert "replied_not_sent" in checks
    r = _recipient(db)
    r.sent_at = inbox.now()
    db.commit()
    checks = {f["check"] for f in client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"]}
    assert "replied_not_sent" not in checks


def test_read_with_no_delivered_update_is_flagged(db, client):
    r = _recipient(db)
    r.sent_at, r.read_at = inbox.now(), inbox.now()
    db.commit()
    out = client.get("/api/v1/inbox/journeys/missing-steps").json()
    assert [f["check"] for f in out["flags"]] == ["read_not_delivered"] and out["leads"] == 1


def test_documents_without_the_answers_or_the_hand_over_are_flagged(db, client):
    tap_campaign(db)
    _recipient(db).sent_at = inbox.now()
    c = conv(db)
    c.documents_submitted_at = inbox.now()
    db.commit()
    flags = {f["check"]: f for f in client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"]}
    assert "docs_without_answers" in flags and "PIN code" in flags["docs_without_answers"]["detail"]
    assert "handover_not_queued" in flags


def test_a_journey_that_went_by_the_book_has_no_flags(db, client):
    _recipient(db).sent_at = inbox.now()
    db.commit()
    _upload(db, client)
    c = conv(db)
    from src.services import followups
    followups.hand_over(db, c)
    db.commit()
    assert client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"] == []


def _checks(client):
    return {f["check"]: f for f in client.get("/api/v1/inbox/journeys/missing-actions").json()["flags"]}


def test_the_missing_step_alert_keeps_to_its_record_checks(db, client):
    from datetime import timedelta
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(days=4)               # also a missing disposition
    db.commit()
    steps = client.get("/api/v1/inbox/journeys/missing-steps").json()
    assert {f["group"] for f in steps["flags"]} == {"record"} and "replied_not_sent" in {f["check"] for f in steps["flags"]}
    actions = client.get("/api/v1/inbox/journeys/missing-actions").json()
    assert {f["group"] for f in actions["flags"]} <= {"disposition", "action"}
    assert "quiet_no_outcome" in {f["check"] for f in actions["flags"]}


def test_the_teams_own_test_numbers_are_left_out_of_the_alerts(db, client, monkeypatch):
    """Deepanshu's and Mansi's test chats showed as missing steps (the user, 2026-11-05)."""
    from datetime import timedelta
    from src.services import tickets
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(days=4)
    db.commit()
    assert client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"]
    monkeypatch.setattr(tickets, "_test_phones", lambda db: {inbox.normalize_phone(PHONE)})
    assert client.get("/api/v1/inbox/journeys/missing-steps").json()["flags"] == []
    assert client.get("/api/v1/inbox/journeys/missing-actions").json()["flags"] == []


def test_a_chat_the_team_handled_without_recording_an_outcome_is_flagged(db, client):
    from datetime import timedelta
    tap_campaign(db)
    _recipient(db).sent_at = inbox.now()
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="OUT", kind="text", body="Hello",
                           status="SENT", sent_by="team.member@eko.co.in", created_at=inbox.now() - timedelta(hours=3)))
    db.commit()
    flagged = _checks(client)["no_outcome_after_team"]
    assert flagged["group"] == "disposition"
    _record(client, "int_more_info")
    assert "no_outcome_after_team" not in _checks(client)


def test_a_lead_gone_quiet_in_the_bots_questions_without_an_outcome_is_flagged(db, client):
    from datetime import timedelta
    tap_campaign(db)
    say(db, SERVED_PIN)
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(days=4)
    db.commit()
    assert "quiet_no_outcome" in _checks(client)
    _record(client, "rnr_no_answer")
    assert "quiet_no_outcome" not in _checks(client)


def test_overdue_and_missing_action_items_are_flagged(db, client):
    from datetime import timedelta
    from src.models.inbox import FollowUp
    tap_campaign(db)
    _record(client, "lang_barrier")                       # a task for the team, and a nudge
    for f in _followups(db):
        f.created_at = inbox.now() - timedelta(days=3)
        if f.wants != dz.TASK:
            f.status, f.due_at = "scheduled", inbox.now() - timedelta(hours=2)
    db.commit()
    checks = _checks(client)
    assert {"task_overdue", "nudge_overdue"} <= set(checks) and checks["task_overdue"]["group"] == "action"
    # A disposition whose action item was never set up (e.g. recorded before follow-ups existed).
    db.query(FollowUp).delete()
    db.commit()
    assert "action_not_set_up" in _checks(client)


def test_a_question_left_for_more_than_a_day_is_flagged(db, client):
    from datetime import timedelta
    tap_campaign(db)
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    t = db.query(AttentionTicket).filter(AttentionTicket.phone == PHONE).one()
    t.raised_at = inbox.now() - timedelta(days=2)
    db.commit()
    assert "ticket_overdue" in _checks(client)


def test_each_disposition_shows_its_action_items_done_planned_and_missed_with_owners(db, client, team_mail):
    from datetime import timedelta
    tap_campaign(db)
    say(db, "Abhi paisa nahi hai mere paas")
    _record(client, "busy_at_time", at=(inbox.now() + timedelta(hours=3)).isoformat())   # confirm now, call back later
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    now_block = j["dispositions"][0]
    assert now_block["current"] and now_block["label"] == "Call at specific time" and now_block["sheet_owner"] == "Bot"
    by_status = {i["status"]: i for i in now_block["items"]}
    assert by_status["done"]["owner_label"] == "Bot" and "confirm" in by_status["done"]["text"]
    assert by_status["planned"]["text"].startswith("WhatsApp message to get back")
    # A human-owned disposition: the team is told; an overdue nudge counts as missed.
    _record(client, "hold_financial", at=(inbox.now() - timedelta(days=2)).isoformat())
    for f in _followups(db):
        if f.purpose == "checking_in":
            f.status = "scheduled"
    db.commit()
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    block = j["dispositions"][0]
    assert block["label"] == "Financial constraint currently" and block["sheet_owner"] == "Bot"
    statuses = {(i["owner"], i["status"]) for i in block["items"]}
    assert ("human", "done") in statuses and ("bot", "missed") in statuses
    team = next(i for i in block["items"] if i["owner"] == "human")
    assert team["owner_label"].startswith("Team: ") and "Team Member" in team["owner_label"]
    assert j["dispositions"][1]["label"] == "Call at specific time" and not j["dispositions"][1]["current"]
    row = client.get("/api/v1/inbox/dispositions/journeys").json()[0]
    assert row["actions"]["missed"] >= 1 and row["actions"]["done"] >= 2


def test_a_lead_nobody_has_recorded_shows_the_bots_disposition_and_what_it_did(db, client):
    tap_campaign(db)
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    [only] = j["dispositions"]
    assert only["recorded_by"] == "Bot" and only["label"] == "Interested: in the bot's questions" and only["current"]
    assert any(i["owner_label"] == "Bot" and i["status"] == "done" for i in only["items"])


def test_the_bots_dispositions_come_before_the_teams_with_their_actions(db, client):
    # Arshad's case: through the bot to the upload link, then the team records "Other: trust issue".
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    _record(client, "other", note="Trust issue")
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    labels = [b["label"] for b in j["dispositions"]]
    assert labels == ["Other", "Documents pending", "Interested: in the bot's questions"]
    now, docs, interested = j["dispositions"]
    assert now["current"] and now["recorded_by"] == "Admin" and now["note"] == "Trust issue"
    assert docs["recorded_by"] == "Bot" and any("upload link" in i["text"] for i in docs["items"])
    texts = " | ".join(i["text"] for i in interested["items"])
    assert "Asked for their PIN code" in texts and "Asked about their education" in texts



def test_kavya_is_emailed_only_when_a_chat_goes_to_a_person(monkeypatch):
    # Escalations and a person's action go to the admin and Kavya; the news that
    # someone tapped Interested or asked for guidance, to the admin alone.
    from src.services import notifier
    sent = []
    monkeypatch.setattr(notifier, "_send", lambda to, subject, body: sent.append((subject, to)) or True)
    monkeypatch.setattr(notifier, "NOTIFY_ALSO", "team.member@eko.co.in")
    notifier.notify_button_click("mansi@eko.co.in", {"name": "Ravi", "phone": "+919000000001", "button_text": "Interested"})
    notifier.notify_webinar("mansi@eko.co.in", {"name": "Ravi", "phone": "+919000000001", "answer": "yes"})
    notifier.notify_attention("mansi@eko.co.in", {"person": {"name": "Ravi", "phone": "+919000000001"},
                                                  "attention": {"reason": "asked a question"}}, "text", "url")
    notifier.notify_team("mansi@eko.co.in", "AutoGMap: Investment issue — Ravi", "body")
    to = [t for _, t in sent]
    assert to[:2] == ["mansi@eko.co.in"] * 2
    assert all("team.member@eko.co.in" in t for t in to[2:]) and len(to) == 4


def test_a_trust_concern_is_answered_with_the_website_and_goes_to_a_person_to_call(db, emailed):
    from src.services import tickets
    tap_campaign(db, lang="gu")
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")                                      # at the last step: the upload link
    say(db, "Na . મને તમારા પર વિશ્ર્વાસ નથી.  તમે કોઈ  frod hy to")
    body = StubMeta.sent[-1][2]
    assert "Eko Bharat Ventures" in body
    assert ("અમારી વિશ્વસનીયતા ચકાસવા માટે તમે અમારી વેબસાઇટની મુલાકાત લઈ શકો છો: "
            "https://kiosk.eko.in/?utm_source=DISHA&utm_medium=whatsapp&utm_campaign=Delhi%20CSP") in body
    assert "તમે +91 7291988625 પર અમારો સીધો સંપર્ક પણ કરી શકો છો (કૉલ/WhatsApp)." in body
    c = conv(db)
    # Recorded as "Trust concern" (Interested). The team is not told yet: the ticket and the
    # email go two hours on, an hour after the bot's reminder (the user, 2026-10-23).
    from datetime import timedelta
    from src.services import dispositions as dz, followups, lead_journey
    assert c.disposition == "int_trust" and c.disposition_by == "bot" and dz.category_of("int_trust").key == "interested"
    assert not c.needs_attention and tickets.open_ticket(db, PHONE) is None and emailed == []
    esc = [f for f in _followups(db) if f.wants == dz.ESCALATE][0]
    assert abs((inbox.aware(esc.due_at) - inbox.now()) - timedelta(hours=2)) < timedelta(minutes=1)
    followups.tick(db, inbox.now() + timedelta(hours=1))
    assert emailed == []
    followups.tick(db, inbox.now() + timedelta(hours=2, minutes=5))
    c = conv(db)
    assert c.needs_attention and c.attention_reason.startswith("Call this lead: trust concern")
    assert "the last step before their documents" in c.attention_reason
    assert tickets.open_ticket(db, PHONE) is not None and len(emailed) == 1
    block = lead_journey.build(db, c)["dispositions"][0]
    assert block["label"] == "Trust concern" and block["current"]
    items = {i["text"].split(":")[0]: i for i in block["items"]}
    assert items["Answered who Eko is, with the website link and our number to call"]["status"] == "done"
    told = items["Tell the team to call them"]
    assert told["status"] == "done" and told["result"].startswith("Ticket raised; emailed")
    assert "Call them about their trust concern" in items


def test_an_older_trust_concern_shows_from_its_ticket_under_a_later_disposition(db, client):
    # Before the bot recorded it (Arshad, 22 Oct): read from the ticket its trust answer raised,
    # and kept as an earlier disposition when the team recorded "Other" afterwards.
    from src.models.inbox import AttentionTicket
    from src.services import lead_journey
    tap_campaign(db)
    c = conv(db)
    db.add(AttentionTicket(phone=PHONE, question="Call this lead: trust concern. They worry Eko may be fake. "
                                                 "At: Upload link sent. They wrote: “fraud hai kya”.",
                           raised_at=inbox.now() - __import__("datetime").timedelta(hours=3)))
    db.commit()
    _record(client, "other", note="Trust issue")
    blocks = lead_journey.build(db, conv(db))["dispositions"]
    assert blocks[0]["label"] == "Other" and blocks[0]["current"]
    trust = next(b for b in blocks if b["key"] == "int_trust")
    assert trust["recorded_by"] == "Bot" and trust["note"].startswith("They worry Eko may be fake")
    statuses = {i["text"].split(":")[0]: i["status"] for i in trust["items"]}
    assert statuses["Call them about their trust concern"] == "planned"


DISTRUST = "Na . મને તમારા પર વિશ્ર્વાસ નથી.  તમે કોઈ  frod hy to"


def test_a_trust_concern_at_the_documents_question_ends_with_the_upload_line_and_link(db, emailed):
    tap_campaign(db, lang="gu")
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")                                     # now at "are your documents ready?"
    assert conv(db).bot_step == onboarding_bot.AWAIT_DOCS
    say(db, DISTRUST)
    kind, _to, body, extra = StubMeta.sent[-1]
    assert body.rstrip().endswith(bot_messages.MESSAGES["gu"]["remind_upload"])
    assert kind == "link" and conv(db).upload_token in extra["url"]
    assert conv(db).bot_step == onboarding_bot.AWAIT_DOCS        # their Yes or No still counts


def test_a_trust_concern_at_an_earlier_step_has_no_upload_line(db, emailed):
    tap_campaign(db, lang="gu")
    say(db, SERVED_PIN)                                       # now at the education question
    say(db, DISTRUST)
    body = StubMeta.sent[-1][2]
    assert "Eko Bharat Ventures" in body and "kiosk.eko.in" in body
    assert bot_messages.MESSAGES["gu"]["remind_upload"] not in body
    # Still goes to a person: two hours on, an hour after the bot's reminder.
    from src.services import dispositions as dz
    assert conv(db).disposition == "int_trust" and [f for f in _followups(db) if f.wants == dz.ESCALATE]


def test_whats_next_shows_the_wait_the_reminder_and_the_next_disposition(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")                                       # the upload link is out
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    texts = [n["text"] for n in j["whats_next"]]
    assert "Waiting for them to upload their documents" in texts
    assert "Reminder with the same question, if they stay quiet" in texts
    assert any(t.startswith("Next disposition: Physical visit required: handed to Eko Acquisition") for t in texts)


def test_whats_next_says_when_nothing_is_planned(db, client):
    tap_campaign(db)
    from src.models.inbox import WhatsAppConversation as C
    c = conv(db)
    c.bot_step = None
    db.commit()
    _record(client, "other", note="Trust issue")
    nxt = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()["whats_next"]
    assert [n["kind"] for n in nxt] == ["none"]


def test_the_upload_link_records_documents_pending_with_the_sheets_follow_up(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    c = conv(db)
    assert c.disposition == "int_docs_pending" and c.disposition_by == "bot"
    reminders = sorted((f for f in _followups(db) if f.purpose == "docs_reminder"), key=lambda f: f.due_at)
    assert [f.status for f in reminders] == ["sent", "scheduled"]       # the link now, a reminder in 2 days
    assert reminders[0].note == "Said in the bot's reply"
    # Sending the link again (a second "Yes") does not record it twice.
    tap(db, "docs:yes")
    assert len([f for f in _followups(db) if f.purpose == "docs_reminder"]) == 2
    # Uploading cancels the reminder.
    c = conv(db)
    c.documents_submitted_at = inbox.now()
    db.commit()
    followups.tick(db)
    db.expire_all()
    assert all(f.status != "scheduled" for f in _followups(db) if f.purpose == "docs_reminder")


def test_outside_our_area_carries_on_to_the_end_with_nothing_closed(db, monkeypatch, team_mail):
    # They go through the whole journey; nothing is recorded as rejected and nobody is emailed.
    from src.services import lead_journey, tickets
    monkeypatch.setattr(pincode_coverage, "_locate_or_none", lambda pin: (19.07, 72.87))  # Mumbai: not served
    tap_campaign(db)
    say(db, "400001")
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_UPLOAD and c.upload_token
    assert c.disposition == "int_docs_pending" and tickets.open_ticket(db, PHONE) is None and team_mail == []
    assert not [f for f in _followups(db) if f.purpose == "other_options"]
    pin = next(s for s in lead_journey.build(db, c)["steps"] if s["key"] == "pin")
    assert "not qualified for SBI branch code" in pin["what"] and pin["tone"] == "neutral"
    # Not a rejection: an Interested disposition of its own, before the documents.
    from src.services import dispositions as dz, handover
    blocks = lead_journey.build(db, c)["dispositions"]
    assert "int_not_sbi" in [b["key"] for b in blocks]
    assert dz.category_of("int_not_sbi").key == "interested" and dz.normalise("rej_outside_area") == "int_not_sbi"
    c.bot_step, c.disposition = onboarding_bot.AWAIT_EDUCATION, None
    assert handover.bot_disposition(c) == "int_not_sbi"


def test_education_below_12th_is_still_a_polite_no_with_nothing_more(db, team_mail):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db, "other")
    c = conv(db)
    assert c.bot_step == onboarding_bot.NOT_ELIGIBLE and c.disposition is None and team_mail == []


# --- Action items queue, outcomes, disposition mix (2026-10-22) ---------------

def test_marking_a_task_done_needs_an_outcome(db, client):
    tap_campaign(db)
    _record(client, "lang_barrier")                       # a task for the team
    task = next(f for f in _followups(db) if f.wants == dz.TASK)
    url = f"/api/v1/inbox/followups/{task.followup_id}/done"
    assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"outcome": "Sorted it"}).status_code == 422
    db.refresh(task)
    assert task.status in followups.PENDING
    r = client.post(url, json={"outcome": "Spoke to them", "note": "Moved to the Gujarati caller"})
    assert r.status_code == 200, r.text
    db.refresh(task)
    assert task.status == "done" and task.done_by == "admin@eko.co.in"
    assert task.note == "Spoke to them: Moved to the Gujarati caller"


def test_the_action_queue_sorts_open_items_by_when_and_owner(db, client):
    tap_campaign(db)
    _record(client, "lang_barrier")                       # a task for the team, and a nudge
    fs = _followups(db)
    task = next(f for f in fs if f.wants == dz.TASK)
    task.created_at = inbox.now() - timedelta(days=3)     # open 3 days: overdue, as the Dashboard alert says
    nudge = next(f for f in fs if f.wants != dz.TASK)
    nudge.status, nudge.due_at = "scheduled", inbox.now() + timedelta(days=3)
    db.add(AttentionTicket(phone=PHONE, question="Is this real?", raised_at=inbox.now()))
    db.commit()

    q = client.get("/api/v1/inbox/followups/queue").json()
    ids = {b: {i["id"] for i in q[b]} for b in ("overdue", "today", "upcoming")}
    assert task.followup_id in ids["overdue"] and nudge.followup_id in ids["upcoming"]
    ticket = next(i for i in q["today"] if i["source"] == "ticket")
    assert ticket["owner"] == "human" and ticket["owner_label"].startswith("Team: ") and not ticket["can_mark_done"]
    overdue_task = next(i for i in q["overdue"] if i["id"] == task.followup_id)
    assert overdue_task["can_mark_done"] and overdue_task["owner_type"] == "Team"
    assert "Spoke to them" in q["outcomes"]

    bot = client.get("/api/v1/inbox/followups/queue?owner=bot").json()
    mine = [i for b in ("overdue", "today", "upcoming") for i in bot[b]]
    assert mine and all(i["owner"] == "bot" for i in mine) and nudge.followup_id in {i["id"] for i in mine}
    assert {o["key"]: o["count"] for o in bot["owners"]}["human"] >= 2   # counts stay for every owner


def test_the_teams_test_numbers_stay_out_of_the_action_queue(db, client):
    tap_campaign(db)
    _record(client, "lang_barrier")
    cid = uuid.uuid4().hex
    db.add(WhatsAppCampaign(campaign_id=cid, name="Test send", data_source_type="upload", status="COMPLETED",
                            total_contacts=2))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=cid, phone=PHONE, status="READ"))
    db.commit()
    q = client.get("/api/v1/inbox/followups/queue").json()
    assert not (q["overdue"] or q["today"] or q["upcoming"])


def test_the_disposition_mix_by_campaign_template_and_state(db, client):
    from src.models import Business
    tap_campaign(db)
    _record(client, "lang_barrier")
    base = _recipient(db)
    base.sent_at = inbox.now() - timedelta(days=1)
    db.add(WhatsAppTemplate(template_id="t1", name="csp_gujarati", body="Hello {{name}}", status="APPROVED"))
    db.query(WhatsAppCampaign).filter(WhatsAppCampaign.campaign_id == base.campaign_id).one().template_id = "t1"
    db.add(Business(business_id="B1", job_id="J1", name="Patel Xerox", phone=PHONE, category="Copy shop",
                    state="Gujarat", source_query="q", dedup_key="k1"))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=base.campaign_id,
                                     phone="+919000000002", status="DELIVERED", sent_at=inbox.now()))
    test_id = uuid.uuid4().hex                             # a test send: left out
    db.add(WhatsAppCampaign(campaign_id=test_id, name="Test send", data_source_type="upload", status="COMPLETED",
                            total_contacts=2))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=test_id,
                                     phone="+919000000003", status="READ", sent_at=inbox.now()))
    db.commit()

    mix = client.get("/api/v1/whatsapp/insights/dispositions").json()
    assert [r["value"] for r in mix["campaign"]] == ["Delhi CSP"]
    row = mix["campaign"][0]
    assert row["sent"] == 2 and row["replied"] == 1
    assert row["groups"]["follow_up"] == 1 and row["groups"]["no_reply"] == 1
    labels = {d["label"]: d["count"] for d in row["dispositions"]}
    assert labels == {dz.label("lang_barrier"): 1, "No reply yet": 1}
    assert [r["value"] for r in mix["template"]] == ["csp_gujarati"]
    states = {r["value"]: r for r in mix["state"]}
    assert states["Gujarat"]["groups"]["follow_up"] == 1 and states["Unknown"]["groups"]["no_reply"] == 1


def test_messages_whatsapp_does_not_pass_on_say_what_they_can_be():
    kind, body, payload = inbox.describe_inbound({"type": "unsupported", "errors": [
        {"code": 131051, "title": "Message type unknown", "error_data": {"details": "Message type is currently not supported."}}]})
    assert kind == "unsupported" and body == inbox.UNSUPPORTED_TEXT
    assert payload == {"code": 131051, "reason": "Message type is currently not supported."}


def test_contact_cards_forms_and_newer_types_show_what_they_hold():
    _, body, _ = inbox.describe_inbound({"type": "contacts", "contacts": [
        {"name": {"formatted_name": "Ravi Patel"}, "phones": [{"phone": "+91 98765 43210"}]}]})
    assert body == "[Contact card] Ravi Patel, +91 98765 43210"
    _, body, payload = inbox.describe_inbound({"type": "interactive", "interactive": {
        "type": "nfm_reply", "nfm_reply": {"response_json": '{"flow_token": "x", "pin": "110001"}'}}})
    assert body == "[Form reply] pin: 110001" and payload == {"form": {"pin": "110001"}}
    assert inbox.describe_inbound({"type": "request_welcome"})[1] == "[Opened a chat with us for the first time]"
    kind, body, payload = inbox.describe_inbound({"type": "something_brand_new_from_meta", "x": 1})
    assert len(kind) <= 20 and "cannot show yet" in body and payload["raw"]["x"] == 1


# --- The bot reads the disposition from a reply (the user's sheet, 2026-10-23) ---

def test_a_reply_with_a_time_is_a_call_at_that_time(db, team_mail):
    from src.services import reply_dispositions
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)                                     # at the investment question
    say(db, "Abhi busy hoon, shaam 5 baje call karna")
    c = conv(db)
    assert c.disposition == "busy_at_time" and c.disposition_by == "bot" and c.bot_step == onboarding_bot.AWAIT_INVEST
    due = [f for f in _followups(db) if f.purpose == "callback_due"][0]
    assert inbox.aware(due.due_at).astimezone(reply_dispositions.IST).hour == 17
    assert StubMeta.sent[-1][2] == nudge_messages.text("callback_confirm", nudge_messages.HINGLISH)
    assert team_mail == []


def test_reply_disposition_uses_one_worker_without_changing_crm_or_send_behavior(db, monkeypatch):
    from src.services import template_workers
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    calls = []
    original_execute = template_workers.execute

    def capture(task, handler):
        if task.worker_type is template_workers.WorkerType.REPLY_DISPOSITION:
            calls.append((task.parent_agent, task.input.phone, task.input.message_id, task.input.text))
        return original_execute(task, handler)

    monkeypatch.setattr(template_workers, "execute", capture)
    before = len(StubMeta.sent)
    say(db, "Abhi busy hoon, shaam 5 baje call karna")
    assert len(calls) == 1
    assert calls[0][0:2] == ("reply_reader", PHONE)
    assert calls[0][3] == "Abhi busy hoon, shaam 5 baje call karna"
    assert conv(db).disposition == "busy_at_time"
    assert len([f for f in _followups(db) if f.purpose == "callback_due"]) == 1
    assert len(StubMeta.sent) == before + 1


def test_an_answer_to_the_bots_question_is_not_read_as_a_disposition(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    say(db, "nahi")                                 # a No to "can you invest?"
    c = conv(db)
    assert c.bot_step == onboarding_bot.ESAF_OFFERED and c.disposition == "ni_investment"


def test_a_question_is_left_for_the_faq_not_read_as_a_disposition(db):
    tap_campaign(db)
    say(db, "Kya main baad mein apply kar sakta hoon?")
    assert conv(db).disposition is None


def test_not_interested_closes_with_the_sheets_message(db, client):
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Galti se apply ho gaya tha, mujhe iski zaroorat nahi hai")
    c = conv(db)
    assert c.disposition == "ni_mistake"
    assert StubMeta.sent[-1][2] == nudge_messages.text("closing_polite", nudge_messages.HINGLISH)
    assert not [f for f in _followups(db) if f.status in ("scheduled", "waiting")]
    say(db, "Abhi interested nahi hoon")
    assert conv(db).disposition == "ni_currently"
    assert StubMeta.sent[-1][2] == nudge_messages.text("closing_later", nudge_messages.HINGLISH)


def test_wrong_number_and_existing_csp_get_their_closing_messages(db):
    tap_campaign(db)
    say(db, "wrong number")
    assert conv(db).disposition == "inv_incorrect"
    assert StubMeta.sent[-1][2] == nudge_messages.text("closing_sorry", "en")
    say(db, "I am already a CSP with Eko, already running a CSP")
    assert conv(db).disposition == "dup_existing"
    assert StubMeta.sent[-1][2] == nudge_messages.text("already_with_us", "en")


def test_a_later_date_is_noted_and_the_team_is_told(db, team_mail):
    tap_campaign(db)
    say(db, "Diwali ke baad dekhenge, next month karunga")
    c = conv(db)
    assert c.disposition == "hold_later" and len(team_mail) == 1
    check = [f for f in _followups(db) if f.purpose == "checking_in"][0]
    assert (inbox.aware(check.due_at) - inbox.now()).days >= 28
    # Nothing goes out until that date, so they hear it is noted now.
    assert StubMeta.sent[-1][2] == nudge_messages.text("callback_confirm", nudge_messages.HINGLISH)


def test_no_hourly_reminder_after_they_said_where_they_stand(db):
    from datetime import timedelta
    from src.services import nudges
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "busy hoon abhi, baad mein call karna")
    c = conv(db)
    assert c.disposition == "busy_later"
    assert not nudges.due(db, c, inbox.now() + timedelta(hours=2))


def test_the_rules_read_the_common_replies():
    from datetime import datetime, timezone
    from src.services.reply_dispositions import detect
    now = datetime(2026, 10, 23, 6, 0, tzinfo=timezone.utc)      # 11:30 IST
    cases = {
        "mere papa ka number hai": "ndm_not_applicant",
        "meri cibil kharab hai": "rej_credit",
        "paise nahi hai abhi": "hold_financial",
        "nahi chahiye": "ni_no_requirement",
        "maine apply nahi kiya": "inv_denied",
        "pehle hi apply kar diya hai": "dup_in_process",
        "samajh nahi aaya": "lang_barrier",
        "call me": "int_callback",
        "15 nov ke baad baad mein dekhenge": "hold_after_date",
        "मैं अभी व्यस्त हूँ": "busy_busy",
        "hello": None, "ok thanks": None, "haan": None,
    }
    for text, want in cases.items():
        got = detect(text, now)
        assert (got[0] if got else None) == want, text
    key, at = detect("kal 11 am call karna", now)
    assert key == "busy_at_time" and at == datetime(2026, 10, 24, 5, 30, tzinfo=timezone.utc)



def test_every_ticket_and_email_to_the_team_shows_under_the_disposition_of_the_time(db, client, emailed):
    # Arshad's case: the bot handed a question to the team after the upload link; the team
    # recorded "Other" later. The email shows under "Documents pending", where it happened.
    from src.services import lead_journey
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:yes")
    tap(db, "docs:yes")
    say(db, "Mere ghar ka pata badalna hai, kya karna hoga?")
    assert len(emailed) == 1
    _record(client, "other", note="Trust issue")
    blocks = lead_journey.build(db, conv(db))["dispositions"]
    assert blocks[0]["label"] == "Other"
    docs = next(b for b in blocks if b["label"] == "Documents pending")
    told = [i for i in docs["items"] if i["text"].startswith("Handed to the team: ticket and email to")]
    assert len(told) == 1 and "Team Member" in told[0]["text"] and told[0]["status"] == "done"
    assert "Mere ghar ka pata badalna hai" in told[0]["result"] and told[0]["result"].endswith("· open")


# --- Agent telemetry and quality (the team's blueprint, 2026-10-26) -------------

def _runs(db, agent):
    from src.models.agent_runs import AgentRun
    return db.query(AgentRun).filter(AgentRun.agent == agent).order_by(AgentRun.created_at).all()


def test_edit_distance_is_levenshtein():
    from src.services import agent_telemetry as t
    assert t.levenshtein("kitten", "sitting") == 3 and t.levenshtein("", "abc") == 3 and t.levenshtein("same", "same") == 0


def test_an_faq_answer_is_logged_with_its_context_and_accepted_when_nobody_steps_in(db):
    from datetime import timedelta
    from src.services import agent_telemetry
    tap_campaign(db)
    say(db, "Apply karne ki fees kitni hai?")
    [run] = _runs(db, "bot_faq")
    assert run.prompt == "Apply karne ki fees kitni hai?" and run.output and run.outcome == "pending"
    assert run.context and run.context[0]["source"] == "faq" and run.context_tokens > 0
    agent_telemetry.settle(db, inbox.now() + timedelta(hours=3))
    assert run.outcome == "accepted" and run.edit_distance == 0


def test_an_faq_answer_a_person_had_to_follow_up_counts_as_corrected(db, client):
    from datetime import timedelta
    from src.services import agent_telemetry
    tap_campaign(db)
    say(db, "Apply karne ki fees kitni hai?")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages", json={"message": "Bilkul free hai ji"})
    assert r.status_code == 200, r.text
    agent_telemetry.settle(db, inbox.now() + timedelta(hours=3))
    [run] = _runs(db, "bot_faq")
    assert run.outcome == "edited" and run.final_output == "Bilkul free hai ji" and run.edit_distance > 0


def test_a_reply_disposition_is_judged_by_the_teams_own(db, client):
    tap_campaign(db)
    say(db, "busy hoon abhi")
    [run] = _runs(db, "bot_reply_disposition")
    assert run.output == "busy_busy" and run.context[0] == {**run.context[0], "source": "rule", "text": "busy"}
    _record(client, "busy_later")
    db.refresh(run)
    assert run.outcome == "edited" and run.final_output == "busy_later" and run.finalized_by == "admin@eko.co.in"


def test_a_ready_reply_sent_with_changes_records_the_correction(db, client):
    tap_campaign(db)
    say(db, "hello")
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages",
                    json={"message": "Namaste ji, aapka message mil gaya.", "suggested": "Namaste, aapka message mil gaya hai."})
    assert r.status_code == 200, r.text
    [run] = _runs(db, "inbox_ready_reply")
    assert run.outcome == "edited" and run.edit_distance > 0 and run.final_output == "Namaste ji, aapka message mil gaya."


def test_a_template_draft_is_finalized_by_the_reviewers_approval_or_rejection(db, monkeypatch):
    import uuid
    from src.services import agent_telemetry, template_studio, whatsapp_service
    monkeypatch.setattr(whatsapp_service.WhatsAppTemplateSubmissionService, "submit",
                        lambda self, tmpl, category="MARKETING": {"status": "success"})
    drafts = []
    for body in ("Apna business shuru karein", "Eko ke saath kamaai"):
        t = WhatsAppTemplate(template_id=uuid.uuid4().hex, name=f"draft_{len(drafts)}", body=body, language_code="hi",
                             status=template_studio.AWAITING_APPROVAL, origin="agent", generation={})
        db.add(t)
        db.flush()
        agent_telemetry.log(db, "template_writer", "template", t.template_id, body, prompt="write it",
                            context=[agent_telemetry.chunk("facts", "Applying is free")])
        drafts.append(t)
    db.commit()
    drafts[0].body = "Apna khud ka business shuru karein"
    template_studio.approve(db, drafts[0], "kavya@eko.co.in")
    template_studio.reject(db, drafts[1], "kavya@eko.co.in", "Too pushy")
    runs = {r.subject_id: r for r in _runs(db, "template_writer")}
    edited, rejected = runs[drafts[0].template_id], runs[drafts[1].template_id]
    assert edited.outcome == "edited" and edited.edit_distance == len(" khud ka") and edited.finalized_by == "kavya@eko.co.in"
    assert rejected.outcome == "rejected"


def test_the_quality_page_reports_the_blueprints_kpis(db, client):
    from src.services import agent_telemetry
    agent_telemetry.log(db, "inbox_ready_reply", "chat", PHONE, "abc", final_output="abc", finalized_by="x")
    agent_telemetry.log(db, "inbox_ready_reply", "chat", PHONE, "abcd", final_output="abXd", finalized_by="x")
    agent_telemetry.log(db, "template_writer", "template", "t1", None, outcome="failed", error="quota")
    db.commit()
    q = client.get("/api/v1/agents/quality?days=7").json()
    ready = next(a for a in q["agents"] if a["key"] == "inbox_ready_reply")
    assert ready["acceptance_rate"] == 0.5 and ready["avg_edit_distance"] == 0.5
    writer = next(a for a in q["agents"] if a["key"] == "template_writer")
    assert writer["completion_rate"] == 0.0 and writer["failed"] == 1
    assert q["targets"]["acceptance_rate"] == 0.75 and q["weeks"]
    runs = client.get("/api/v1/agents/runs?agent=inbox_ready_reply").json()
    assert len(runs) == 2 and client.get(f"/api/v1/agents/runs/{runs[0]['id']}").json()["id"] == runs[0]["id"]



# --- Agent controls, confidence and clarify (blueprint phase 3, 2026-10-26) ------

def _switch(client, key, on, group="agents"):
    r = client.put(f"/api/v1/agents/controls/{group}/{key}", json={"enabled": on})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_admin_switches_an_agent_off_and_it_is_recorded_who_did(db, client):
    state = _switch(client, "bot_reply_disposition", False)
    row = next(a for a in state["agents"] if a["key"] == "bot_reply_disposition")
    assert row["enabled"] is False and row["changed_by"] == "admin@eko.co.in"
    assert state["history"][0]["what"] == "Reply Reader" and state["history"][0]["on"] is False
    tap_campaign(db)
    say(db, "busy hoon abhi")
    assert conv(db).disposition is None
    _switch(client, "bot_reply_disposition", True)
    say(db, "busy hoon abhi")
    assert conv(db).disposition == "busy_busy"


def test_only_an_admin_may_switch(db, client):
    from src.main import app
    from src.routers.auth import current_user

    class Member:
        email, role = "member@eko.co.in", "manager"
    app.dependency_overrides[current_user] = lambda: Member()
    try:
        r = client.put("/api/v1/agents/controls/agents/bot_faq", json={"enabled": False})
        assert r.status_code == 403
    finally:
        app.dependency_overrides.pop(current_user, None)


def test_faq_answers_off_sends_every_question_to_the_team(db, client):
    _switch(client, "bot_faq", False)
    tap_campaign(db)
    say(db, "Apply karne ki fees kitni hai?")
    c = conv(db)
    assert c.needs_attention and "Applying is free" not in StubMeta.sent[-1][2]
    _switch(client, "bot_faq", True)


def test_a_reply_read_two_ways_is_left_for_a_person_to_clarify(db):
    tap_campaign(db)
    say(db, "busy hoon, not interested")
    c = conv(db)
    assert c.disposition is None and c.needs_attention and c.attention_reason.startswith("Clarify:")
    [run] = _runs(db, "bot_reply_disposition")
    assert run.output == "clarify" and run.evaluation["ambiguous"] == ["ni_currently", "busy_busy"]


def test_a_single_common_word_is_recorded_with_low_confidence(db):
    tap_campaign(db)
    say(db, "busy")
    [run] = _runs(db, "bot_reply_disposition")
    assert conv(db).disposition == "busy_busy" and run.evaluation["confidence"] < 0.75
    assert any(c["name"] == "Confidence" and not c["passed"] for c in run.evaluation["checks"])


def test_template_agents_switched_off_refuse_new_rounds(db, client):
    _switch(client, "template_writer", False)
    r = client.post("/api/v1/whatsapp/studio/generate", json={"state": "Gujarat", "count": 1})
    assert r.status_code == 423 and "turned off" in r.json()["detail"]
    _switch(client, "template_writer", True)


def test_a_context_source_switched_off_is_left_out_of_the_prompt(db, client):
    from src.services import template_studio
    _switch(client, "approved_example", False, "context")
    _switch(client, "past_mistake", False, "context")
    refs, perf, history = template_studio.trimmed_context(db, ["example"], [{"name": "t"}],
                                                          {"mistakes": ["m"], "rejected": [{"angle": "a", "reason": "r"}]})
    assert refs == [] and perf == [{"name": "t"}] and history["mistakes"] == [] and history["rejected"]
    _switch(client, "approved_example", True, "context")
    _switch(client, "past_mistake", True, "context")


def test_ready_replies_switched_off_suggest_nothing(db, client):
    from src.services import chat_summary
    tap_campaign(db)
    _switch(client, "inbox_ready_reply", False)
    assert chat_summary.summarise(db, conv(db))["next"]["reply"] is None
    _switch(client, "inbox_ready_reply", True)


def test_each_source_shows_when_it_was_refreshed(db, client):
    rows = client.get("/api/v1/agents/sources").json()
    keys = {r["key"] for r in rows}
    assert {"tara", "journeys", "approved", "faq", "golden", "runs"} <= keys
    assert all(r["status"] in ("fresh", "stale", "never") for r in rows)


# --- The learning loop (blueprint phase 4, 2026-10-26) ----------------------------

def _gate_passes(monkeypatch, passes=True):
    from src.services import learning_loop
    report = {"total": 31, "passed": 31 if passes else 29,
              "failures": [] if passes else [{"id": "rd-01", "title": "x", "problems": ["broke"]}]}
    monkeypatch.setattr(learning_loop, "_gate", lambda rules: report)


def test_a_reviewers_rewrite_becomes_a_lesson_the_copywriter_is_given(db, client, monkeypatch):
    from src.services import agent_telemetry, learning_loop, template_studio
    agent_telemetry.log(db, "template_writer", "template", "t-1", "Pakki kamaai ka mauka!\nAaj hi apply karein!",
                        final_output="Kamaai ka ek naya mauka!\nAaj hi apply karein!", finalized_by="kavya@eko.co.in")
    db.commit()
    props = client.get("/api/v1/agents/learning").json()["proposals"]
    lesson = next(p for p in props if p["kind"] == "copy_lesson")
    assert "Kamaai ka ek naya mauka" in lesson["after"] and "Pakki" in lesson["before"]
    r = client.post(f"/api/v1/agents/learning/{lesson['id']}/accept")
    assert r.status_code == 200, r.text
    _, _, history = template_studio.trimmed_context(db, [], [], {})
    assert history["accepted_lessons"] and "Kamaai ka ek naya mauka" in history["accepted_lessons"][0]
    assert not [p for p in client.get("/api/v1/agents/learning").json()["proposals"] if p["id"] == lesson["id"]]


def test_a_reply_the_team_read_differently_becomes_a_rule_after_the_golden_gate(db, client, monkeypatch):
    _gate_passes(monkeypatch)
    tap_campaign(db)
    say(db, "busy hoon abhi")
    _record(client, "busy_later")
    rule = next(p for p in client.get("/api/v1/agents/learning").json()["proposals"] if p["kind"] == "rule_phrase")
    assert rule["key"] == "busy_later" and rule["phrase"] == "busy hoon abhi"
    assert client.post(f"/api/v1/agents/learning/{rule['id']}/accept").status_code == 200
    say(db, "busy hoon abhi")
    assert conv(db).disposition == "busy_later" and conv(db).disposition_by == "bot"
    trial = client.post("/api/v1/agents/playground/reply", json={"text": "busy hoon abhi"}).json()
    assert trial["today"]["key"] == "busy_later" and trial["today"]["by"] == "an accepted rule"
    assert client.post(f"/api/v1/agents/learning/{rule['id']}/undo").status_code == 200
    assert client.post("/api/v1/agents/playground/reply", json={"text": "busy hoon abhi"}).json()["today"]["key"] == "busy_busy"


def test_the_reply_reader_records_which_rule_read_a_reply_and_the_timeline_counts_it(db, client, monkeypatch):
    from src.models.agent_runs import AgentRun
    _gate_passes(monkeypatch)
    tap_campaign(db)
    say(db, "busy hoon abhi")
    _record(client, "busy_later")
    rule = next(p for p in client.get("/api/v1/agents/learning").json()["proposals"] if p["kind"] == "rule_phrase")
    assert client.post(f"/api/v1/agents/learning/{rule['id']}/accept").status_code == 200
    say(db, "busy hoon abhi")
    runs = db.query(AgentRun).filter(AgentRun.agent == "bot_reply_disposition").all()
    run = next(r for r in runs if (r.evaluation or {}).get("learning"))
    assert run.output == "busy_later" and run.evaluation["learning"] == [rule["id"]]
    # SQLite's default timestamp has whole seconds: keep the run from landing before the accept.
    run.created_at = datetime.now(timezone.utc)
    db.commit()
    timeline = client.get("/api/v1/agents/learning/timeline", params={"agent": "bot_reply_disposition"}).json()
    item = next(i for i in timeline["items"] if i["id"] == rule["id"])
    assert item["status"] == "in_force" and item["usage"]["count"] == 1 and item["usage"]["recorded"] == 1
    assert item["sources"] and "Ravi" not in str(item)
    assert client.post(f"/api/v1/agents/learning/{rule['id']}/undo").status_code == 200
    item = next(i for i in client.get("/api/v1/agents/learning/timeline").json()["items"] if i["id"] == rule["id"])
    assert item["status"] == "undone" and item["undone_by"] == "admin@eko.co.in" and item["usage"]["count"] == 1


def test_a_rule_that_breaks_the_golden_set_is_refused(db, client, monkeypatch):
    _gate_passes(monkeypatch, passes=False)
    tap_campaign(db)
    say(db, "busy hoon abhi")
    _record(client, "ni_currently")
    rule = next(p for p in client.get("/api/v1/agents/learning").json()["proposals"] if p["kind"] == "rule_phrase")
    r = client.post(f"/api/v1/agents/learning/{rule['id']}/accept")
    assert r.status_code == 409 and r.json()["detail"]["gate"]["failures"][0]["id"] == "rd-01"
    say(db, "busy hoon abhi")
    assert conv(db).disposition == "busy_busy"


def test_a_dismissed_proposal_does_not_come_back(db, client):
    tap_campaign(db)
    say(db, "busy hoon abhi")
    _record(client, "busy_later")
    rule = next(p for p in client.get("/api/v1/agents/learning").json()["proposals"] if p["kind"] == "rule_phrase")
    state = client.post(f"/api/v1/agents/learning/{rule['id']}/dismiss").json()
    assert not [p for p in state["proposals"] if p["id"] == rule["id"]] and state["log"][0]["what"] == "dismissed"


def test_the_playground_writes_two_drafts_side_by_side(db, client, monkeypatch):
    from src.services import learning_loop, template_studio
    from src.services import gemini_client
    seen = []

    def fake_write(client_, prompt, angles, lang):
        seen.append(prompt)
        return [{"body": "with change" if "A CHANGE BEING TRIED" in prompt else "today", "angle": "a", "_errors": []}]
    monkeypatch.setattr(template_studio, "_write_copy", fake_write)
    monkeypatch.setattr(gemini_client, "GeminiClient", lambda *a, **k: object())
    monkeypatch.setattr(learning_loop, "SessionLocal", None, raising=False)
    import src.database as database
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    jid = client.post("/api/v1/agents/playground/copy",
                      json={"state": "Gujarat", "instruction": "Mention free training", "without": ["performance"]}).json()["id"]
    job = client.get(f"/api/v1/agents/playground/copy/{jid}").json()
    assert job["status"] == "done", job
    assert job["today"]["body"] == "today" and job["changed"]["body"] == "with change"
    assert "Mention free training" in seen[1] and "Mention free training" not in seen[0]


# --- A shop's own auto-reply to the campaign (the user, 2026-10-26) ----------

ROYAL = ("Hello 👋, Thank you for reaching out to Royal Graphics We specialize in Flex Printing, "
         "Visiting Cards, Vinyl. We will get back to you shortly. Looking forward to serving you! 🙏")


def _templated_campaign(db, sent_at=None):
    from src.services import campaign_buttons
    template_id, campaign_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=template_id, name="Gujarat CSP", status="APPROVED",
                            body="Namaste {{name}}, become an SBI CSP with Eko.\n\nApply today: {{link}}",
                            buttons=[{"type": "QUICK_REPLY", "text": "Interested"},
                                     {"type": "QUICK_REPLY", "text": campaign_buttons.webinar_label("en")}]))
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name="Gujarat CSP", data_source_type="scraped",
                            status="COMPLETED", total_contacts=1, template_id=template_id))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id, phone=PHONE,
                                     name="Royal Graphics", status="SENT", provider_message_id="wamid.gj",
                                     tracking_token="tok123", sent_at=sent_at or inbox.now()))
    db.commit()


def test_auto_replies_are_told_from_people():
    from src.services import auto_replies
    assert auto_replies.is_automatic(ROYAL)
    assert auto_replies.is_automatic("નમસ્તે, રોયલ ગ્રાફિક્સ સુધી પહોંચવા બદલ આભાર. અમે તમને ટૂંક સમયમાં સંપર્ક કરીશું.")
    assert auto_replies.is_automatic("We are currently closed. Our business hours are 10am to 7pm.")
    assert not auto_replies.is_automatic("Haan interested hoon, details bhejo")
    assert not auto_replies.is_automatic("Kitna paisa lagega?")
    # Long and within a minute of the campaign: no person typed it.
    now = inbox.now()
    long = "Welcome to Shree Krishna Mobile Repair, all brands, all accessories available here"
    assert auto_replies.is_automatic(long, now, now + timedelta(seconds=8))
    assert not auto_replies.is_automatic(long, now, now + timedelta(minutes=20))


def test_a_shops_auto_reply_gets_the_greeting_with_its_buttons(db):
    _templated_campaign(db)
    say(db, ROYAL)

    kind, _to, body, buttons = StubMeta.sent[-1]
    assert kind == "buttons"
    assert body.startswith("Hello! 👋 Thank you for contacting Eko.")
    assert "SBI Customer Service Point" in body
    assert [b["id"] for b in buttons] == [onboarding_bot.START_INTERESTED, onboarding_bot.START_WEBINAR]
    c = conv(db)
    assert c.bot_step is None and c.needs_attention is False
    # Marked, so Campaign insights does not count it as them replying.
    last_in = (db.query(WhatsAppMessage).filter(WhatsAppMessage.direction == "IN")
               .order_by(WhatsAppMessage.created_at.desc()).first())
    assert last_in.payload["auto_reply"] is True
    # Their bot answering again is not answered again: two bots never loop.
    before = len(StubMeta.sent)
    say(db, ROYAL)
    assert len(StubMeta.sent) == before
    # A tap on the resent button starts the questions as the campaign's would.
    tap(db, onboarding_bot.START_INTERESTED)
    assert conv(db).bot_step is not None


def test_a_campaign_chat_is_never_shown_as_an_enquiry_of_their_own(db):
    from src.services import handover
    _templated_campaign(db)
    say(db, ROYAL)
    assert handover.bot_disposition(conv(db)) == "other"


def test_a_person_answering_the_campaign_is_not_taken_for_a_bot(db):
    _templated_campaign(db, sent_at=inbox.now() - timedelta(hours=3))
    say(db, "hello, what is this about")
    assert conv(db).bot_data.get("auto_reply_for") is None
    last_in = (db.query(WhatsAppMessage).filter(WhatsAppMessage.direction == "IN")
               .order_by(WhatsAppMessage.created_at.desc()).first())
    assert not (last_in.payload or {}).get("auto_reply")


def test_an_auto_reply_while_the_send_is_still_being_saved_counts_as_a_campaigns(db):
    campaign_id = uuid.uuid4().hex
    other = "+919812345670"
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name="Live", data_source_type="scraped",
                            status="RUNNING", total_contacts=1))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id,
                                     phone=other, status="PROCESSING"))
    db.commit()
    assert inbox.from_campaign(db, other) is False
    assert inbox.being_sent(db, other) is True


def test_auto_replies_missed_earlier_are_found_and_answered_once(db):
    from src.services import auto_replies
    _templated_campaign(db)
    # Came in before the bot knew: recorded, but not answered.
    inbox.record_inbound(db, {"from": PHONE.lstrip("+"), "id": "wamid.royal", "type": "text",
                              "text": {"body": ROYAL}}, "Royal Graphics")
    db.commit()
    found = auto_replies.missed(db)
    assert [c.phone for c, _m in found] == [PHONE]
    conv_, msg = found[0]
    onboarding_bot.handle(db, conv_, msg)
    db.commit()
    assert StubMeta.sent[-1][0] == "buttons"
    assert auto_replies.missed(db) == []


def test_the_playground_says_what_the_bot_does_not_only_the_disposition(client):
    # "Invest" is no disposition, but the bot answers it from the FAQ (the user, 2026-10-26).
    def bot(text):
        return client.post("/api/v1/agents/playground/reply", json={"text": text}).json()["bot"]
    invest = bot("Invest")
    assert invest["kind"] == "faq" and "3–5 lakh" in invest["answer"]
    assert bot("abhi busy hoon, 5 baje call karna")["kind"] == "disposition"
    assert bot("Thank you for contacting Royal Graphics, we will get back to you shortly")["kind"] == "auto_reply"
    assert bot("kya ye fraud hai?")["title"].endswith("(trust)")
    assert bot("ok")["kind"] == "step"


# --- Aadhaar from DigiLocker --------------------------------------------------

from src.services import eko_digilocker  # noqa: E402


def test_eko_signature_matches_the_documented_formula():
    import base64, hashlib, hmac
    key = base64.b64encode(b"d2fe1d99-6298-4af2-8cc5-d97dcf46df30").decode()
    want = base64.b64encode(hmac.new(key.encode(), b"1516705204593", hashlib.sha256).digest()).decode()
    assert eko_digilocker.signature("d2fe1d99-6298-4af2-8cc5-d97dcf46df30", "1516705204593") == want
    assert 10 <= len(eko_digilocker.client_ref_id()) <= 20


@pytest.fixture
def digilocker(monkeypatch, db):
    """Eko's DigiLocker API, stubbed: nothing here reaches it (a fetch is billed)."""
    for k, v in {"EKO_DEVELOPER_KEY": "dev", "EKO_ACCESS_KEY": "acc", "EKO_INITIATOR_ID": "9000000000"}.items():
        monkeypatch.setenv(k, v)
    from src.services import agent_controls
    agent_controls.set_agent(db, "digilocker_pan", True, "test")   # off by default; these tests want all three
    calls = []
    # has: what is in this person's DigiLocker; production: Aadhaar in production's shape (30 Oct 2026).
    state = {"ready": True, "empty": 0, "production": False, "has": {"AADHAAR", "PAN"}}
    monkeypatch.setattr(eko_digilocker.time, "sleep", lambda s: None)

    def post(path, body):
        calls.append((path, body))
        if path == eko_digilocker.CREATE_PATH:
            return {"status": 0, "data": {"reference_id": 7483920, "url": "https://digilocker.gov.in/auth?s=1",
                                          "redirect_url": body["redirect_url"]}}
        kind = body["document_type"]
        if not state["ready"]:
            return {"status": 1, "message": "Customer has not completed DigiLocker authorisation yet", "data": {}}
        if kind not in state["has"]:
            return {"status": 1, "message": "Document not found", "data": {}}
        if state["empty"]:
            # What production answered once on 30 Oct 2026: accepted, ids only.
            state["empty"] -= 1
            return {"status": 0, "data": {"status": 0, "tid": "3580743894"}}
        if kind == "PAN":
            # Not seen from production yet: read leniently.
            return {"status": 0, "data": {"name": "ASHA VERMA", "pan": "ABCPV1234K", "dob": "03-05-1999",
                                          "father_name": "RAM VERMA", "tid": 3580746700}}
        if state["production"]:
            # Production's reply (30 Oct 2026), not the documented one; made-up details.
            return {"status": 0, "response_status_id": 0, "response_type_id": 0, "data": {
                "name": "Asha Verma", "dob": "03-05-1999", "gender": "F", "uid": "xxxxxxxx4321",
                "care_of": "D/O Ram Verma", "reference_id": 11048450, "tid": 3580746657, "photo_link": "",
                "split_address": {"country": "India", "pincode": "242001", "subdist": "Sadar", "vtc": "Shahjahanpur",
                                  "street": "", "dist": "Shahjahanpur", "state": "Uttar Pradesh", "landmark": "",
                                  "house": "12", "po": "Civil Lines"}}}
        return {"status": 0, "data": {"verification_status": "SUCCESS", "documents": [{
            "document_type": "AADHAAR", "name": "Vikram Singh", "dob": "12-11-1987", "gender": "M",
            "masked_aadhaar": "XXXX-XXXX-2345", "issue_date": "01-01-2020",
            "address": {"house": "15B", "street": "Nehru Street", "village_or_city": "Chennai",
                        "district": "Chennai", "state": "Tamil Nadu", "pincode": "600001"}}]}}

    monkeypatch.setattr(eko_digilocker, "_post", post)
    return {"calls": calls, "state": state}


def _fetches(dl):
    return [b["document_type"] for p, b in dl["calls"] if p == eko_digilocker.DOCUMENT_PATH]


def test_the_upload_page_offers_digilocker_only_with_the_keys(db, client, monkeypatch):
    token = _link(db)
    assert '"enabled": false' in client.get(f"/onboard/{token}").text
    assert client.post(f"/onboard/{token}/digilocker").status_code == 503
    for k in ("EKO_DEVELOPER_KEY", "EKO_ACCESS_KEY", "EKO_INITIATOR_ID"):
        monkeypatch.setenv(k, "x")
    assert '"enabled": true' in client.get(f"/onboard/{token}").text


def test_documents_from_digilocker_fill_their_rows_and_only_the_rest_is_uploaded(db, client, digilocker):
    token = _link(db)
    r = client.post(f"/onboard/{token}/digilocker")
    assert r.json() == {"url": "https://digilocker.gov.in/auth?s=1"}
    path, body = digilocker["calls"][0]
    assert body["redirect_url"] == f"https://link.example.in/onboard/{token}/digilocker/done"
    assert body["document_requested"] == ["AADHAAR", "PAN", "DRIVING_LICENSE"]

    # DigiLocker comes back with the session's verification_id (seen 30 Oct 2026).
    r = client.get(f"/onboard/{token}/digilocker/done?verification_id=3580740241", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"../../{token}?digilocker=fetched"
    fetches = [b for p, b in digilocker["calls"] if p == eko_digilocker.DOCUMENT_PATH]
    # One type a call, as a string: Eko refuses a list ("document_type should be AADHAAR/PAN/DRIVING_LICENSE").
    assert [b["document_type"] for b in fetches] == ["AADHAAR", "PAN", "DRIVING_LICENSE"]
    assert all(b["verification_id"] == "3580740241" and b["reference_id"] == "7483920" for b in fetches)

    kinds = {d.doc_type: d for d in db.query(OnboardingDocument).filter_by(phone=PHONE)}
    assert set(kinds) == {"aadhaar_digilocker", "pan_digilocker"}  # no licence in this DigiLocker
    assert kinds["pan_digilocker"].original_name == "PAN Card (from DigiLocker).pdf"
    assert document_store.read(db, kinds["aadhaar_digilocker"]).startswith(b"%PDF-")
    got = conv(db).bot_data["digilocker"]["got"]
    assert got["aadhaar"]["masked_aadhaar"] == "XXXX-XXXX-2345" and got["pan"]["number"] == "ABCPV1234K"
    assert '"got": ["aadhaar", "pan"]' in client.get(f"/onboard/{token}").text

    # A reload does not fetch (and pay for) a document again; the licence, not given, is asked once more (free).
    client.get(f"/onboard/{token}/digilocker/done", follow_redirects=False)
    assert _fetches(digilocker)[3:] == ["DRIVING_LICENSE"]

    # PAN and Aadhaar came from DigiLocker: only the photo is left to upload.
    assert client.post(f"/onboard/{token}/submit").json()["detail"] == "Please upload: Passport Size Photo"
    client.post(f"/onboard/{token}/files", data={"doc_type": "photo"}, files={"file": ("p.jpg", PDF)})
    assert client.post(f"/onboard/{token}/submit").json() == {"status": "submitted"}

    # Another DigiLocker trip asks only for what has not come.
    assert client.post(f"/onboard/{token}/digilocker").status_code == 409  # submitted


def test_a_new_trip_asks_digilocker_only_for_what_is_missing(db, client, digilocker):
    token = _link(db)
    digilocker["state"]["has"] = {"AADHAAR"}
    client.post(f"/onboard/{token}/digilocker")
    client.get(f"/onboard/{token}/digilocker/done", follow_redirects=False)
    digilocker["state"]["has"] = {"AADHAAR", "PAN"}
    client.post(f"/onboard/{token}/digilocker")
    assert digilocker["calls"][-1][1]["document_requested"] == ["PAN", "DRIVING_LICENSE"]
    before = len(_fetches(digilocker))
    client.get(f"/onboard/{token}/digilocker/done", follow_redirects=False)
    assert _fetches(digilocker)[before:] == ["PAN", "DRIVING_LICENSE"]
    assert set(conv(db).bot_data["digilocker"]["got"]) == {"aadhaar", "pan"}


def test_digilocker_not_finished_files_nothing_and_can_be_retried(db, client, digilocker):
    token = _link(db)
    digilocker["state"]["ready"] = False
    client.post(f"/onboard/{token}/digilocker")
    r = client.get(f"/onboard/{token}/digilocker/done", follow_redirects=False)
    assert r.headers["location"].endswith("?digilocker=pending")
    assert db.query(OnboardingDocument).filter_by(phone=PHONE).count() == 0
    digilocker["state"]["ready"] = True
    r = client.get(f"/onboard/{token}/digilocker/done", follow_redirects=False)
    assert r.headers["location"].endswith("?digilocker=fetched")


def test_an_aadhaar_verified_before_the_change_still_fills_its_row(db, client, digilocker):
    token = _link(db)
    c = conv(db)
    c.bot_data = {**c.bot_data, "digilocker": {"reference_id": "1", "fetched": True, "verified": {"name": "A"}}}
    db.commit()
    assert '"got": ["aadhaar"]' in client.get(f"/onboard/{token}").text
    client.post(f"/onboard/{token}/digilocker")
    assert digilocker["calls"][-1][1]["document_requested"] == ["PAN", "DRIVING_LICENSE"]


def test_digilocker_accepted_but_empty_is_asked_again(db, client, digilocker):
    digilocker["state"]["empty"] = 2
    assert eko_digilocker.fetch("AADHAAR", "7483920", "1")["masked_aadhaar"] == "XXXX-XXXX-2345"
    assert len(_fetches(digilocker)) == 3

    # Still empty after every try: none, asked FETCH_TRIES times.
    digilocker["state"]["empty"] = 99
    before = len(_fetches(digilocker))
    assert eko_digilocker.fetch("AADHAAR", "7483920", "1") is None
    assert len(_fetches(digilocker)) - before == eko_digilocker.FETCH_TRIES

    # The log shows a reply's shape, not a person's details: no text at all, however short.
    assert eko_digilocker._shape({"status": 0, "data": {"tid": 3580743894, "name": "Vikram Singh", "dob": "03-05-2003"}}) == \
        {"status": 0, "data": {"tid": 3580743894, "name": "str[12]", "dob": "str[10]"}}


def test_digilocker_reads_productions_reply(db, client, digilocker):
    digilocker["state"]["production"] = True
    doc = eko_digilocker.fetch("AADHAAR", "7483920", "1")
    assert len(_fetches(digilocker)) == 1  # a reply with details is not asked for again
    kept = eko_digilocker.summary(doc)
    assert kept["name"] == "Asha Verma" and kept["masked_aadhaar"] == "XXXX-XXXX-4321"
    assert kept["pincode"] == "242001" and "Shahjahanpur" in kept["address"] and "Civil Lines" in kept["address"]
    # A full number, should one come, is never kept.
    assert eko_digilocker._mask("123456789012") == "XXXX-XXXX-9012"
    pan = eko_digilocker.fetch("PAN", "7483920", "1")
    assert pan["number"] == "ABCPV1234K" and pan["fields"] == {"father_name": "RAM VERMA"}
    assert eko_digilocker.pdf(pan, "30 Oct 2026").startswith(b"%PDF-")


def test_pan_is_not_asked_for_by_default(db, client, digilocker, monkeypatch):
    # Production's PAN reply had no name or number (30 Oct 2026): its switch starts off.
    from src.services import agent_controls
    db.query(AppSetting).filter(AppSetting.key == agent_controls.KEY).delete()
    db.commit()
    assert agent_controls.is_on(db, "digilocker_pan") is False
    token = _link(db)
    client.post(f"/onboard/{token}/digilocker")
    assert digilocker["calls"][-1][1]["document_requested"] == ["AADHAAR", "DRIVING_LICENSE"]
    page = client.get(f"/onboard/{token}").text
    assert '"pan": "PAN' not in page and '"aadhaar": "Aadhaar' in page

    # Gender and date of birth alone are not a PAN: nothing filed, and not asked again.
    monkeypatch.setattr(eko_digilocker, "_post", lambda path, body: {"status": 0, "data": {
        "gender": "FEMALE", "reference_id": 11050801, "dob": "03-05-1999", "tid": 3580749787}})
    assert eko_digilocker.fetch("PAN", "1", "2") is None


def test_each_digilocker_document_has_its_own_switch(db, client, digilocker):
    from src.services import agent_controls
    agent_controls.set_agent(db, "digilocker_aadhaar", False, "admin@x")
    token = _link(db)
    client.post(f"/onboard/{token}/digilocker")
    assert digilocker["calls"][-1][1]["document_requested"] == ["PAN", "DRIVING_LICENSE"]
    names = {a["key"]: a for a in agent_controls.state(db)["agents"]}
    assert names["digilocker_pan"]["enabled"] is True and names["digilocker_aadhaar"]["enabled"] is False
    for k in ("digilocker_pan", "digilocker_dl"):
        agent_controls.set_agent(db, k, False, "admin@x")
    r = client.post(f"/onboard/{token}/digilocker")
    assert r.status_code == 409


def test_the_chat_document_reader_can_be_switched_off(db):
    from src.services import agent_controls, chat_documents
    tap_campaign(db)
    agent_controls.set_agent(db, "chat_documents", False, "admin@x")
    msg = WhatsAppMessage(message_id="wamid.photo", phone=PHONE, direction="IN", kind="image", body="",
                          payload={"stored": "/nowhere.jpg", "mime_type": "image/jpeg"})
    db.add(msg)
    db.commit()
    assert chat_documents.process(db, msg, read=lambda path, mime: "INCOME TAX DEPARTMENT ABCDE1234F") is None
    assert db.query(OnboardingDocument).count() == 0


def test_the_admin_sees_and_deletes_stored_documents(db, client):
    _submitted(db, client)
    listing = client.get("/api/v1/agents/documents").json()
    person = listing["people"][0]
    assert person["phone"] == PHONE and listing["files"] == len(onboarding_bot.DOCUMENTS) and listing["missing"] == 0
    assert listing["bytes"] == len(PDF) * listing["files"]
    one = person["files"][0]["document_id"]
    assert client.post(f"/api/v1/agents/documents/{one}/delete", json={"reason": " "}).status_code == 400
    assert client.post(f"/api/v1/agents/documents/{one}/delete", json={"reason": "Wrong file"}).status_code == 200
    assert db.get(DocumentFile, one) is None and db.get(OnboardingDocument, one) is None
    r = client.post(f"/api/v1/agents/documents/person/{PHONE}/delete", json={"reason": "Asked to be removed"})
    assert r.status_code == 200 and r.json()["files"] == len(onboarding_bot.DOCUMENTS) - 1
    assert db.query(DocumentFile).count() == 0 and client.get("/api/v1/agents/documents").json()["people"] == []
    assert conv(db).bot_data["erased"]["scope"] == "documents"


# --- The investment video, for a Gujarat campaign's leads (30 Oct 2026) --------

def _gujarat_campaign(db, target_state="Gujarat", body="નમસ્તે {{1}}, Eko સાથે SBI CSP શરૂ કરો"):
    """Send PHONE a campaign written for Gujarat."""
    template_id, campaign_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=template_id, name="Gujarat", body=body, language_code="gu",
                            target_state=target_state, buttons=campaign_buttons.quick_replies("gu")))
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name="Gujarat", template_id=template_id,
                            data_source_type="scraped", status="COMPLETED", total_contacts=1))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id,
                                     phone=PHONE, status="READ", provider_message_id="wamid.gujarat"))
    db.commit()


@pytest.fixture
def invest_video(db, tmp_path, monkeypatch):
    """The video on disk, uploaded ahead (as the background upload, or the one by hand, does)."""
    path = tmp_path / "investment_gu.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 1000)
    monkeypatch.setattr(onboarding_bot, "INVEST_VIDEO_GU", str(path))
    monkeypatch.setattr(onboarding_bot, "_upload_in_background", lambda *a: None)
    StubMeta.uploads.clear()
    onboarding_bot.upload_invest_video(str(path), db=db)
    return path


def _sent_kinds(start):
    return [(k, body) for k, _to, body, _x in StubMeta.sent[start:]]


def test_a_gujarat_lead_gets_the_video_in_place_of_the_breakdown_then_the_question(db, invest_video):
    _gujarat_campaign(db)
    tap_campaign(db, lang="en")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    (k1, caption), (k2, question) = _sent_kinds(count)[:2]
    assert k1 == "video" and caption == bot_messages.MESSAGES["en"]["invest_video_caption"]
    assert k2 == "buttons" and question == bot_messages.MESSAGES["en"]["ask_invest"]
    assert not any(bot_messages.MESSAGES["en"]["invest_explained"] == b for _k, b in _sent_kinds(count))
    assert StubMeta.uploads == [(str(invest_video), "video")]
    # Recorded in the thread like any message the bot sends.
    video = db.query(WhatsAppMessage).filter_by(phone=PHONE, kind="video").one()
    assert video.sent_by == "bot" and video.payload["bot"] == "invest_video"


def test_a_gujarat_lead_asking_about_the_investment_gets_the_video(db, invest_video):
    _gujarat_campaign(db)
    tap_campaign(db, lang="gu")
    count = len(StubMeta.sent)
    say(db, "Ketlu invest karvu padse?")
    kinds = _sent_kinds(count)
    assert [k for k, _b in kinds][:2] == ["text", "video"]
    assert bot_messages.MESSAGES["gu"]["invest_explained"] not in kinds[0][1]
    assert kinds[1][1] == bot_messages.MESSAGES["gu"]["invest_video_caption"]

    # Asked again at once: the video is not sent twice in a row, nor is the text.
    count = len(StubMeta.sent)
    c = conv(db)
    c.bot_data = {k: v for k, v in c.bot_data.items() if k not in ("fallback_at", "fallback_streak")}
    db.commit()
    say(db, "Ketlu invest karvu padse?")
    again = _sent_kinds(count)
    assert "video" not in [k for k, _b in again]
    assert not any(bot_messages.MESSAGES["gu"]["invest_explained"] in b for _k, b in again)
    # The uploaded video is reused, not uploaded again.
    assert len(StubMeta.uploads) == 1


def test_other_campaigns_keep_the_text_breakdown(db, invest_video):
    tap_campaign(db)
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    assert _sent_kinds(count)[0] == ("text", bot_messages.MESSAGES["en"]["invest_explained"])
    assert "video" not in [k for k, _b in _sent_kinds(count)]


def test_without_the_video_file_a_gujarat_lead_gets_the_text(db, invest_video):
    _gujarat_campaign(db)
    invest_video.unlink()
    tap_campaign(db, lang="en")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    assert _sent_kinds(count)[0] == ("text", bot_messages.MESSAGES["en"]["invest_explained"])


def test_a_gujarat_campaign_is_known_by_its_state_or_its_language(db):
    assert not onboarding_bot.from_gujarat_campaign(db, PHONE)
    _gujarat_campaign(db, target_state=None)
    assert onboarding_bot.from_gujarat_campaign(db, PHONE)


def test_a_lead_never_waits_on_the_video_upload(db, tmp_path, monkeypatch):
    # The server uploads to Meta slowly (278 s for 2.1 MB): with no video uploaded yet the
    # text goes now and the upload starts in the background.
    import json
    path = tmp_path / "investment_gu.mp4"
    path.write_bytes(b"0" * 1000)
    monkeypatch.setattr(onboarding_bot, "INVEST_VIDEO_GU", str(path))
    started = []
    monkeypatch.setattr(onboarding_bot, "_upload_in_background", lambda p, *video: started.append(p))
    _gujarat_campaign(db)
    tap_campaign(db, lang="en")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    assert _sent_kinds(count)[0] == ("text", bot_messages.MESSAGES["en"]["invest_explained"])
    assert started == [str(path)]

    # Uploaded: the video goes, and an id nearing Meta's 30 days is renewed in the background.
    onboarding_bot.upload_invest_video(str(path), db=db)
    row = db.query(AppSetting).filter_by(key=onboarding_bot.INVEST_VIDEO_SETTING).one()
    kept = json.loads(row.value)
    kept["uploaded_at"] = (inbox.now() - timedelta(days=onboarding_bot.INVEST_VIDEO_RENEW_DAYS + 1)).isoformat()
    row.value = json.dumps(kept)
    db.commit()
    started.clear()
    assert onboarding_bot._invest_video_id(db, str(path)) == "media123" and started == [str(path)]


# --- The do-not-message list (DPDP; services/opt_out) ---------------------------

from src.models.opt_out import OptOut  # noqa: E402
from src.services import opt_out  # noqa: E402


def test_what_counts_as_asking_not_to_be_messaged():
    for said in ("STOP", "stop.", "Please stop", "unsubscribe", "Don't message me", "do not send messages",
                 "message mat bhejo", "mujhe msg mat bhejo", "message band karo", "bhejna band kar do",
                 "मैसेज मत भेजो", "मेसेज बंद करो", "મેસેજ ના મોકલો", "મેસેજ બંધ કરો", "ਮੈਸੇਜ ਨਾ ਭੇਜੋ"):
        assert opt_out.says_stop(said), said
    # Not a request: "stop" inside a sentence, or a question about the business.
    for said in ("bus stop ke paas dukaan hai", "Kitna invest karna hoga?", "stop karna padega kya business?",
                 "Interested", "", None):
        assert not opt_out.says_stop(said), said
    assert opt_out.says_start("START") and not opt_out.says_start("start business kaise kare")


def test_saying_stop_puts_them_on_the_list_and_stops_the_bots_reminders(db):
    tap_campaign(db)
    say(db, SERVED_PIN)                   # the bot asks about education
    count = len(StubMeta.sent)
    say(db, "Message mat bhejo")
    assert StubMeta.sent[count:][0][2] == bot_messages.MESSAGES["en"]["opted_out"]
    e = db.get(OptOut, PHONE)
    assert e.source == opt_out.SAID_STOP and "Message mat bhejo" in e.reason
    # Said again: not answered twice.
    count = len(StubMeta.sent)
    say(db, "STOP")
    assert len(StubMeta.sent) == count
    # No reminder an hour on.
    assert nudges.tick(db, _hours_later(1.5)) == 0

    # START: off the list, and welcomed back.
    say(db, "START")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["en"]["opted_in"]
    assert db.get(OptOut, PHONE) is None


def test_tapping_interested_again_takes_them_off_the_list(db):
    tap_campaign(db)
    say(db, "stop")
    assert opt_out.is_out(db, PHONE)
    tap_campaign(db)
    assert not opt_out.is_out(db, PHONE)


def test_closing_a_chat_as_not_interested_puts_it_on_the_list_but_its_reply_still_goes(db, client):
    tap_campaign(db)
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/disposition",
                    json={"disposition": "ni_no_requirement"})
    assert r.status_code == 200
    e = db.get(OptOut, PHONE)
    assert e.source == opt_out.DISPOSITION and e.reason == "No requirement"
    assert not opt_out.blocks_followups(e)
    # An investment issue is still followed up with the lower-investment offer.
    db.delete(e)
    db.commit()
    client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/disposition", json={"disposition": "ni_investment"})
    assert db.get(OptOut, PHONE) is None


def test_a_campaign_skips_numbers_on_the_list(db):
    from src.services.whatsapp_service import WhatsAppCampaignService
    other = "+919000000088"
    opt_out.record(db, PHONE, opt_out.TEAM, "mansi@eko.co.in", "Asked on the call")
    db.commit()
    camp = WhatsAppCampaignService(db).create_campaign_and_recipients(
        "After opt-out", None, None, "upload", [{"phone": PHONE, "name": "A"}, {"phone": other, "name": "B"}])
    rows = {r.phone: r for r in db.query(WhatsAppCampaignRecipient).filter_by(campaign_id=camp.campaign_id)}
    assert rows[PHONE].status == "SKIPPED" and rows[PHONE].reason == "Asked not to be messaged"
    assert rows[other].status == "PENDING"


def test_a_blocked_number_gets_nothing_from_us_until_unblocked(db, client):
    tap_campaign(db)
    digits = PHONE.lstrip("+")
    r = client.post(f"/api/v1/inbox/conversations/{digits}/block", json={"reason": "Abusive"})
    assert r.status_code == 200 and r.json()["source"] == "blocked"
    StubMeta.sent = []
    # They write: it shows, but the bot is silent, and START or a button tap does not lift it.
    say(db, "hello?")
    say(db, "START")
    tap_campaign(db)
    assert StubMeta.sent == [] and opt_out.is_blocked(db, PHONE)
    assert db.query(WhatsAppMessage).filter_by(phone=PHONE, direction="IN", body="hello?").count() == 1
    # The team cannot reply either; any send is recorded as failed, never sent.
    r = client.post(f"/api/v1/inbox/conversations/{digits}/messages", json={"message": "Hi"})
    assert r.status_code == 409 and "blocked" in r.json()["detail"].lower()
    assert inbox.send(db, PHONE, "x", sent_by="bot").status == "FAILED" and StubMeta.sent == []
    assert PHONE in opt_out.phones(db)  # so campaigns skip it
    # Unblocked by the team: messages go again.
    assert client.delete(f"/api/v1/inbox/conversations/{digits}/opt-out").status_code == 200
    assert client.post(f"/api/v1/inbox/conversations/{digits}/messages", json={"message": "Hi"}).status_code == 200
    assert "blocked" in [a.kind for a in db.query(ChatActivity).filter_by(phone=PHONE)]


def test_any_chat_can_be_blocked_and_a_listed_number_becomes_blocked(db, client):
    # Not from a campaign: they wrote first.
    say(db, "Who is this?")
    digits = PHONE.lstrip("+")
    opt_out.record(db, PHONE, opt_out.SAID_STOP, "bot")
    db.commit()
    assert client.post(f"/api/v1/inbox/conversations/{digits}/block", json={}).status_code == 200
    assert db.get(OptOut, PHONE).source == opt_out.BLOCKED


def test_whatsapp_saying_they_stopped_marketing_puts_them_on_the_list(db):
    from src.routers.whatsapp import _apply_status_event
    rec = db.query(WhatsAppCampaignRecipient).filter_by(phone=PHONE).first()
    _apply_status_event(db, {"id": rec.provider_message_id, "status": "failed", "timestamp": "1793300000",
                             "errors": [{"code": 131050, "title": "Unable to deliver the message"}]})
    db.commit()
    assert db.get(OptOut, PHONE).source == opt_out.META


def test_the_team_puts_a_number_on_the_list_from_the_inbox_and_takes_it_off(db, client):
    tap_campaign(db)
    digits = PHONE.lstrip("+")
    r = client.post(f"/api/v1/inbox/conversations/{digits}/opt-out", json={"reason": "Asked on the call"})
    assert r.status_code == 200 and r.json()["source"] == "team"
    detail = client.get(f"/api/v1/inbox/conversations/{digits}").json()
    assert detail["opted_out"]["reason"] == "Asked on the call"
    listed = client.get("/api/v1/inbox/opt-outs").json()
    assert listed["total"] == 1 and listed["by_source"] == {"team": 1}
    assert client.delete(f"/api/v1/inbox/conversations/{digits}/opt-out").status_code == 200
    assert client.get(f"/api/v1/inbox/conversations/{digits}").json()["opted_out"] is None
    kinds = [a.kind for a in db.query(ChatActivity).filter_by(phone=PHONE)]
    assert "opt_out" in kinds and "opt_in" in kinds


# --- Personal data: retention, erasure and the privacy notice (services/retention) ---

from src.services import retention  # noqa: E402


@pytest.fixture
def trashed(monkeypatch):
    out = []
    from src.services import google_drive
    monkeypatch.setattr(google_drive, "trash", lambda file_id: out.append(file_id))
    return out


def _policy(client, **kw):
    body = {"enabled": True, "documents_days": 180, "chat_days": 365, "basis": "Confirmed by compliance"}
    body.update(kw)
    return client.put("/api/v1/agents/retention", json=body)


def test_the_clean_up_starts_off_and_cannot_go_on_without_periods_and_their_basis(db, client):
    state = client.get("/api/v1/agents/retention").json()
    assert state["policy"]["enabled"] is False and state["due"] == []
    r = _policy(client, basis="")
    assert r.status_code == 400 and "based on" in r.json()["detail"]
    assert _policy(client, documents_days=10).status_code == 400
    assert _policy(client).json()["enabled"] is True


def test_old_documents_are_listed_and_go_only_when_the_admin_confirms_them(db, client, trashed):
    import os
    c = _submitted(db, client)
    paths = [d.stored_path for d in db.query(OnboardingDocument).filter_by(phone=PHONE)]
    c.bot_data = {**c.bot_data, "drive_folder_id": "folder1"}
    c.documents_submitted_at = inbox.now() - timedelta(days=200)
    db.commit()
    # Off: nothing is due, however old.
    assert retention.due(db) == []
    _policy(client)
    due = client.get("/api/v1/agents/retention").json()["due"]
    assert [(d["phone"], d["scope"]) for d in due] == [(PHONE, "documents")] and due[0]["files"] == len(paths)

    # Only what the admin was shown is cleaned up; anything else is skipped.
    r = client.post("/api/v1/agents/retention/clean",
                    json={"items": [{"phone": PHONE, "scope": "documents"}, {"phone": "+919000000099", "scope": "chat"}]})
    assert r.json()["cleaned"] == 1 and r.json()["skipped"] == 1
    assert trashed == ["folder1"]   # the Drive folder goes to Drive's trash, not deleted
    assert db.query(OnboardingDocument).filter_by(phone=PHONE).count() == 0
    assert not any(os.path.exists(p) for p in paths)
    db.refresh(c)
    assert c.upload_token is None and c.bot_data["erased"]["scope"] == "documents"
    assert retention.due(db) == []


def test_an_old_chat_that_never_submitted_has_its_text_removed(db, client):
    tap_campaign(db)
    say(db, "Mera naam Ravi hai, PIN 110001")
    c = conv(db)
    c.profile_name = "Ravi"
    c.last_message_at = inbox.now() - timedelta(days=400)
    db.commit()
    _policy(client)
    assert [(d["scope"]) for d in retention.due(db)] == ["chat"]
    client.post("/api/v1/agents/retention/clean", json={"items": [{"phone": PHONE, "scope": "chat"}]})
    bodies = {m.body for m in db.query(WhatsAppMessage).filter_by(phone=PHONE)}
    assert bodies == {retention.REMOVED}
    db.refresh(c)
    assert c.profile_name is None and "lang" in c.bot_data and retention.due(db) == []


def test_an_admin_erases_a_person_at_their_request_and_they_stay_off_campaigns(db, client, trashed):
    _submitted(db, client)
    review_message = WhatsAppMessage(message_id="review-erasure-message", phone=PHONE,
                                     direction="IN", kind="text", body="synthetic")
    db.add(review_message)
    db.flush()
    review_task = WhatsAppInboundTask(message_id=review_message.message_id, phone=PHONE, status="UNCERTAIN")
    db.add(review_task)
    db.flush()
    review = WhatsAppInboundTaskReview(
        review_id="review-erasure-row", task_sequence_id=review_task.sequence_id,
        task_message_id=review_message.message_id, phone=PHONE, version=1,
        operator_email="admin@eko.co.in", operator_role="admin", action="KEEP_UNCERTAIN",
        reason="Customer gave sensitive personal detail", evidence_refs=["customer-document-123"],
    )
    released_message = WhatsAppMessage(message_id="release-erasure-message", phone=PHONE,
                                       direction="IN", kind="text", body="synthetic")
    db.add(released_message)
    db.flush()
    released_task = WhatsAppInboundTask(message_id=released_message.message_id, phone=PHONE, status="RELEASED")
    db.add(released_task)
    db.flush()
    released_review = WhatsAppInboundTaskReview(
        review_id="release-erasure-row", task_sequence_id=released_task.sequence_id,
        task_message_id=released_message.message_id, phone=PHONE, version=1,
        operator_email="admin@eko.co.in", operator_role="admin", action="RELEASE",
        reason="Released after reading her Aadhaar number", evidence_refs=["customer-document-456"],
    )
    db.add_all([review, released_review, WhatsAppInboundEffect(
        effect_id="outbound-erasure-evidence", task_sequence_id=review_task.sequence_id,
        task_message_id=review_message.message_id, phone=PHONE, effect_type="OUTBOUND_WHATSAPP",
        affected_record_id="outbound-erasure-evidence", attempt_count=1, fencing_token=1,
        state="PROVIDER_ACKNOWLEDGED", provider_ack_id="wamid.erasure-safe-metadata",
        provider_status="200", error_code=None,
    )])
    db.commit()
    digits = PHONE.lstrip("+")
    r = client.post(f"/api/v1/inbox/conversations/{digits}/erase", json={"reason": "Asked by email on 3 Nov"})
    assert r.status_code == 200 and r.json()["files"] > 0 and r.json()["messages"] > 0
    assert {m.body for m in db.query(WhatsAppMessage).filter_by(phone=PHONE)} == {retention.ERASED}
    assert opt_out.entry(db, PHONE).reason == "Asked for their data to be erased"
    detail = client.get(f"/api/v1/inbox/conversations/{digits}").json()
    assert detail["bot_data"]["erased"]["scope"] == "all" and detail["document_files"] == []
    assert "erased" in [a.kind for a in db.query(ChatActivity).filter_by(phone=PHONE)]
    db.refresh(review)
    assert review.reason == retention.ERASED and review.evidence_refs == []
    db.refresh(released_review)
    assert released_review.reason == retention.ERASED and released_review.evidence_refs == []
    assert released_review.action == "RELEASE" and released_review.version == 1
    effect = db.query(WhatsAppInboundEffect).filter_by(effect_id="outbound-erasure-evidence").one()
    assert effect.provider_ack_id == "wamid.erasure-safe-metadata" and effect.phone == PHONE


def test_only_an_admin_may_erase(db, client):
    tap_campaign(db)

    class Operator:
        email, role = "op@eko.co.in", "operator"
    app.dependency_overrides[current_user] = lambda: Operator()
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/erase", json={"reason": "Asked"})
    assert r.status_code == 403
    assert client.put("/api/v1/agents/retention", json={"enabled": False}).status_code == 403


def test_the_privacy_notice_is_public_and_linked_from_the_upload_page(db, client, monkeypatch):
    monkeypatch.setenv("PRIVACY_CONTACT_EMAIL", "privacy@example.in")
    page = client.get("/onboard/privacy")
    assert page.status_code == 200 and "How we use your information" in page.text
    assert "STOP" in page.text and "privacy@example.in" in page.text
    token = _link(db)
    upload = client.get(f"/onboard/{token}").text
    assert 'href="privacy"' in upload and "By submitting, you agree" in upload


# --- Maker-checker for large campaigns, and the audit log ------------------------------

from src.models.audit import AuditEntry  # noqa: E402
from src.models.whatsapp import WhatsAppAccount  # noqa: E402
from src.services import audit, campaign_approval  # noqa: E402
from src.services.whatsapp_service import WhatsAppCampaignService  # noqa: E402


@pytest.fixture
def launching(db, monkeypatch):
    """A connected account and a template; sends and emails recorded, not made."""
    from src.models.audit import AuditEntry as _A
    _A.__table__.create(bind=db.get_bind(), checkfirst=True)
    acc, tmpl = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppAccount(account_id=acc, phone_number="+911111111111", status="Connected"))
    db.add(WhatsAppTemplate(template_id=tmpl, name="Hello", body="Hello", status="APPROVED"))
    db.commit()
    started, emailed = [], []
    monkeypatch.setattr(WhatsAppCampaignService, "execute_campaign", lambda self, cid: started.append(cid))
    monkeypatch.setattr(campaign_approval, "email_team", lambda *a: emailed.append(a))
    monkeypatch.setenv("CAMPAIGN_APPROVAL_MIN", "3")
    monkeypatch.setattr(audit, "session_factory", TestingSessionLocal)
    yield {"account": acc, "template": tmpl, "started": started, "emailed": emailed}
    db.query(_A).delete()
    db.query(WhatsAppAccount).filter_by(account_id=acc).delete()
    db.commit()


def _launch(client, l, n):
    contacts = [{"name": f"P{i}", "phone": f"+91900000{1000 + i}"} for i in range(n)]
    return client.post("/api/v1/whatsapp/campaigns", json={
        "name": f"Big {n}", "template_id": l["template"], "account_id": l["account"],
        "data_source_type": "upload", "contacts": contacts}).json()


def _as(email, role="operator"):
    class Person:
        pass
    p = Person()
    p.email, p.role = email, role
    app.dependency_overrides[current_user] = lambda: p


def test_a_small_campaign_starts_at_once(db, client, launching):
    camp = _launch(client, launching, 2)
    assert camp["status"] == "PENDING" and camp["created_by"] == "admin@eko.co.in"
    assert launching["started"] == [camp["campaign_id"]]


def test_a_large_campaign_waits_for_someone_other_than_its_launcher(db, client, launching):
    camp = _launch(client, launching, 3)
    cid = camp["campaign_id"]
    assert camp["status"] == "AWAITING_APPROVAL" and launching["started"] == []
    assert launching["emailed"] and launching["emailed"][0][1] == 3
    # Not resumed around the check, and not approved by the person who launched it, admin or not.
    assert client.post(f"/api/v1/whatsapp/campaigns/{cid}/resume").status_code == 400
    r = client.post(f"/api/v1/whatsapp/campaigns/{cid}/approve", json={})
    assert r.status_code == 403 and "someone else" in r.json()["detail"]

    _as("team.member@eko.co.in", "manager")
    r = client.post(f"/api/v1/whatsapp/campaigns/{cid}/approve", json={"note": "Checked the list"})
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "PENDING" and out["approved_by"] == "team.member@eko.co.in"
    assert launching["started"] == [cid]
    # Decided once.
    assert client.post(f"/api/v1/whatsapp/campaigns/{cid}/approve", json={}).status_code == 403


def test_a_large_campaign_can_be_turned_down_and_nothing_is_sent(db, client, launching):
    cid = _launch(client, launching, 4)["campaign_id"]
    _as("team.member@eko.co.in", "manager")
    r = client.post(f"/api/v1/whatsapp/campaigns/{cid}/reject", json={"reason": "Wrong district"})
    assert r.json()["status"] == "CANCELLED" and r.json()["review_note"] == "Rejected: Wrong district"
    assert launching["started"] == []


def test_every_change_is_in_the_audit_log_with_numbers_cut_short(db, client, launching):
    cid = _launch(client, launching, 3)["campaign_id"]
    tap_campaign(db)
    client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/opt-out", json={"reason": "Asked"})
    rows = {r.action: r for r in db.query(AuditEntry).all()}
    launched = rows["Launched a campaign"]
    assert launched.actor == "test-admin@eko.co.in" and launched.status == 200
    assert launched.detail["campaign_id"] == cid and launched.detail["status"] == "AWAITING_APPROVAL"
    opt = rows["Put a number on the do-not-message list"]
    assert PHONE.lstrip("+") not in opt.path and opt.path.endswith("…" + PHONE[-4:] + "/opt-out")
    # Reading changes nothing and is not recorded.
    n = db.query(AuditEntry).count()
    client.get("/api/v1/agents/audit")
    assert db.query(AuditEntry).count() == n


def test_a_refused_change_is_recorded_too(db, client, launching, monkeypatch):
    from types import SimpleNamespace
    from src.services import auth_service
    member = SimpleNamespace(email="viewer@eko.co.in", role="member", inbox_scope=None)
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: member)
    r = client.post("/api/v1/whatsapp/campaigns", json={})
    assert r.status_code == 403
    row = db.query(AuditEntry).filter_by(actor="viewer@eko.co.in").one()
    assert row.status == 403 and row.detail == {"refused": "view-only"}


def test_opening_a_document_and_exporting_are_in_the_audit_log(db, client, launching):
    # SBI audit AGM-F05 (11 Dec 2026): reads that take personal data away are logged.
    _submitted(db, client)
    doc = db.query(OnboardingDocument).first()
    r = client.get(f"/api/v1/inbox/documents/{doc.document_id}")
    assert r.status_code == 200 and r.headers["x-frame-options"] == "SAMEORIGIN"   # DISHA's own viewer frames it
    assert client.post("/api/v1/agents/exports", json={"what": "Applications", "rows": 7}).status_code == 200
    rows = {r.action: r for r in db.query(AuditEntry).all()}
    opened = rows["Opened an applicant's document"]
    assert opened.method == "GET" and opened.detail == {"document": doc.doc_type, "download": False}
    assert rows["Exported data from the screen"].detail == {"what": "Applications", "rows": 7}
    # Other reads stay out of the log.
    n = db.query(AuditEntry).count()
    client.get("/api/v1/applications")
    assert db.query(AuditEntry).count() == n


def test_a_view_only_account_cannot_open_documents_or_export(db, client, launching, monkeypatch):
    from types import SimpleNamespace
    from src.services import auth_service
    _submitted(db, client)
    doc = db.query(OnboardingDocument).first()
    member = SimpleNamespace(email="viewer@eko.co.in", role="member", inbox_scope=None)
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: member)
    for path in (f"/api/v1/inbox/documents/{doc.document_id}", "/api/v1/export/businesses",
                 "/api/v1/call-recordings/export"):
        r = client.get(path)
        assert r.status_code == 403 and "view-only" in r.json()["detail"], path
    assert client.post("/api/v1/agents/exports", json={"what": "Applications", "rows": 1}).status_code == 403
    refused = db.query(AuditEntry).filter_by(actor="viewer@eko.co.in").all()
    assert len(refused) == 4 and all(r.status == 403 for r in refused)
    # Reading the lists is still theirs.
    assert client.get("/api/v1/applications").status_code == 200


def test_only_the_admin_and_managers_read_the_audit_log(db, client, launching):
    _as("op@eko.co.in", "operator")
    assert client.get("/api/v1/agents/audit").status_code == 403
    _as("team.member@eko.co.in", "manager")
    out = client.get("/api/v1/agents/audit").json()
    assert out["approval_min"] == 3 and isinstance(out["entries"], list)


# --- A kill switch for every automatic action (agent_controls) -------------------------

from src.services import agent_controls  # noqa: E402


def _off(db, key):
    agent_controls.set_agent(db, key, False, "admin@eko.co.in")


def test_every_automatic_action_has_a_switch():
    assert {"campaign_sending", "bot_nudges", "followups", "auto_replies", "invest_video", "digilocker"} \
        <= set(agent_controls.AGENTS)


def test_reminders_follow_ups_and_auto_reply_greetings_stop_when_switched_off(db):
    from src.services import auto_replies
    tap_campaign(db)
    say(db, SERVED_PIN)
    _off(db, "bot_nudges")
    assert nudges.tick(db, _hours_later(1.5)) == 0
    _off(db, "followups")
    assert followups.tick(db, _hours_later(48)) == 0
    _off(db, "auto_replies")
    assert auto_replies.missed(db) == []


def test_the_investment_video_switched_off_gives_everyone_the_text(db, invest_video):
    _gujarat_campaign(db)
    _off(db, "invest_video")
    tap_campaign(db, lang="en")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    assert _sent_kinds(count)[0] == ("text", bot_messages.MESSAGES["en"]["invest_explained"])


def test_digilocker_switched_off_is_not_offered_or_started(db, client, digilocker):
    token = _link(db)
    assert '"enabled": true' in client.get(f"/onboard/{token}").text
    _off(db, "digilocker")
    assert '"enabled": false' in client.get(f"/onboard/{token}").text
    assert client.post(f"/onboard/{token}/digilocker").status_code == 503


def test_campaign_sending_switched_off_refuses_launches_and_approvals(db, client, launching):
    from src.services import whatsapp_service
    cid = _launch(client, launching, 3)["campaign_id"]   # waits for approval
    _off(db, "campaign_sending")
    assert not whatsapp_service._sending_on(db)
    r = client.post("/api/v1/whatsapp/campaigns", json={
        "name": "x", "template_id": launching["template"], "account_id": launching["account"],
        "data_source_type": "upload", "contacts": [{"name": "A", "phone": "+919000001111"}]})
    assert r.status_code == 409 and "turned off" in r.json()["detail"]
    _as("team.member@eko.co.in", "manager")
    assert client.post(f"/api/v1/whatsapp/campaigns/{cid}/approve", json={}).status_code == 409


# --- Personal guidance: a question that has nothing to do with us (2 Nov 2026) -----------

@pytest.mark.parametrize("said", ["Hardik Rajput kaun hai?", "Aaj mausam kaisa hai?", "What is the capital of India?",
                                  "क्या आप मेरी शादी करवा सकते हैं?", "IPL ka match kab hai?"])
def test_an_unrelated_question_gets_a_kind_note_on_what_we_can_help_with_and_no_ticket(db, emailed, said):
    from src.services import tickets
    _guidance(db, lang="en")
    say(db, said)
    kind, _to, body, buttons = StubMeta.sent[-1]
    assert body in (bot_messages.MESSAGES["en"]["off_topic"], bot_messages.HINGLISH["off_topic"],
                    bot_messages.MESSAGES["hi"]["off_topic"])        # Hindi letters: Hindi (19 Nov 2026)
    assert [b["id"] for b in buttons] == [onboarding_bot.START_INTERESTED]
    c = conv(db)
    assert not c.needs_attention and tickets.open_ticket(db, PHONE) is None and emailed == []
    assert c.bot_step == onboarding_bot.GUIDANCE_QA


def test_the_note_is_not_sent_twice_in_a_row(db):
    _guidance(db, lang="en")
    say(db, "Aaj mausam kaisa hai?")
    count = len(StubMeta.sent)
    say(db, "IPL ka match kab hai?")
    assert len(StubMeta.sent) == count


@pytest.mark.parametrize("said", ["Kya aap Sunday ko bhi baat karte ho?", "Aap kaun ho?", "Kya ye sach hai?",
                                  "Mera beta bhi kaam kar sakta hai?", "SBI branch ka manager kaun hoga?",
                                  "Kaun sa mobile lena chahiye?"])
def test_questions_about_us_are_never_called_unrelated(said):
    assert not onboarding_bot.is_off_topic(said)


def test_the_note_is_written_in_every_language():
    for lang, messages in bot_messages.MESSAGES.items():
        assert "SBI CSP" in messages["off_topic"] and "Kiosk Operator" in messages["off_topic"], lang


# --- The AI calling agent's calls (Voxomos) -------------------------------------------

def _post_call(client, monkeypatch, body, secret="s3cret", sent=None):
    from src.config import settings
    monkeypatch.setattr(settings, "voxomos_webhook_secret", "s3cret")
    return client.post("/api/v1/calls/voxomos/webhook", json=body,
                       headers={"X-Webhook-Secret": sent if sent is not None else secret})


def test_the_call_webhook_refuses_without_the_secret(db, client, monkeypatch):
    assert _post_call(client, monkeypatch, {"phone": PHONE}, sent="wrong").status_code == 401
    from src.config import settings
    monkeypatch.setattr(settings, "voxomos_webhook_secret", "")
    r = client.post("/api/v1/calls/voxomos/webhook", json={"phone": PHONE}, headers={"X-Webhook-Secret": ""})
    assert r.status_code == 401, "no secret set means no call gets in"


def test_a_call_is_stored_as_a_chat_and_a_callback_time_becomes_the_outcome(db, client, monkeypatch):
    tap_campaign(db)
    say(db, SERVED_PIN)
    body = {"call_id": "vx-1", "phone": "919000000001", "status": "answered", "duration": "84",
            "transcript": "Agent: Namaste ji, main Eko se baat kar rahi hoon.\n"
                          "User: Haan boliye.\n"
                          "Agent: Aapne PIN bheja tha, kya documents upload kar payenge?\n"
                          "User: Abhi busy hoon, shaam 5 baje call karna."}
    r = _post_call(client, monkeypatch, body)
    assert r.status_code == 200 and r.json()["outcome"] == "busy_at_time"
    calls = client.get(f"/api/v1/inbox/conversations/{PHONE[1:]}/calls").json()
    assert len(calls) == 1
    c = calls[0]
    assert [t["speaker"] for t in c["turns"]] == ["agent", "candidate", "agent", "candidate"]
    assert c["outcome_label"] == "Call at specific time" and "shaam 5 baje" in c["outcome_reason"]
    assert conv(db).disposition == "busy_at_time" and conv(db).disposition_by == "ai_call"
    # Delivered again: updated, not doubled.
    _post_call(client, monkeypatch, body)
    assert len(client.get(f"/api/v1/inbox/conversations/{PHONE[1:]}/calls").json()) == 1


def test_an_unanswered_call_is_no_answer_and_voxomos_own_outcome_wins(db, client, monkeypatch):
    tap_campaign(db)
    r = _post_call(client, monkeypatch, {"call_id": "vx-2", "phone": PHONE, "status": "no_answer", "transcript": []})
    assert r.json()["outcome"] == "rnr_no_answer"
    r = _post_call(client, monkeypatch, {"call_id": "vx-3", "phone": PHONE, "outcome": "Documents pending",
                                         "transcript": [{"role": "assistant", "text": "Namaste"},
                                                        {"role": "user", "text": "haan bhejta hoon"}]})
    assert r.json()["outcome"] == "int_docs_pending"


def test_asking_for_our_kiosk_operators_contacts_is_a_trust_concern(db, client, monkeypatch):
    tap_campaign(db)
    r = _post_call(client, monkeypatch, {"call_id": "vx-4", "phone": PHONE, "transcript": [
        {"speaker": "agent", "text": "Hum aapko hamare Kiosk Operators se baat karwa sakte hain."},
        {"speaker": "customer", "text": "Haan, kisi operator se baat karwa do, unka number bhejo."}]})
    assert r.json()["outcome"] == "int_trust"


# --- Call outcomes read from WhatsApp itself (the user, 2026-11-06) -------------------

def _bot_message(db, status, hours_ago):
    from datetime import timedelta
    # Everything said so far happened before it.
    for m in db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == PHONE).all():
        m.created_at = inbox.now() - timedelta(hours=hours_ago + 2)
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="OUT", kind="text", body="Reminder",
                           status=status, sent_by="bot", created_at=inbox.now() - timedelta(hours=hours_ago)))
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(hours=hours_ago + 1)
    db.commit()


@pytest.mark.parametrize("status,hours,expected", [
    ("READ", 25, "rnr_no_answer"),            # read our nudge, no reply for a day
    ("DELIVERED", 25, "rnr_not_picked"),      # never opened it
    ("FAILED", 1, "unr_not_reachable"),       # it could not be delivered
    ("READ", 3, "int_in_bot_flow"),           # not a day yet: still in the questions
])
def test_a_chat_stopped_in_the_questions_shows_rnr_or_unreachable(db, client, status, hours, expected):
    from src.services import handover
    tap_campaign(db)
    _bot_message(db, status, hours)
    assert handover.current(conv(db))["key"] == expected
    cats = {c["key"]: c["count"] for c in client.get("/api/v1/inbox/dispositions/dashboard").json()["categories"]}
    if expected.startswith("rnr"):
        assert cats["rnr"] == 1
    if expected.startswith("unr"):
        assert cats["unreachable"] == 1


def test_a_reply_after_our_message_or_a_clearer_step_keeps_its_outcome(db):
    from datetime import timedelta
    from src.services import handover
    tap_campaign(db)
    _bot_message(db, "READ", 30)
    c = conv(db)
    c.last_inbound_at = inbox.now()                   # they wrote back since
    db.commit()
    assert handover.current(conv(db))["key"] == "int_in_bot_flow"
    # Waiting on documents is clearer than "No answer": that step's outcome stays.
    c = conv(db)
    c.bot_step = onboarding_bot.AWAIT_DOCS
    db.commit()
    _bot_message(db, "READ", 30)
    assert handover.current(conv(db))["key"] == "int_docs_pending"


# --- The bot coach (Claude proposes, the admin accepts, the bot stays fixed) ---------

def _coach_answer(**parts):
    import json as _json
    return _json.dumps({"summary": "People answer within a few hours.", **parts})


def test_the_coach_brief_carries_no_names_or_numbers(db):
    from src.models.inbox import AttentionTicket
    from src.services import bot_coach
    tap_campaign(db)
    db.add(AttentionTicket(phone=PHONE, question="Ravi here, call 9876543210 or ravi@x.com, kitna kamai?",
                           raised_via="bot"))
    db.commit()
    text = bot_coach.brief(db)
    assert "9876543210" not in text and "ravi@x.com" not in text and "Ravi" not in text
    assert "[number]" in text and "eko_answers" in text


def test_coach_parent_emits_redacted_typed_task_and_ingests_one_external_result(db):
    from src.services import bot_coach, learning_loop, template_workers

    task = bot_coach.content_task(db)
    assert task.parent_agent == "bot_coach"
    assert task.worker_type is template_workers.WorkerType.BOT_COACH_CONTENT
    assert task.attempt == task.max_attempts == 1
    assert "EVIDENCE (JSON)" in task.input.prompt
    assert "9876543210" not in task.input.prompt

    from src.services import onboarding_bot as bot
    answer = _coach_answer(nudge_timing=[{"step": bot.AWAIT_PIN, "hours": 3, "why": "synthetic evidence"}])
    result = bot_coach.ingest_worker_result(db, {"worker_task_id": task.task_id, "raw_response": answer})
    assert result["kept"] == 1
    assert len([p for p in learning_loop.proposals(db) if p["agent"] == "bot_coach"]) == 1


def test_coach_worker_failure_and_invalid_output_do_not_create_proposals(db):
    from src.services import bot_coach, learning_loop

    with pytest.raises(RuntimeError, match="provider worker failed"):
        bot_coach.ingest_worker_result(db, {"worker_task_id": "task-fail", "worker_error": "timeout"})
    with pytest.raises(ValueError):
        bot_coach.ingest_worker_result(db, {"worker_task_id": "task-invalid", "raw_response": "not-json"})
    with pytest.raises(ValueError, match="proposal objects"):
        bot_coach.ingest_worker_result(db, {"worker_task_id": "task-shape", "raw_response": '{"nudge_timing":[3]}'})
    assert not [p for p in learning_loop.proposals(db) if p["agent"] == "bot_coach"]


def test_the_coach_proposals_are_checked_before_the_admin_sees_them(db):
    from src.services import bot_coach, learning_loop
    from src.services import onboarding_bot as bot
    out = bot_coach.ingest(db, _coach_answer(
        nudge_timing=[{"step": bot.AWAIT_PIN, "hours": 3, "why": "Most answer after 2-4 h."},
                      {"step": bot.AWAIT_PIN, "hours": 30}],
        nudge_variant=[{"purpose": "bot_nudge", "language": "hinglish", "text": "Koi jaldi nahi ji, jab samay mile tab bas ek jawab bhej dijiye."},
                       {"purpose": "bot_nudge", "language": "hinglish", "text": "Guaranteed income milegi, abhi judiye!"},
                       {"purpose": "nonsense", "language": "en", "text": "Hello there, any update for us?"}],
        faq_link=[{"question": "fees kitni lagti hai apply karne ki", "faq_id": "fees"},
                  {"question": "kuch bhi", "faq_id": "made_up"}]))
    assert out["kept"] == 3 and len(out["dropped"]) == 4
    kinds = sorted(p["kind"] for p in learning_loop.proposals(db) if p["agent"] == "bot_coach")
    assert kinds == ["faq_link", "nudge_timing", "nudge_variant"]


def test_accepted_coach_changes_are_used_word_for_word_and_can_be_undone(db):
    from src.services import bot_coach, eko_knowledge, faq_learning, learning_loop
    from src.services import onboarding_bot as bot
    bot_coach.ingest(db, _coach_answer(
        nudge_timing=[{"step": bot.AWAIT_PIN, "hours": 3}],
        nudge_variant=[{"purpose": "bot_nudge", "language": "hinglish", "text": "Koi jaldi nahi ji, jab samay mile tab bas ek jawab bhej dijiye."}],
        faq_link=[{"question": "fees kitni lagti hai apply karne ki", "faq_id": "fees"}]))
    for p in learning_loop.proposals(db):
        learning_loop.accept(db, p["id"], "mansi")
    assert learning_loop.nudge_delay(db, bot.AWAIT_PIN).total_seconds() == 3 * 3600
    assert learning_loop.nudge_delay(db, bot.AWAIT_EDUCATION).total_seconds() == 3600
    base = learning_loop.base_text("bot_nudge", "hinglish")
    turns = [learning_loop.pick(db, "bot_nudge", "hinglish", base, n) for n in range(4)]
    assert turns == [base, turns[1], base, turns[1]] and turns[1].startswith("Koi jaldi nahi")
    assert "fees kitni lagti hai apply karne ki" in faq_learning.taught(db)["fees"]
    link = next(p for p in learning_loop.state(db)["accepted"] if p["kind"] == "faq_link")
    learning_loop.undo(db, link["id"], "mansi")
    assert "fees kitni lagti hai apply karne ki" not in faq_learning.taught(db).get("fees", [])
    assert learning_loop.state(db)["coach_runs"][0]["kept"] == 3


def test_a_reminder_sent_at_an_accepted_timing_is_counted(db):
    from src.services import bot_coach, learning_loop
    from src.services import onboarding_bot as bot
    tap_campaign(db)
    say(db, SERVED_PIN)          # the bot asks about education, and they go quiet
    assert conv(db).bot_step == bot.AWAIT_EDUCATION
    bot_coach.ingest(db, _coach_answer(nudge_timing=[{"step": bot.AWAIT_EDUCATION, "hours": 2}]))
    timing = learning_loop.accept(db, learning_loop.proposals(db)[0]["id"], "mansi")
    assert nudges.tick(db, _hours_later(1.1)) == 0
    assert nudges.tick(db, _hours_later(2.1)) == 1
    db.commit()
    assert learning_loop.usage_counts(db)["counts"][timing["id"]]["n"] == 1


def test_the_coach_switched_off_takes_nothing_in(db):
    from src.services import agent_controls, bot_coach, learning_loop
    from src.services import onboarding_bot as bot
    agent_controls.set_agent(db, "bot_coach", False, "mansi")
    out = bot_coach.ingest(db, _coach_answer(nudge_timing=[{"step": bot.AWAIT_PIN, "hours": 3}]))
    assert out["kept"] == 0 and not [p for p in learning_loop.proposals(db) if p["agent"] == "bot_coach"]



# --- Utility wording (v2) of the nudges (the user, 2026-11-10) -------------------------

def test_the_utility_wording_is_its_own_template_and_never_goes_in_as_marketing(db, monkeypatch):
    from src.services import nudge_templates, whatsapp_service
    asked = []

    def fake_submit(self, template, category="MARKETING"):
        asked.append((template.meta_template_name, category))
        if len(asked) == 2:
            return {"status": "failed", "error": "Template category doesn't match: The category UTILITY doesn't match "
                                                 "the one that's already associated with this template, MARKETING."}
        template.status, template.category = "PENDING", category
        return {"status": "success"}

    monkeypatch.setattr(whatsapp_service.WhatsAppTemplateSubmissionService, "submit", fake_submit)
    out = nudge_templates.submit(db, "missed_you_v2", "admin@eko.co.in")
    assert len(out) == len(nudge_messages.UTILITY_TEXT["missed_you"]) == 7, "only the languages it is written in"
    assert {c for _, c in asked} == {"UTILITY"}, "never resubmitted as Marketing"
    assert asked[0][0] == "eko_nudge_missed_you_v2"
    assert "not Utility" in out[1]["error"]


def test_the_bot_sends_the_v2_template_only_once_meta_approved_it_as_utility(db):
    from src.models.whatsapp import WhatsAppTemplate
    from src.services import nudge_templates
    def row(name, meta, category, status="APPROVED"):
        db.add(WhatsAppTemplate(template_id=uuid.uuid4().hex, name=name, status=status, meta_template_name=meta,
                                language_code="hi", body=meta, origin="nudge", category=category))
        db.commit()
    row("nudge_missed_you_hi", "eko_nudge_missed_you", "MARKETING")
    assert nudge_templates.approved(db, "missed_you", "hi").meta_template_name == "eko_nudge_missed_you"
    row("nudge_missed_you_v2_hi", "eko_nudge_missed_you_v2", "MARKETING")
    assert nudge_templates.approved(db, "missed_you", "hi").meta_template_name == "eko_nudge_missed_you",         "a v2 Meta filed as Marketing is no better"
    t = db.query(WhatsAppTemplate).filter_by(name="nudge_missed_you_v2_hi").one()
    t.category = "UTILITY"
    db.commit()
    assert nudge_templates.approved(db, "missed_you", "hi").meta_template_name == "eko_nudge_missed_you_v2"


def test_the_utility_wording_sells_nothing():
    from src.services import eko_knowledge
    for purpose, texts in nudge_messages.UTILITY_TEXT.items():
        assert purpose in nudge_messages.PURPOSES and purpose not in ("lower_investment", "other_options")
        for v, text in texts.items():
            assert not eko_knowledge.vocabulary_problems(text), (purpose, v)
            assert "{" not in text and len(text) < 1024


# --- ESAF for those who cannot invest for SBI (11 Nov 2026) ------------------------------------

def test_cannot_invest_leads_to_esaf_and_a_yes_reaches_the_team(db, client, team_mail):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")
    assert conv(db).bot_step == onboarding_bot.ESAF_OFFERED
    tap(db, "esaf:yes")
    body, buttons = StubMeta.sent[-1][2], StubMeta.sent[-1][3]
    assert body == bot_messages.MESSAGES["en"]["esaf_details"]
    assert "₹2,100" in body and "₹1,300 + GST" in body and [b["id"] for b in buttons] == ["esafgo:yes", "esafgo:no"]
    tap(db, "esafgo:yes")
    c = conv(db)
    # 12 Nov 2026: then ESAF's documents and "Do you have them?", as in the SBI flow.
    body, buttons = StubMeta.sent[-1][2], StubMeta.sent[-1][3]
    assert "Bank proof in your name" in body and "Your photo at your shop" in body and "CIBIL" not in body
    assert [b["id"] for b in buttons] == ["docs:yes", "docs:no"]
    assert c.bot_step == onboarding_bot.AWAIT_DOCS and (c.bot_data or {}).get("esaf") is True
    assert c.disposition == "int_esaf" and c.disposition_by == "bot"
    task = [f for f in _followups(db) if f.purpose == "esaf_call"]
    assert len(task) == 1
    # Yes: the upload link, to a page that asks for ESAF's documents only.
    tap(db, "docs:yes")
    assert StubMeta.sent[-1][0] == "link"
    token = conv(db).upload_token
    page = client.get(f"/onboard/{token}").text
    assert "esaf_shop_photo" in page and "cibil" not in page and '"esaf": true' in page
    files = f"/onboard/{token}/files"
    assert client.post(files, data={"doc_type": "cibil"}, files={"file": ("c.pdf", PDF)}).status_code == 400
    for d in onboarding_bot.ESAF_DOCUMENTS[:-1]:
        assert client.post(files, data={"doc_type": d["key"]}, files={"file": ("a.pdf", PDF)}).status_code == 200
    assert client.post(f"/onboard/{token}/submit").status_code == 400          # the education certificate is missing
    client.post(files, data={"doc_type": "esaf_edu"}, files={"file": ("e.pdf", PDF)})
    assert client.post(f"/onboard/{token}/submit").json() == {"status": "submitted"}
    c = conv(db)
    # Submitted: stays with our team for ESAF, not handed to SBI's Eko Acquisition.
    assert c.bot_step == onboarding_bot.SUBMITTED and c.disposition == "int_esaf"
    assert StubMeta.sent[-1][2] == onboarding_bot.THANKS
    # On the journey, in plain words.
    j = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/journey").json()
    whats = [s["what"] for s in j["steps"] if s["what"]]
    assert "Wanted to know about ESAF" in whats


def test_saying_it_must_be_free_before_the_education_question_leads_to_esaf(db):
    # TKT-00051, 20 Nov 2026: three bad PINs, then "if it is not free, don't contact me". It went to a
    # person and was never offered ESAF Small Finance Bank, which needs no investment.
    tap_campaign(db)
    for bad in ("abc", "xyz", "nope"):
        say(db, bad)
    assert conv(db).bot_step == onboarding_bot.HANDOVER
    say(db, "Free ma na hoy to Mane koi contact na krta")
    c = conv(db)
    body, buttons = StubMeta.sent[-1][2], StubMeta.sent[-1][3]
    assert c.bot_step == onboarding_bot.AWAIT_EDUCATION and (c.bot_data or {}).get("esaf_pending") is True
    assert "ESAF Small Finance Bank" in body and "₹2,100" in body and "₹1,300 + GST" in body
    assert [b["id"] for b in buttons] == ["edu:12", "edu:grad", "edu:other"]
    qualify(db, "grad")
    c = conv(db)
    assert c.bot_step == onboarding_bot.ESAF_OFFERED and c.bot_data["education"] == "grad"
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["en"]["esaf_offer"]
    assert c.disposition == "ni_investment"


def test_saying_they_have_no_money_after_the_education_offers_esaf_at_once(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    assert conv(db).bot_step == onboarding_bot.AWAIT_INVEST
    say(db, "mere paas itne paise nahi hain")
    assert conv(db).bot_step == onboarding_bot.ESAF_OFFERED
    # Written in Hinglish, so answered in it.
    assert StubMeta.sent[-1][2] == bot_messages.HINGLISH["esaf_offer"]


def test_cannot_afford_is_heard_but_a_question_about_fees_is_not():
    for said in ("Free ma na hoy to Mane koi contact na krta", "free nahi hai to mat karo", "free ho to hi karunga",
                 "5 lakh nahi hai", "પૈસા નથી", "पैसे नहीं हैं", "I can't afford it"):
        assert onboarding_bot.cannot_afford(said), said
    for said in ("Free che?", "free hai to batao?", "fees kitni hai?", "Interested", "haan"):
        assert not onboarding_bot.cannot_afford(said), said


def test_the_fees_answer_names_esaf_small_finance_bank_and_its_fees():
    from src.services import eko_knowledge
    for lang in ("hinglish", "en", "hi", "gu", "pa"):
        text = eko_knowledge.answer("fees", lang)
        assert "ESAF Small Finance Bank" in text and "₹2,100" in text and "₹1,300 + GST" in text and "₹3–5" in text
        assert not eko_knowledge.vocabulary_problems(text), (lang, text)


def test_someone_who_said_yes_to_esaf_before_the_documents_step_gets_it_on_their_next_message(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")
    c = conv(db)
    c.bot_step, c.bot_data = onboarding_bot.ESAF_INTERESTED, {**(c.bot_data or {}), "esaf": True}
    db.commit()
    say(db, "ok")
    assert conv(db).bot_step == onboarding_bot.AWAIT_DOCS
    assert "Bank proof in your name" in StubMeta.sent[-1][2]


def test_esaf_is_offered_in_their_language_and_an_unclear_answer_asks_again(db):
    tap_campaign(db, lang="gu")
    say(db, SERVED_PIN)
    qualify(db)
    tap(db, "invest:no")
    assert StubMeta.sent[-1][2] == bot_messages.MESSAGES["gu"]["esaf_offer"]
    say(db, "hmm")
    assert bot_messages.MESSAGES["gu"]["esaf_offer"] in StubMeta.sent[-1][2]
    assert [b["id"] for b in StubMeta.sent[-1][3]] == ["esaf:yes", "esaf:no"]
    assert conv(db).bot_step == onboarding_bot.ESAF_OFFERED


def test_esaf_messages_exist_in_every_language_we_campaign_in():
    for lang in ("en", "hi", "gu", "pa", "mr", "bn"):
        for key in ("esaf_offer", "esaf_details", "esaf_yes", "esaf_no"):
            assert key in bot_messages.MESSAGES[lang], (lang, key)
        assert "₹2,100" in bot_messages.MESSAGES[lang]["esaf_details"]
    for key in ("esaf_offer", "esaf_details", "esaf_yes", "esaf_no"):
        assert key in bot_messages.HINGLISH


# --- Documents sent in the chat (15 Nov 2026) ----------------------------------------------------

@pytest.mark.parametrize("text, hint, key", [
    ("GOVERNMENT OF INDIA\nRavi Kumar\nDOB: 01/01/1990\n2345 6789 0123\nMera Aadhaar, Meri Pehchaan", "", "aadhaar"),
    ("INCOME TAX DEPARTMENT  GOVT. OF INDIA\nPermanent Account Number\nABCDE1234F", "", "pan"),
    ("ELECTION COMMISSION OF INDIA\nELECTOR PHOTO IDENTITY CARD", "", "voter_dl"),
    ("State Bank of India\nIFSC: SBIN0000123\nPassbook", "", "bank"),
    ("Gujarat Secondary and Higher Secondary Education Board\nHigher Secondary Certificate", "", "edu_12"),
    ("Saurashtra University\nBachelor of Commerce", "", "edu_higher"),
    ("", "", "photo"),
    ("a long page of words that names no document we know of at all, a shop bill perhaps", "", None),
    ("scan", "aadhar card.pdf", "aadhaar"),
])
def test_a_document_is_recognised_from_its_words(text, hint, key):
    from src.services import chat_documents
    assert chat_documents.classify(text, hint, is_image=True) == key


def _chat_file(db, tmp_path, name="a.jpg"):
    """A photo the person sent, already downloaded, as fetch_media leaves it."""
    path = tmp_path / name
    path.write_bytes(b"\xff\xd8\xff" + b"0" * 100)
    msg = inbound(db, "image", image={"id": f"media-{name}", "mime_type": "image/jpeg"})
    msg.payload = {**(msg.payload or {}), "stored": str(path), "mime_type": "image/jpeg"}
    db.commit()
    return msg


@pytest.mark.parametrize("esaf, expected", [(False, "aadhaar"), (True, "esaf_bank")])
def test_chat_document_reader_uses_metadata_worker_without_raw_ocr_or_extra_send(
        db, tmp_path, monkeypatch, esaf, expected):
    from src.services import chat_documents, template_workers
    tap_campaign(db)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "esaf": esaf}
    db.commit()
    msg = _chat_file(db, tmp_path, "bank.jpg" if esaf else "aadhaar.jpg")
    ocr_calls, worker_calls = [], []
    original_execute = template_workers.execute

    def read(path, mime):
        ocr_calls.append((path, mime))
        return "IFSC passbook" if esaf else "Government of India Aadhaar"

    def capture(task, handler):
        if task.worker_type is template_workers.WorkerType.DOCUMENT_KEY_NORMALIZATION:
            worker_calls.append((task.parent_agent, task.input.model_dump()))
        return original_execute(task, handler)

    monkeypatch.setattr(template_workers, "execute", capture)
    before_sends = len(StubMeta.sent)
    assert chat_documents.process(db, msg, read=read) == expected
    assert len(ocr_calls) == len(worker_calls) == 1
    parent, data = worker_calls[0]
    assert parent == "chat_document_reader"
    assert set(data) == {"phone", "message_id", "document_key", "esaf_program"}
    assert data["phone"] == PHONE and data["message_id"] == msg.message_id
    assert data["document_key"] == ("bank" if esaf else "aadhaar") and data["esaf_program"] is esaf
    assert db.query(OnboardingDocument).filter_by(phone=PHONE, doc_type=expected).count() == 1
    assert len(StubMeta.sent) == before_sends


def test_documents_sent_in_the_chat_are_filed_by_name_and_once_all_are_in_they_are_thanked(db, tmp_path, monkeypatch):
    import os
    from src.services import chat_documents, documents_report
    reported = []
    monkeypatch.setattr(documents_report, "send", lambda phone, url: reported.append(phone) or True)
    tap_campaign(db)
    say(db, SERVED_PIN)
    asked = len(StubMeta.sent)
    texts = {"aadhaar.jpg": "GOVERNMENT OF INDIA 2345 6789 0123 Aadhaar",
             "pan.jpg": "INCOME TAX DEPARTMENT ABCDE1234F", "photo.jpg": ""}
    m1 = _chat_file(db, tmp_path, "aadhaar.jpg")
    assert len(StubMeta.sent) == asked                       # the bot does not answer a file with its next question
    read = lambda path, mime: texts[os.path.basename(path)]   # noqa: E731
    assert chat_documents.process(db, m1, read=read) == "aadhaar"
    docs = {d.doc_type: d for d in db.query(OnboardingDocument).all()}
    assert docs["aadhaar"].original_name == "Aadhaar Card.jpg"
    # The same document again: the first stays.
    again = _chat_file(db, tmp_path, "aadhaar.jpg")
    assert chat_documents.process(db, again, read=read) is None and db.query(OnboardingDocument).count() == 1
    assert conv(db).documents_submitted_at is None
    for name in ("pan.jpg", "photo.jpg"):
        chat_documents.process(db, _chat_file(db, tmp_path, name), read=read)
    c = conv(db)
    # Every required document is in: thanked once, the bot's questions stop, the team is told.
    assert c.documents_submitted_at is not None and c.bot_step == onboarding_bot.SUBMITTED
    assert StubMeta.sent[-1][2] == onboarding_bot.THANKS
    assert reported == [PHONE]
    assert {d.doc_type for d in db.query(OnboardingDocument).all()} == {"aadhaar", "pan", "photo"}


def test_a_file_that_is_no_document_is_left_for_a_person(db, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    msg = _chat_file(db, tmp_path, "bill.jpg")
    assert chat_documents.process(db, msg, read=lambda p, m: "Invoice total amount payable thank you for shopping") is None
    c = conv(db)
    assert c.needs_attention and "could not recognise" in c.attention_reason
    assert db.query(OnboardingDocument).count() == 0


# --- 18 Nov 2026: a ticket for uploaded documents; a call that changes the programme --------

def test_uploaded_documents_raise_a_ticket(db, client):
    from src.services import tickets
    tap_campaign(db)
    c = conv(db)
    onboarding_bot.documents_submitted(db, c)
    db.commit()
    t = tickets.open_ticket(db, PHONE)
    assert t is not None and t.raised_via == "bot" and "Documents uploaded (SBI)" in t.question
    assert conv(db).needs_attention


def test_a_call_moves_them_between_sbi_and_esaf(db, client, monkeypatch):
    from src.services import handover
    tap_campaign(db)
    say(db, SERVED_PIN)
    assert handover.programme(conv(db)) == "sbi"
    asked = {"call_id": "vx-p1", "phone": "919000000001", "status": "answered",
             "transcript": "Agent: ESAF ke baare mein jaanna chahenge?\nUser: ESAF kya hai?"}
    assert _post_call(client, monkeypatch, asked).json()["outcome"] != "int_esaf", "a question is not a choice"
    chose = {"call_id": "vx-p2", "phone": "919000000001", "status": "answered",
             "transcript": "Agent: SBI ke liye 3 se 5 lakh lagte hain.\n"
                           "User: Itna nahi hai. Mujhe ESAF karna hai."}
    r = _post_call(client, monkeypatch, chose)
    assert r.json()["outcome"] == "int_esaf"
    c = conv(db)
    assert c.disposition == "int_esaf" and c.disposition_by == "ai_call" and onboarding_bot.is_esaf(c)
    assert [d["key"] for d in onboarding_bot.documents_for(c)] == [d["key"] for d in onboarding_bot.ESAF_DOCUMENTS]
    back = {"call_id": "vx-p3", "phone": "919000000001", "status": "answered",
            "transcript": "User: Paise ka intezaam ho gaya, SBI wala hi karunga."}
    assert _post_call(client, monkeypatch, back).json()["outcome"] == "int_sbi"
    c = conv(db)
    assert c.disposition == "int_sbi" and not onboarding_bot.is_esaf(c)
    # Saying the programme they are already in changes nothing of its own.
    same = {"call_id": "vx-p4", "phone": "919000000001", "status": "answered",
            "transcript": "User: Haan SBI hi karna hai."}
    assert _post_call(client, monkeypatch, same).json()["outcome"] != "int_sbi" or conv(db).disposition == "int_sbi"


def test_a_person_choosing_esaf_or_sbi_moves_the_programme_too(db, client):
    from src.services import handover
    tap_campaign(db)
    c = conv(db)
    handover.record(db, c, "int_esaf", "team.member@eko.co.in")
    assert onboarding_bot.is_esaf(c)
    c.bot_data = {**c.bot_data, "can_invest": False}
    handover.record(db, c, "int_sbi", "team.member@eko.co.in")
    assert not onboarding_bot.is_esaf(c) and c.bot_data.get("can_invest") is None


@pytest.mark.parametrize("words, first_person, want", [
    ("Mujhe ESAF karna hai", False, "esaf"),
    ("SBI nahi, ESAF theek hai", False, "esaf"),
    ("ESAF nahi chahiye, SBI wala hi lunga", False, "sbi"),
    ("I want to go with SBI", False, "sbi"),
    ("ESAF kya hai?", False, None),
    ("SBI aur ESAF dono ke baare mein batao", False, None),
    ("Aap ESAF mein interested hain", True, None),     # the caller, in a recording: not first person
    ("Haan mujhe ESAF chahiye", True, "esaf"),
])
def test_the_programme_rules(words, first_person, want):
    from src.services import call_programme
    assert call_programme.statement(words, first_person) == want


# --- 19 Nov 2026: Haryana and Punjab breakdown videos; Claude CLI answers new questions ----

def _state_campaign(db, state, name="CSP Nov 18"):
    """A campaign whose template names no state, sent to a shop in this state (the CSPs near DCs campaigns)."""
    from src.models import Business
    template_id, campaign_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=template_id, name="csp_hi", body="Namaste {{1}}", language_code="hi",
                            buttons=campaign_buttons.quick_replies("hi")))
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name=name, template_id=template_id,
                            data_source_type="scraped", status="COMPLETED", total_contacts=1))
    bid = uuid.uuid4().hex[:16]
    db.add(Business(business_id=bid, job_id="J1", name="Shop", phone=PHONE, category="Kiosk", state=state,
                    source_query="q", dedup_key=f"k-{bid}"))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id, business_id=bid,
                                     phone=PHONE, status="READ", provider_message_id="wamid.state"))
    db.commit()


def test_each_state_campaign_gets_its_own_breakdown_video(db):
    tap_campaign(db)
    c = conv(db)
    assert onboarding_bot.invest_video_for(db, c) == "en"                             # chatting in English
    assert onboarding_bot.invest_video_for(db, c, "ਨਿਵੇਸ਼ ਕਿੰਨਾ ਹੈ?") == "punjab"       # asked in Punjabi
    _state_campaign(db, "Haryana")
    assert onboarding_bot.campaign_state(db, PHONE) == "haryana"
    assert onboarding_bot.invest_video_for(db, c, "kitna invest lagega") == "haryana"


def test_a_punjab_campaign_lead_gets_the_punjab_video_before_the_question(db, tmp_path, monkeypatch):
    path = tmp_path / "investment_punjab.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 1000)
    monkeypatch.setitem(onboarding_bot.INVEST_VIDEOS, "punjab", str(path))
    monkeypatch.setattr(onboarding_bot, "_upload_in_background", lambda *a: None)
    onboarding_bot.upload_invest_video(str(path), db=db, video="punjab")
    _state_campaign(db, "Punjab")
    tap_campaign(db, lang="en")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    (k1, _caption), (k2, _q) = _sent_kinds(count)[:2]
    assert k1 == "video" and k2 == "buttons"
    video = db.query(WhatsAppMessage).filter_by(phone=PHONE, kind="video").one()
    assert video.payload["video"] == "punjab"



@pytest.mark.parametrize("lang", ["hi", "en"])
def test_hindi_and_english_leads_get_their_own_breakdown_video(db, tmp_path, monkeypatch, lang):
    """12 Dec 2026: outside Gujarat, Punjab and Haryana, the video in the language they chat in."""
    path = tmp_path / f"investment_{lang}.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 1000)
    monkeypatch.setitem(onboarding_bot.INVEST_VIDEOS, lang, str(path))
    monkeypatch.setattr(onboarding_bot, "_upload_in_background", lambda *a: None)
    onboarding_bot.upload_invest_video(str(path), db=db, video=lang)
    tap_campaign(db, lang=lang)
    say(db, SERVED_PIN)
    assert onboarding_bot.invest_video_for(db, conv(db)) == lang
    count = len(StubMeta.sent)
    qualify(db)
    (k1, _caption), (k2, _q) = _sent_kinds(count)[:2]
    assert k1 == "video" and k2 == "buttons"
    assert db.query(WhatsAppMessage).filter_by(phone=PHONE, kind="video").one().payload["video"] == lang


def test_without_the_hindi_file_the_text_breakdown_goes(db, tmp_path, monkeypatch):
    monkeypatch.setitem(onboarding_bot.INVEST_VIDEOS, "hi", str(tmp_path / "missing.mp4"))
    tap_campaign(db, lang="hi")
    say(db, SERVED_PIN)
    count = len(StubMeta.sent)
    qualify(db)
    assert "video" not in [k for k, _b in _sent_kinds(count)]

def _claude_json(**kw):
    import json
    return json.dumps({"result": json.dumps(kw)})


def test_claude_answers_a_new_question_and_the_bot_learns_it(db, client):
    from src.services import claude_answers, learning_loop, tickets
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    c = conv(db)
    assert c.needs_attention and c.bot_data["claude_ask"]["state"] == "waiting"
    waiting = claude_answers.pending(db)
    assert len(waiting) == 1 and "Sunday" in waiting[0]["prompt"] and "commission" in waiting[0]["prompt"]
    worker_task = waiting[0]["worker_task"]
    assert worker_task["parent_agent"] == "claude_answers"
    assert worker_task["worker_type"] == "claude_answer_content"
    assert worker_task["input"]["ask_id"] == waiting[0]["id"]
    assert worker_task["input"]["prompt"] == waiting[0]["prompt"]
    assert worker_task["input"]["timeout_seconds"] == 180
    count = len(StubMeta.sent)
    done = claude_answers.ingest(db, waiting[0]["id"], _claude_json(
        can_answer=True, answer="Haan ji, Sunday ko bhi aap humein WhatsApp par likh sakte hain.",
        answer_en="Yes, you can write to us on WhatsApp on Sunday too.",
        answer_hi="हाँ जी, रविवार को भी आप हमें WhatsApp पर लिख सकते हैं।",
        answer_hinglish="Haan ji, Sunday ko bhi aap humein WhatsApp par likh sakte hain."))
    assert done["done"] and done["draft"]
    # Claude never sends by itself (SBI audit AGM-F07): a draft waits for the team.
    assert _sent_kinds(count) == []
    c = conv(db)
    assert c.needs_attention and c.bot_data["claude_ask"]["state"] == "draft"
    workers = c.bot_data["claude_ask"]["orchestration"]["workers"]
    assert workers["claude_answer_content"]["status"] == "succeeded"
    assert workers["claude_answer_validation"]["status"] == "succeeded"
    # Repeated result delivery cannot replace an existing draft or send it.
    repeated = claude_answers.ingest(db, waiting[0]["id"], _claude_json(can_answer=True, answer="Replacement"))
    assert not repeated["done"] and "no longer waiting" in repeated["why"]
    assert conv(db).bot_data["claude_ask"]["answer"] == "Haan ji, Sunday ko bhi aap humein WhatsApp par likh sakte hain."
    assert not any(p["kind"] == "claude_answer" for p in learning_loop._load(db).get("accepted", []))
    r = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/claude-draft/send", json={})
    assert r.status_code == 200 and r.json()["edited"] is False
    assert any("Sunday ko bhi aap" in b for _k, b in _sent_kinds(count))
    c = conv(db)
    assert not c.needs_attention and c.attention_resolved_by == "admin@eko.co.in"
    t = tickets.history(db, status="resolved")[0]
    assert not t["resolved_by_claude"] and "Sunday" in t["bot_answer"]
    entry = next(p for p in learning_loop._load(db)["accepted"] if p["kind"] == "claude_answer")
    assert entry["accepted_by"] == "admin@eko.co.in" and entry["drafted_by"] == "Claude CLI"
    # Asked again in other words: the bot answers it itself, with no call to Claude.
    c.bot_data = {k: v for k, v in c.bot_data.items() if k not in ("fallback_at", "fallback_streak")}
    db.commit()
    count = len(StubMeta.sent)
    say(db, "Sunday ko bhi aap log baat karte ho kya?")
    assert any("Sunday ko bhi aap" in b for _k, b in _sent_kinds(count))
    assert not conv(db).needs_attention and claude_answers.pending(db) == []


def test_the_team_edits_or_discards_claudes_draft(db, client):
    from src.services import claude_answers, learning_loop
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    digits = PHONE.lstrip("+")
    claude_answers.ingest(db, claude_answers.pending(db)[0]["id"], _claude_json(
        can_answer=True, answer="Haan ji, Sunday ko bhi likh sakte hain.", answer_en="Yes, write on Sunday too."))
    # An edit that breaks Eko's word rules is refused, and nothing goes out.
    count = len(StubMeta.sent)
    r = client.post(f"/api/v1/inbox/conversations/{digits}/claude-draft/send", json={"text": "Zero investment hai!"})
    assert r.status_code == 409 and "word rules" in r.json()["detail"] and _sent_kinds(count) == []
    r = client.post(f"/api/v1/inbox/conversations/{digits}/claude-draft/send",
                    json={"text": "Haan ji, Sunday ko bhi WhatsApp par likhiye, hum jawab denge."})
    assert r.json()["edited"] is True
    assert [b for _k, b in _sent_kinds(count)] == ["Haan ji, Sunday ko bhi WhatsApp par likhiye, hum jawab denge."]
    entry = next(p for p in learning_loop._load(db)["accepted"] if p["kind"] == "claude_answer")
    assert list(entry["answers"].values()) == ["Haan ji, Sunday ko bhi WhatsApp par likhiye, hum jawab denge."]
    assert client.post(f"/api/v1/inbox/conversations/{digits}/claude-draft/send", json={}).status_code == 409

    # Discarded: nothing sent, nothing learned, the ticket stays with the team.
    say(db, "Kya aap holiday par bhi kaam karte ho?")
    waiting = claude_answers.pending(db)
    claude_answers.ingest(db, waiting[0]["id"], _claude_json(can_answer=True, answer="Haan ji, holiday par bhi."))
    count = len(StubMeta.sent)
    assert client.post(f"/api/v1/inbox/conversations/{digits}/claude-draft/discard").status_code == 200
    assert _sent_kinds(count) == [] and conv(db).needs_attention
    assert conv(db).bot_data["claude_ask"]["state"] == "left"


def test_an_answer_that_breaks_ekos_word_rules_is_not_sent(db, client):
    from src.services import claude_answers
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    ask_id = claude_answers.pending(db)[0]["id"]
    count = len(StubMeta.sent)
    done = claude_answers.ingest(db, ask_id, _claude_json(can_answer=True, answer="Zero investment, mini bank kholiye!"))
    assert not done["done"] and "word rules" in done["why"]
    assert _sent_kinds(count) == [] and conv(db).needs_attention
    assert conv(db).bot_data["claude_ask"]["orchestration"]["status"] == "left"
    assert conv(db).bot_data["claude_ask"]["orchestration"]["workers"]["claude_answer_validation"]["status"] == "succeeded"
    assert claude_answers.ingest(db, ask_id, _claude_json(can_answer=False, why="needs a person"))["done"] is False


def test_claude_is_not_asked_when_switched_off(db, client):
    from src.services import agent_controls, claude_answers
    agent_controls.set_agent(db, "claude_answers", False, "admin@eko.co.in") if hasattr(agent_controls, "set_agent") else None
    if not hasattr(agent_controls, "set_agent"):
        pytest.skip("no setter")
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    assert "claude_ask" not in (conv(db).bot_data or {}) and claude_answers.pending(db) == []


def test_a_question_is_answered_in_the_language_it_was_asked_in(db):
    """19 Nov 2026: "who are you?" after a Gujarati campaign is answered in English, not Gujarati."""
    _gujarat_campaign(db)
    tap_campaign(db, lang="gu")
    count = len(StubMeta.sent)
    say(db, "Who are you?")
    sent = " ".join(b for _k, b in _sent_kinds(count))
    assert not re.search(r"[\u0A80-\u0AFF]", sent), "no Gujarati letters in the answer"
    assert re.search(r"[A-Za-z]{4,}", sent)
    assert conv(db).bot_data["lang"] == "en"


@pytest.mark.parametrize("asked", ["who are you?", "Who is this?", "Aap kaun ho?", "what is eko", "tame kon cho?"])
def test_who_are_you_is_answered_from_ekos_faq(asked):
    """19 Nov 2026: "who are you?" went to the team; Eko's own answer covers it."""
    from src.services import eko_knowledge
    assert eko_knowledge.match(asked)[:1] == ["real"]


def test_a_learned_answer_missing_in_their_language_goes_back_to_claude(db, client):
    """19 Nov 2026: never the wrong language; Claude's new version joins the learned answer."""
    from src.services import claude_answers, learning_loop
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    ask_id = claude_answers.pending(db)[0]["id"]
    claude_answers.ingest(db, ask_id, _claude_json(can_answer=True, answer="Haan ji, Sunday ko bhi likh sakte hain.",
                                                   answer_en="Yes, you can write on Sunday too."))
    claude_answers.send_draft(db, conv(db), "admin@eko.co.in")
    entry = [p for p in learning_loop._load(db)["accepted"] if p["kind"] == "claude_answer"][0]
    # No Gujarati version: nothing to reuse (no English sent instead).
    assert claude_answers.answer_in(entry, "gu") == "" and claude_answers.answer_in(entry, "en")
    # Asked again for Gujarati: Claude's reply joins the same learned answer.
    c = conv(db)
    c.needs_attention = True
    from src.services import tickets
    tickets.raise_or_update(db, c)
    claude_answers.ask(db, c, "Sunday ko bhi baat karte ho?", "gu", learned_id=entry["id"])
    db.commit()
    waiting = claude_answers.pending_questions(db)
    assert len(waiting) == 1
    claude_answers.ingest(db, waiting[0]["id"], _claude_json(can_answer=True, answer="હા, રવિવારે પણ લખી શકો છો."))
    claude_answers.send_draft(db, conv(db), "admin@eko.co.in")
    entries = [p for p in learning_loop._load(db)["accepted"] if p["kind"] == "claude_answer"]
    assert len(entries) == 1 and entries[0]["answers"]["gu"] == "હા, રવિવારે પણ લખી શકો છો."


def test_after_three_unanswered_nudges_claude_rates_their_interest(db, client):
    """19 Nov 2026: shown on Applications and in the chat; a label only."""
    from src.services import claude_answers
    tap_campaign(db)
    say(db, SERVED_PIN)
    last_in = db.query(WhatsAppMessage).filter_by(phone=PHONE, direction="IN").order_by(WhatsAppMessage.created_at.desc()).first()
    assert claude_answers.interest_pending(db) == []
    for h in (2, 26, 50):
        db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=PHONE, direction="OUT", kind="text",
                               body="Just checking in", status="SENT", sent_by="bot",
                               created_at=last_in.created_at + timedelta(hours=h)))
    db.commit()
    waiting = claude_answers.interest_pending(db)
    assert len(waiting) == 1 and "THEM:" in waiting[0]["prompt"] and "3 messages since their last reply" in waiting[0]["prompt"]
    done = claude_answers.ingest(db, waiting[0]["id"], _claude_json(level="low", reason="Went quiet after giving the PIN."))
    assert done["done"] and conv(db).bot_data["interest"]["level"] == "low"
    assert claude_answers.interest_pending(db) == []          # rated on these messages
    s = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/summary").json()
    assert s["interest"]["level"] == "low"


# --- 19 Nov 2026: a face-to-face visit by the District Coordinator ------------------------

def _dc_district(db, district="Ambala", state="Haryana"):
    from src.services import dc_network
    dc_network.save(db, [{"state": state, "district": district, "dc": "Test DC", "phone": ""}])
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "coverage": {**((c.bot_data or {}).get("coverage") or {}), "pincode": "134203",
                  "geo": {"district": district, "state": state}}}
    db.commit()


def test_the_dc_list_matches_districts_by_any_of_their_names(db, tmp_path):
    from src.services import dc_network
    path = tmp_path / "dcs.csv"
    path.write_text("State,District,DC Name,DC Phone\nPunjab,Firozpur,A,1\nPunjab,SAS Nagar,B,2\n", encoding="utf-8")
    assert dc_network.save(db, dc_network._rows_from_file(str(path))) == 2
    assert dc_network.dc_for(db, "Ferozpur", "Punjab")["dc"] == "A"
    assert dc_network.dc_for(db, "Mohali", "Punjab")["dc"] == "B"
    assert dc_network.dc_for(db, "Ludhiana", "Punjab") is None


def test_in_a_dc_district_a_doubt_gets_the_visit_offer_and_a_yes_tells_biswajit_sir(db, client, monkeypatch):
    from src.services import dc_visit, notifier, nudge_messages
    sent_to = []
    monkeypatch.setattr(notifier, "_send", lambda to, subject, body: sent_to.append(to) or True)
    tap_campaign(db)
    _dc_district(db)
    dc_visit.save_plan(db, "trust", "test: the in-chat point still works", "test")
    count = len(StubMeta.sent)
    say(db, "Kya ye fraud to nahi hai?")
    bodies = [b for _k, b in _sent_kinds(count)]
    assert any(b in nudge_messages.TEXT["dc_visit"].values() for b in bodies)
    assert conv(db).bot_data["dc_offer"]["point"] == "trust"
    say(db, "Haan ji, aaiye")
    c = conv(db)
    assert c.disposition == "int_dc_visit" and c.bot_data["dc_offer"]["answer"] == "yes"
    import time
    time.sleep(0.3)                     # the team email goes on a thread
    assert any("dc.lead@eko.co.in" in t for t in sent_to)
    # Offered once only.
    assert dc_visit.offer_at(db, c, "trust") is False


def test_outside_a_dc_district_there_is_no_offer(db, client):
    from src.services import nudge_messages
    tap_campaign(db)
    _dc_district(db, district="Ambala")
    c = conv(db)
    c.bot_data = {**c.bot_data, "coverage": {**c.bot_data["coverage"], "geo": {"district": "Rajkot", "state": "Gujarat"}}}
    db.commit()
    count = len(StubMeta.sent)
    say(db, "Kya ye fraud to nahi hai?")
    assert not any(b in nudge_messages.TEXT["dc_visit"].values() for _k, b in _sent_kinds(count))


def test_after_the_bots_reminder_goes_unanswered_the_next_reminder_is_the_dc_offer(db, client):
    """19 Nov 2026 (Mansi): the usual reminder first; the next one is the visit offer, in its place."""
    from src.models.inbox import FollowUp
    from src.services import dc_visit, dispositions as dz
    tap_campaign(db)
    _dc_district(db)
    c = conv(db)
    assert dc_visit.queue_quiet(db) == 0                 # no reminder yet
    c.bot_data = {**c.bot_data, "nudged_at": (inbox.now() - timedelta(hours=25)).isoformat()}
    c.last_inbound_at = inbox.now() - timedelta(hours=26)
    nxt = FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, disposition="rnr_no_answer", purpose="missed_you",
                   owner=dz.BOT, wants=dz.NUDGE, due_at=inbox.now() + timedelta(hours=2), status="scheduled",
                   attempt=1, expects_reply=True, cancel_on_reply=True, created_by="bot", created_at=inbox.now())
    db.add(nxt)
    db.commit()
    assert dc_visit.queue_quiet(db) == 1
    f = {x.purpose: x for x in _followups(db)}
    assert f["dc_visit"].status == "scheduled" and f["missed_you"].status == "cancelled"
    assert dc_visit.queue_quiet(db) == 0                 # once only
    # Someone who replied after the reminder gets nothing.
    assert conv(db).bot_data["dc_offer"]["point"] == "after_nudge"


def test_loading_the_dc_list_sends_the_visit_templates_to_meta_and_claude_plans_nothing(db, monkeypatch):
    """19 Nov 2026: Claude is used only for questions; the offer keeps its point (a doubt, by default)."""
    from src.services import claude_answers, dc_network, dc_visit, nudge_templates
    submitted = []
    monkeypatch.setattr(nudge_templates, "submit", lambda db, purpose, by: submitted.append(purpose) or [])
    dc_network.save(db, [{"state": "Haryana", "district": "Ambala", "dc": "X", "phone": ""}])
    assert submitted == ["dc_visit"]
    assert dc_visit.plan(db)["point"] == "after_nudge"
    assert claude_answers.pending(db) == []


def test_claude_answers_once_in_every_language_and_never_loops(db, client):
    """19 Nov 2026: one Claude call per new question; the bot answers it in any language after."""
    import json
    from src.services import claude_answers, learning_loop
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    waiting = claude_answers.pending(db)
    assert len(waiting) == 1 and all(k not in waiting[0]["id"] for k in ("int:", "dcplan:"))
    every = {"en": "Yes, write to us on Sunday too.", "hi": "हाँ, रविवार को भी लिखिए।",
             "hinglish": "Haan, Sunday ko bhi likhiye.", "gu": "હા, રવિવારે પણ લખો."}
    count = len(StubMeta.sent)
    claude_answers.ingest(db, waiting[0]["id"], json.dumps({"result": json.dumps(
        {"can_answer": True, "answer": "Haan, Sunday ko bhi likhiye.", "answers": every})}))
    assert _sent_kinds(count) == []                                                    # a draft, not sent
    claude_answers.send_draft(db, conv(db), "admin@eko.co.in")
    assert [b for _k, b in _sent_kinds(count)] == ["Haan, Sunday ko bhi likhiye."]     # only their language
    entry = [p for p in learning_loop._load(db)["accepted"] if p["kind"] == "claude_answer"][0]
    assert entry["answers"]["gu"] == "હા, રવિવારે પણ લખો."
    assert claude_answers.answer_in(entry, "gu") == "હા, રવિવારે પણ લખો."
    assert claude_answers.pending(db) == []


def test_a_question_claude_cannot_answer_is_not_asked_again(db, client):
    from src.services import claude_answers
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    ask_id = claude_answers.pending(db)[0]["id"]
    claude_answers.ingest(db, ask_id, "not json at all")
    assert claude_answers.pending(db) == [] and conv(db).needs_attention     # with the team, not retried


def test_meet_the_dc_button_asks_their_day_and_emails_biswajit_sir(db, client, monkeypatch):
    """19 Nov 2026: CSPs near DCs campaigns' second button."""
    from src.models import Business
    from src.services import campaign_buttons, dc_network, notifier
    sent = []
    monkeypatch.setattr(notifier, "_send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    dc_network.save(db, [{"state": "Haryana", "district": "Ambala", "dc": "Rakesh Kumar", "phone": "98xxxxxx01"},
                         {"state": "Haryana", "district": "Yamunanagar", "dc": "Sunil", "phone": ""}])
    tap_campaign(db, lang="hi")
    r = _recipient(db)
    db.add(Business(business_id="BDC1", job_id="J1", name="Shop", phone=PHONE, category="Kiosk", district="Ambala",
                    state="Haryana", source_query="q", dedup_key="k-dc1"))
    r.business_id = "BDC1"
    db.commit()
    count = len(StubMeta.sent)
    inbound(db, "button", button={"text": campaign_buttons.DC_MEET["hi"], "payload": campaign_buttons.DC_MEET["hi"]})
    asked = " ".join(b for _k, b in _sent_kinds(count))
    assert "Rakesh Kumar" in asked and "Ambala" in asked and conv(db).bot_step == onboarding_bot.AWAIT_DC_DAY
    count = len(StubMeta.sent)
    say(db, "Shanivaar ko subah 11 baje")
    c = conv(db)
    assert c.bot_step == onboarding_bot.DC_BOOKED and c.disposition == "int_dc_visit" and c.needs_attention
    assert "mangalmay" in " ".join(b for _k, b in _sent_kinds(count)).lower() or "मंगलमय" in " ".join(b for _k, b in _sent_kinds(count))
    import time
    time.sleep(0.3)
    to, subject, body = [x for x in sent if "DC visit wanted" in x[1]][0]
    assert to == "dc.lead@eko.co.in" and "Shanivaar ko subah 11 baje" in body
    assert "Rakesh Kumar" in body and "Sunil" in body and "Ambala" in body


def test_near_dc_template_copies_carry_the_dc_button(db):
    from src.services import campaign_buttons, dc_meet
    db.add(WhatsAppTemplate(template_id="t-hr", name="csp_hindi", body="Namaste {{1}}", language_code="hi",
                            status="APPROVED", buttons=campaign_buttons.quick_replies("hi")))
    db.commit()
    made = dc_meet.make_templates(db, ["csp_hindi"])
    assert made[0]["status"] == "Draft"
    t = db.query(WhatsAppTemplate).filter_by(name="csp_hindi · CSPs near DCs").one()
    assert [b["text"] for b in t.buttons] == ["Interested", campaign_buttons.DC_MEET["hi"]] and t.status == "Draft"


def test_each_person_gets_the_email_in_their_language_with_the_design(monkeypatch):
    """20 Nov 2026: Biswajit Sir Hindi, Kavya Ma'am Hinglish, others English; HTML with the text."""
    import smtplib
    from src.services import notifier
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)
    for k, v in {"SMTP_HOST": "smtp.test", "SMTP_PORT": "587", "SMTP_FROM": "autogmap@eko.co.in"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    body = "Sunita Devi wants our District Coordinator to visit them.\n\nAvailable    Saturday, 11 AM\nName         Sunita Devi\n"
    assert notifier._send("mansi@eko.co.in, dc.lead@eko.co.in, team.member@eko.co.in", "AutoGMap: DC visit wanted — Sunita Devi", body)
    by = {m["To"]: m for m in sent}
    assert set(by) == {"mansi@eko.co.in", "dc.lead@eko.co.in", "team.member@eko.co.in"}
    text = lambda m: m.get_body(("plain",)).get_content()          # noqa: E731
    html = lambda m: m.get_body(("html",)).get_content()           # noqa: E731
    assert "wants our District Coordinator" in text(by["mansi@eko.co.in"])
    assert "District Coordinator उनसे मिलने" in text(by["dc.lead@eko.co.in"]) and "नाम" in html(by["dc.lead@eko.co.in"])
    assert "chahte hain" in text(by["team.member@eko.co.in"]) and "Naam" in html(by["team.member@eko.co.in"])
    assert "Saturday, 11 AM" in html(by["dc.lead@eko.co.in"]) and "DISHA" in html(by["dc.lead@eko.co.in"])


# --- After the 24-hour window, only the interested hear from us (20 Nov 2026) ------------

def _after_window_followup(db, purpose="missed_you"):
    from src.models.inbox import FollowUp
    from src.services import dispositions as dz
    f = FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, disposition="rnr_no_answer", purpose=purpose,
                 owner=dz.BOT, wants=dz.NUDGE, due_at=inbox.now(), status="scheduled", attempt=1,
                 expects_reply=True, cancel_on_reply=False, created_by="bot", created_at=inbox.now())
    db.add(f)
    c = conv(db)
    c.last_inbound_at = inbox.now() - timedelta(hours=30)
    db.commit()
    return f


def test_rules_rate_interest_without_claude(db):
    from src.services import interest_rules
    tap_campaign(db)
    assert interest_rules.rate(db, conv(db))["level"] == "low"          # only tapped Interested
    say(db, SERVED_PIN)
    tap(db, "edu:12")
    assert interest_rules.rate(db, conv(db))["level"] == "medium"       # PIN and education given
    c = conv(db)
    c.bot_data = {**c.bot_data, "can_invest": True}
    assert interest_rules.rate(db, c)["level"] == "high"
    c.bot_data = {**c.bot_data, "can_invest": False}
    assert interest_rules.rate(db, c)["level"] == "low"


def test_after_the_window_a_low_interest_person_gets_no_reminder(db):
    from src.services import followups
    tap_campaign(db)                                  # only tapped Interested: low
    f = _after_window_followup(db)
    followups.tick(db)
    db.refresh(f)
    assert f.status == "cancelled" and "rated low" in f.note


def test_after_the_window_a_medium_interest_person_still_gets_it(db):
    from src.services import followups
    tap_campaign(db)
    say(db, SERVED_PIN)
    tap(db, "edu:12")                                 # medium
    f = _after_window_followup(db)
    assert followups.held_back(db, conv(db), f, inbox.now()) is None


def test_the_dc_visit_offer_goes_after_the_window_whatever_the_rating(db):
    from src.services import followups
    tap_campaign(db)
    f = _after_window_followup(db, purpose="dc_visit")
    assert followups.held_back(db, conv(db), f, inbox.now()) is None


# --- DISHA's share of the Claude CLI plan (2 Dec 2026) ------------------------------------------

def test_claude_is_not_asked_past_dishas_share_of_the_plan(db, client, monkeypatch):
    import json
    from src.services import claude_answers, claude_budget
    monkeypatch.setattr(claude_budget, "MAX_PER_5H", 2)
    tap_campaign(db)
    say(db, SERVED_PIN)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    ask_id = claude_answers.pending(db)[0]["id"]
    out = json.dumps({"result": json.dumps({"can_answer": False, "why": "needs a person"}),
                      "usage": {"input_tokens": 1800, "output_tokens": 120, "cache_read_input_tokens": 400},
                      "total_cost_usd": 0.012})
    claude_answers.ingest(db, ask_id, out)
    claude_budget.record(db, "bot_coach", "{}")
    used = claude_budget.summary(db)
    assert used["last_5h"]["calls"] == 2 and used["last_5h"]["input_tokens"] == 2200
    assert used["last_5h"]["by_kind"] == {"bot_coach": 1, "question": 1} and used["room_now"] == 0
    # The share is used up: a new question waits (it stays with the team), nothing goes to Claude.
    say(db, "Office kahan hai aapka?")
    assert claude_answers.pending(db) == []


def test_dishas_claude_budget_runs_out_on_tokens_too(db, monkeypatch):
    import json
    from src.services import claude_budget
    monkeypatch.setattr(claude_budget, "MAX_TOKENS_PER_5H", 50_000)
    assert claude_budget.can_call(db)
    # One big call (the bot coach's daily brief) uses up the 5-hour tokens, though only 1 call was made.
    claude_budget.record(db, "bot_coach", json.dumps({"usage": {"input_tokens": 44_536, "output_tokens": 5_440}}))
    used = claude_budget.summary(db)
    assert used["last_5h"]["tokens"] == 49_976 and used["room_now"] == 15 - 1
    claude_budget.record(db, "question", json.dumps({"usage": {"input_tokens": 30, "output_tokens": 0}}))
    assert claude_budget.room(db) == 0 and not claude_budget.can_call(db)
    assert claude_budget.summary(db)["today_ist"]["calls"] == 2


# --- The demo account (services/demo_account, 12 Dec 2026) ----------------------------

from src.services import demo_account  # noqa: E402

DEMO = "+918700000000"


def test_estimated_leads_are_about_three_percent_of_messages(monkeypatch):
    monkeypatch.delenv("DEMO_LEAD_RATE", raising=False)
    assert demo_account.estimated_leads(50000) == 1500
    assert demo_account.estimated_leads(0) == 0
    monkeypatch.setenv("DEMO_LEAD_RATE", "0.05")
    assert demo_account.estimated_leads(1000) == 50
    monkeypatch.setenv("DEMO_LEAD_RATE", "nonsense")
    assert demo_account.estimated_leads(1000) == 30


@pytest.fixture
def as_demo(monkeypatch):
    from types import SimpleNamespace
    from src.services import auth_service
    person = SimpleNamespace(email="demo@eko.co.in", role="demo", inbox_scope=None)
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: person)
    monkeypatch.setenv("DEMO_NUMBER", "87000 00000")
    _as("demo@eko.co.in", "demo")
    return person


def test_the_demo_account_sends_to_the_demo_number_alone(db, client, launching, as_demo):
    contacts = [{"name": "Someone", "phone": "+919000002222"}, {"name": "Other", "phone": "+919000003333"}]
    r = client.post("/api/v1/whatsapp/campaigns", json={
        "name": "Live demo", "template_id": launching["template"], "account_id": launching["account"],
        "data_source_type": "upload", "contacts": contacts})
    assert r.status_code == 200, r.text
    camp = r.json()
    assert camp["locked_to_phone"] == DEMO
    phones = [p for (p,) in db.query(WhatsAppCampaignRecipient.phone).filter_by(campaign_id=camp["campaign_id"])]
    assert phones == [DEMO]
    # It sees every campaign, as everyone does...
    listed = {c["campaign_id"] for c in client.get("/api/v1/whatsapp/campaigns").json()}
    real = db.query(WhatsAppCampaign).filter(WhatsAppCampaign.locked_to_phone.is_(None)).first()
    assert {camp["campaign_id"], real.campaign_id} <= listed
    assert client.get(f"/api/v1/whatsapp/campaigns/{real.campaign_id}").status_code == 200
    # ...but cannot set anyone else's going, or stop it.
    for action in ("approve", "resume", "cancel"):
        assert client.post(f"/api/v1/whatsapp/campaigns/{real.campaign_id}/{action}", json={}).status_code == 403, action
    assert client.post(f"/api/v1/whatsapp/campaigns/{real.campaign_id}/reject",
                       json={"reason": "not now"}).status_code == 403


def test_a_demo_campaign_from_business_data_fills_the_business_blanks(db, client, launching, as_demo):
    # A template with {{category}}, sent from scraped data: the first business fills it.
    from src.models import Business
    tmpl, biz = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=tmpl, name="Hindi video", status="APPROVED", origin="agent",
                            body="Namaste {{name}}, {{category}} ke saath CSP kholiye: {{link}}",
                            generation={"variables": ["category"]}))
    db.add(Business(business_id=biz, job_id="J1", name="Sharma Mobile", phone="+919000006666", category="Mobile shop",
                    source_query="q", dedup_key="demo-k"))
    db.commit()
    r = client.post("/api/v1/whatsapp/campaigns", json={
        "name": "Live demo", "template_id": tmpl, "account_id": launching["account"],
        "data_source_type": "scraped", "contacts": [{"name": "Sharma Mobile", "phone": "+919000006666",
                                                     "business_id": biz}]})
    assert r.status_code == 200, r.text
    rec = db.query(WhatsAppCampaignRecipient).filter_by(campaign_id=r.json()["campaign_id"]).one()
    assert (rec.phone, rec.status, rec.variables["category"]) == (DEMO, "PENDING", "Mobile shop")


def test_the_demo_account_cannot_send_without_a_demo_number(db, client, launching, as_demo, monkeypatch):
    monkeypatch.delenv("DEMO_NUMBER")
    r = client.post("/api/v1/whatsapp/campaigns", json={
        "name": "Live demo", "template_id": launching["template"], "account_id": launching["account"],
        "data_source_type": "upload", "contacts": [{"phone": "+919000002222"}]})
    assert r.status_code == 409


def test_the_demo_account_sees_the_app_as_everyone_does(db, client, as_demo):
    # The real data, unmasked, and the whole Inbox.
    from src.models.inbox import WhatsAppConversation
    db.add(WhatsAppConversation(phone=PHONE))
    db.commit()
    assert PHONE in client.get("/api/v1/inbox/conversations").text
    assert client.get("/api/v1/applications").status_code == 200


def test_the_demo_account_opens_every_page_but_saves_nothing(db, client, as_demo):
    # 14 Dec 2026, as asked: Agent quality and the rest open; a change is refused, and says why.
    from src.models.inbox import WhatsAppConversation
    db.add(WhatsAppConversation(phone=PHONE))
    db.commit()
    assert client.get("/api/v1/agents/quality").status_code == 200
    assert client.get("/api/v1/agents/controls").status_code == 200
    for method, path, body in (
            ("post", "/api/v1/inbox/conversations/919000000001/messages", {"message": "Hello"}),
            ("post", "/api/v1/inbox/conversations/919000000001/disposition", {"disposition": "Interested"}),
            ("put", "/api/v1/inbox/bot-settings", {}),
            ("post", "/api/v1/agents/playground/reply", {}),
            ("put", "/api/v1/agents/controls/agents/campaign_sending", {"on": False}),
            ("post", "/api/v1/config/sync", {}),
            ("delete", "/api/v1/inbox/faq/teach", None)):
        r = getattr(client, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 403, path
        assert r.json()["detail"] == demo_account.REFUSED, path
    assert not db.query(WhatsAppConversation).filter_by(phone=PHONE).one().handled_by
    # Applicants' documents and exports stay out of a client demo.
    r = client.get("/api/v1/export/businesses")
    assert r.status_code == 403 and r.json()["detail"] == demo_account.REFUSED_READ


def test_the_demo_account_may_run_the_live_demo_alone(monkeypatch):
    monkeypatch.setenv("DEMO_NUMBER", "87000 00000")
    may = demo_account.may_make_request
    assert may("GET", "/api/v1/inbox/conversations/919000000001")
    # Its campaigns (locked to the demo number by the route) and their own actions.
    assert may("POST", "/api/v1/whatsapp/campaigns")
    assert may("POST", "/api/v1/whatsapp/campaigns/abc/cancel")
    # The audience count and contact check, which store nothing.
    assert may("POST", "/api/v1/whatsapp/audience/preview", ("/api/v1/whatsapp/audience/preview",))
    # The demo number's own chat in the Inbox, and no other.
    assert may("POST", "/api/v1/inbox/conversations/918700000000/messages")
    assert may("POST", "/api/v1/inbox/conversations/918700000000/handover")
    assert not may("POST", "/api/v1/inbox/conversations/919000000001/messages")
    assert not may("POST", "/api/v1/inbox/conversations/918700000000/erase")
    assert not may("POST", "/api/v1/whatsapp/templates")
    assert not may("DELETE", "/api/v1/whatsapp/campaigns/abc")
    monkeypatch.delenv("DEMO_NUMBER")
    assert not may("POST", "/api/v1/inbox/conversations/918700000000/messages")


def test_the_demo_summary_counts_delivered_messages(db, client, as_demo):
    # The fixture's campaign has 50 people; its one recipient was read, so delivered.
    db.query(WhatsAppCampaignRecipient).update({"sent_at": inbox.now(), "read_at": inbox.now()})
    small = uuid.uuid4().hex
    db.add(WhatsAppCampaign(campaign_id=small, name="Test", data_source_type="upload", status="COMPLETED",
                            total_contacts=2))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=small, phone="+919000004444",
                                     status="DELIVERED", delivered_at=inbox.now()))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=db.query(WhatsAppCampaign)
                                     .filter_by(name="Delhi CSP").one().campaign_id, phone="+919000005555",
                                     status="SENT", sent_at=inbox.now()))
    db.commit()
    out = client.get("/api/v1/demo/summary").json()
    # Delivered (or read) only, and test campaigns left out: the sent-only and the test one do not count.
    assert out == {"messages_sent": 1, "estimated_leads": round(1 * demo_account.lead_rate())}


def test_only_the_demo_account_and_admin_read_the_demo_summary(db, client):
    _as("op@eko.co.in", "operator")
    assert client.get("/api/v1/demo/summary").status_code == 403


def test_the_demo_count_leaves_out_tests_as_insights_does():
    from src.services import campaign_insights
    assert demo_account.TEST_CAMPAIGN_MAX == campaign_insights.TEST_CAMPAIGN_MAX


def test_an_english_template_can_say_personal_guidance_needed():
    from src.services import campaign_buttons
    assert campaign_buttons.webinar_label("en") == "Personal Guidance Chahiye"   # Hinglish templates
    assert len(campaign_buttons.ENGLISH) <= 25                                   # Meta's button limit
    assert campaign_buttons.is_webinar("Personal Guidance Needed")
    assert campaign_buttons.is_webinar("Personal Guidance Chahiye")


def test_the_demo_audience_is_the_demo_number_whatever_is_picked(db, client, as_demo):
    # Nothing in the selection at all: still one person, the demo number.
    f = {"states": ["Nowhere"]}
    assert client.post("/api/v1/whatsapp/audience/summary", json=f).json()["sendable"] == 1
    out = client.post("/api/v1/whatsapp/audience/preview", json=f).json()
    assert out["sendable"] == 1 and [c["phone"] for c in out["contacts"]] == [DEMO]


def test_others_see_the_real_audience(db, client):
    _as("op@eko.co.in", "operator")
    assert client.post("/api/v1/whatsapp/audience/summary", json={"states": ["Nowhere"]}).json()["sendable"] == 0


def test_the_demo_contact_takes_its_details_from_the_env(db, client, as_demo, monkeypatch):
    monkeypatch.setenv("DEMO_NAME", "Demo User")
    monkeypatch.setenv("DEMO_CATEGORY", "Hardware Shop")
    monkeypatch.setenv("DEMO_DISTRICT", "AMBALA")
    [c] = client.post("/api/v1/whatsapp/audience/preview", json={"states": ["Nowhere"]}).json()["contacts"]
    assert c["phone"] == DEMO
    assert c["variables"] == {"name": "Demo User", "category": "Hardware Shop", "district": "AMBALA"}


def test_the_pages_fixed_demo_contact_reaches_the_demo_number(db, client, launching, as_demo):
    # The page's own contact, when the server's audience does not answer: phone "demo".
    r = client.post("/api/v1/whatsapp/campaigns", json={
        "name": "Live demo", "template_id": launching["template"], "account_id": launching["account"],
        "data_source_type": "scraped", "contacts": [{"name": "Demo User", "phone": "demo",
                                                     "variables": {"name": "Demo User", "category": "Hardware Shop"}}]})
    assert r.status_code == 200, r.text
    rec = db.query(WhatsAppCampaignRecipient).filter_by(campaign_id=r.json()["campaign_id"]).one()
    assert (rec.phone, rec.status) == (DEMO, "PENDING")


def test_dc_visit_schedule_worker_preserves_caller_transaction_and_replacement(db, monkeypatch):
    from src.models.inbox import FollowUp
    from src.services import dispositions as dz, followups

    tap_campaign(db)
    now = inbox.now()
    old = FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, disposition="rnr_no_answer",
                   purpose="missed_you", owner=dz.BOT, wants=dz.NUDGE,
                   due_at=now + timedelta(hours=2), status="scheduled", attempt=1,
                   expects_reply=True, cancel_on_reply=True, created_by="bot", created_at=now)
    db.add(old)
    db.commit()

    commits, original_commit = [], db.commit
    monkeypatch.setattr(db, "commit", lambda: commits.append(True) or original_commit())
    before_messages = len(StubMeta.sent)
    offer = followups.schedule_dc_visit_offer(db, conv(db), now)

    assert old.status == "cancelled"
    assert offer.status == "scheduled" and offer.phone == PHONE and offer.due_at == now
    assert not commits, "the caller retains commit/rollback ownership"
    assert len(StubMeta.sent) == before_messages


# --- Durable inbound processing and its Inbox review (services/inbound_tasks, 22 Dec 2026) ---

@pytest.fixture
def signed_webhook(client, monkeypatch):
    import hashlib
    import hmac
    import json
    from src.services import inbound_tasks
    monkeypatch.setenv("META_APP_SECRET", "webhook-secret")
    monkeypatch.setenv("META_PHONE_NUMBER_ID", "number-1")
    handled = []
    monkeypatch.setattr(inbound_tasks, "run", lambda ids: handled.extend(ids))

    def deliver(value, secret="webhook-secret"):
        value = {"metadata": {"phone_number_id": "number-1"}, **value}
        raw = json.dumps({"entry": [{"changes": [{"field": "messages", "value": value}]}]}).encode()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return client.post("/api/v1/whatsapp/webhook", content=raw,
                           headers={"X-Hub-Signature-256": "sha256=" + signature})

    return deliver, handled


def test_signed_webhook_replay_is_recorded_and_dispatched_once(db, signed_webhook):
    deliver, handled = signed_webhook
    message = {"id": "wamid.replay", "from": PHONE.lstrip("+"), "type": "text",
               "text": {"body": "Hello"}}
    assert deliver({"messages": [message, message]}).status_code == 200
    assert deliver({"messages": [message]}).status_code == 200
    assert db.query(WhatsAppMessage).filter_by(provider_message_id="wamid.replay").count() == 1
    assert len(handled) == 1


def test_provider_id_unique_conflict_is_a_duplicate_without_poisoning_session(db, monkeypatch):
    message = {"id": "wamid.concurrent-replay", "from": PHONE.lstrip("+"),
               "type": "text", "text": {"body": "Hello"}}
    stored = inbox.record_inbound(db, message)
    db.commit()
    assert stored is not None

    real_exists = inbox._provider_message_exists
    checks = 0

    def emulate_concurrent_insert(session, provider_id):
        nonlocal checks
        checks += 1
        # Model two webhook requests both passing the pre-insert read. The
        # existing unique constraint then rejects this request's insert.
        return False if checks == 1 else real_exists(session, provider_id)

    monkeypatch.setattr(inbox, "_provider_message_exists", emulate_concurrent_insert)
    assert inbox.record_inbound(db, message) is None
    assert db.query(WhatsAppMessage).filter_by(
        provider_message_id="wamid.concurrent-replay"
    ).count() == 1

    # The failed insert was contained by its savepoint; the outer request
    # transaction remains usable for other webhook events.
    later = inbox.record_inbound(db, {
        "id": "wamid.after-race", "from": PHONE.lstrip("+"), "type": "text",
        "text": {"body": "Next message"},
    })
    assert later is not None
    db.commit()
    assert db.query(WhatsAppMessage).filter_by(provider_message_id="wamid.after-race").count() == 1


def test_signed_webhook_rollback_requests_retry_without_dispatch(db, signed_webhook, monkeypatch, caplog):
    deliver, handled = signed_webhook
    message = {"id": "wamid.retry", "from": PHONE.lstrip("+"), "type": "text",
               "text": {"body": "Private inbound"}}
    with monkeypatch.context() as patch:
        def fail_commit():
            raise RuntimeError("Private inbound and secret from database error")
        patch.setattr(db, "commit", fail_commit)
        response = deliver({"messages": [message]})
    assert response.status_code == 503
    assert handled == []
    assert db.query(WhatsAppMessage).filter_by(provider_message_id="wamid.retry").count() == 0
    assert "Private inbound" not in caplog.text and "secret from database" not in caplog.text
    assert deliver({"messages": [message]}).status_code == 200
    assert len(handled) == 1


def test_signed_webhook_status_replays_do_not_move_ticks_backwards(db, signed_webhook):
    deliver, handled = signed_webhook
    msg = inbox.send(db, PHONE, "Test", sent_by="bot")
    db.commit()
    for status in ("read", "delivered", "read"):
        assert deliver({"statuses": [{"id": msg.provider_message_id, "status": status}]}).status_code == 200
    db.refresh(msg)
    assert msg.status == "READ" and handled == []


def test_signed_webhook_reloads_rotated_and_revoked_credentials(db, signed_webhook, monkeypatch):
    deliver, handled = signed_webhook
    monkeypatch.setenv("META_APP_SECRET", "rotated")
    assert deliver({}).status_code == 403
    assert deliver({}, secret="rotated").status_code == 200
    monkeypatch.delenv("META_APP_SECRET")
    assert deliver({}, secret="rotated").status_code == 403
    assert handled == []



def test_uncertain_inbound_task_review_is_audited_and_does_not_unblock(client, db):
    db.add(WhatsAppConversation(phone=PHONE, profile_name="Synthetic"))
    message = WhatsAppMessage(message_id="review-message-1", phone=PHONE, direction="IN", kind="text", body="synthetic")
    db.add(message)
    db.flush()
    task = WhatsAppInboundTask(message_id=message.message_id, phone=PHONE, status="UNCERTAIN",
                               attempt_count=1, fencing_token=2, error_code="LEASE_EXPIRED")
    db.add(task)
    db.flush()
    db.add(WhatsAppInboundEffect(
        effect_id="outbound-evidence-1", task_sequence_id=task.sequence_id,
        task_message_id=message.message_id, phone=PHONE, effect_type="OUTBOUND_WHATSAPP",
        affected_record_id="outbound-evidence-1", attempt_count=1, fencing_token=2,
        state="PROVIDER_ACKNOWLEDGED", provider_ack_id="wamid.synthetic-ack", provider_status="200",
        error_code=None,
    ))
    outbox_message = WhatsAppMessage(
        message_id="outbox-review-message", phone=PHONE, direction="OUT", kind="text",
        body="Must not be returned by the review endpoint", status="DELIVERY_UNCERTAIN", sent_by="bot")
    db.add(outbox_message)
    db.commit()
    db.add(WhatsAppOutboundIntent(
        intent_id="outbox-review-intent", task_sequence_id=task.sequence_id,
        task_message_id=message.message_id, phone=PHONE, provider_account_id="synthetic-routing-id",
        effect_key="onboarding-initial-pin", message_id=outbox_message.message_id,
        dispatch_kind="text", state="UNCERTAIN", attempt_count=1, fencing_token=3,
        error_code="OUTCOME_UNKNOWN"))
    db.commit()

    response = client.get("/api/v1/inbox/conversations/919000000001/inbound-tasks/uncertain")
    assert response.status_code == 200
    item = next(result for result in response.json() if result["task_id"] == task.sequence_id)
    assert item["status"] == "UNCERTAIN"
    assert item["attempt_count"] == 1
    assert item["side_effect_context"]["correlated"] is False
    assert item["correlated_effects"][0]["state"] == "PROVIDER_ACKNOWLEDGED"
    assert item["correlated_effects"][0]["provider_ack_id"] == "wamid.synthetic-ack"
    assert "not delivery confirmation" in item["correlated_effects"][0]["limit"]
    assert item["correlated_outbox_intents"] == [{
        "intent_id": "outbox-review-intent", "state": "UNCERTAIN",
        "provider_account_id": "synthetic-routing-id", "created_at": item["correlated_outbox_intents"][0]["created_at"],
        "sending_at": None, "completed_at": None, "provider_ack_id": None,
        "provider_status": None, "error_code": "OUTCOME_UNKNOWN", "attempt_count": 1,
        "fencing_token": 3, "terminal": False, "uncertain": True,
    }]
    assert "body" not in item["correlated_outbox_intents"][0]

    request = {"expected_version": 0, "reason": "Provider result cannot be independently determined",
               "evidence_refs": ["support-case-17"]}
    path = f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review"
    first = client.post(path, json=request)
    assert first.status_code == 200, first.text
    assert first.json()["phone_unblocked"] is False
    assert client.post(path, json=request).status_code == 409
    db.refresh(task)
    assert task.status == "UNCERTAIN"
    assert task.reconciliation_version == 1
    reviews = db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=task.sequence_id).all()
    assert len(reviews) == 1
    assert reviews[0].operator_email == "admin@eko.co.in"
    assert reviews[0].reason == request["reason"]
    assert reviews[0].evidence_refs == request["evidence_refs"]


def test_uncertain_inbound_task_review_rejects_non_operator(client, db):
    from types import SimpleNamespace

    db.add(WhatsAppConversation(phone=PHONE, profile_name="Synthetic"))
    message = WhatsAppMessage(message_id="review-message-2", phone=PHONE, direction="IN", kind="text", body="synthetic")
    db.add(message)
    db.flush()
    task = WhatsAppInboundTask(message_id=message.message_id, phone=PHONE, status="UNCERTAIN")
    db.add(task)
    db.commit()
    client.app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        email="member@example.test", role="member", allowed_tabs=["whatsapp-inbox"])
    response = client.get("/api/v1/inbox/conversations/919000000001/inbound-tasks/uncertain")
    assert response.status_code == 403
    outbox_response = client.get("/api/v1/inbox/conversations/919000000001/outbound-intents/uncertain")
    assert outbox_response.status_code == 403
    review = client.post(
        f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review",
        json={"expected_version": 0, "reason": "Member should not be allowed to review"})
    assert review.status_code == 403


def test_uncertain_outbox_list_is_operator_scoped_and_excludes_message_content(client, db):
    db.add(WhatsAppConversation(phone=PHONE, profile_name="Synthetic"))
    inbound = WhatsAppMessage(message_id="outbox-list-inbound", phone=PHONE,
                              direction="IN", kind="text", body="private inbound text")
    outbound = WhatsAppMessage(message_id="outbox-list-outbound", phone=PHONE,
                               direction="OUT", kind="text", body="private outbound text",
                               status="DELIVERY_UNCERTAIN", sent_by="bot")
    db.add_all([inbound, outbound])
    db.flush()
    task = WhatsAppInboundTask(message_id=inbound.message_id, phone=PHONE, status="COMPLETED")
    db.add(task)
    db.flush()
    db.add(WhatsAppOutboundIntent(
        intent_id="outbox-list-uncertain", task_sequence_id=task.sequence_id,
        task_message_id=inbound.message_id, phone=PHONE, provider_account_id="synthetic-route",
        effect_key="onboarding-initial-pin", message_id=outbound.message_id,
        dispatch_kind="text", state="UNCERTAIN", attempt_count=1, fencing_token=2,
        error_code="OUTCOME_UNKNOWN"))
    db.commit()

    response = client.get("/api/v1/inbox/conversations/919000000001/outbound-intents/uncertain")
    assert response.status_code == 200
    item = next(row for row in response.json() if row["intent_id"] == "outbox-list-uncertain")
    assert item["task_id"] == task.sequence_id
    assert item["inbound_message_id"] == inbound.message_id
    assert item["phone"] == PHONE and item["state"] == "UNCERTAIN"
    assert item["provider_account_id"] == "synthetic-route"
    assert item["error_code"] == "OUTCOME_UNKNOWN" and item["fencing_token"] == 2
    assert item["resolution"].startswith("Read-only evidence.")
    assert "private inbound text" not in response.text and "private outbound text" not in response.text


def test_uncertain_inbound_review_rolls_back_version_when_audit_insert_fails(client, db):
    from sqlalchemy import text

    db.add(WhatsAppConversation(phone=PHONE, profile_name="Synthetic"))
    message = WhatsAppMessage(message_id="review-message-3", phone=PHONE, direction="IN", kind="text", body="synthetic")
    db.add(message)
    db.flush()
    task = WhatsAppInboundTask(message_id=message.message_id, phone=PHONE, status="UNCERTAIN")
    db.add(task)
    db.commit()
    db.execute(text("CREATE TRIGGER reject_inbound_review BEFORE INSERT ON whatsapp_inbound_task_reviews "
                    "BEGIN SELECT RAISE(ABORT, 'test audit failure'); END"))
    db.commit()

    safe_client = TestClient(client.app, raise_server_exceptions=False)
    try:
        response = safe_client.post(
            f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review",
            json={"expected_version": 0, "reason": "Audit insert must share task version transaction"})
    finally:
        # The trigger lives in the shared test database: never leak it into later tests.
        db.rollback()
        db.execute(text("DROP TRIGGER IF EXISTS reject_inbound_review"))
        db.commit()
    assert response.status_code == 500
    db.refresh(task)
    assert task.status == "UNCERTAIN"
    assert task.reconciliation_version == 0
    assert db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=task.sequence_id).count() == 0


def _uncertain_task(db, message_id):
    if db.query(WhatsAppConversation).filter_by(phone=PHONE).first() is None:
        db.add(WhatsAppConversation(phone=PHONE, profile_name="Synthetic"))
    message = WhatsAppMessage(message_id=message_id, phone=PHONE, direction="IN", kind="text", body="synthetic")
    db.add(message)
    db.flush()
    task = WhatsAppInboundTask(message_id=message.message_id, phone=PHONE, status="UNCERTAIN",
                               attempt_count=1, fencing_token=2, error_code="TIMEOUT")
    db.add(task)
    db.commit()
    return task


def test_release_review_unblocks_the_chat_and_drains_it_without_replaying(client, db, monkeypatch):
    from src.services import inbound_tasks

    task = _uncertain_task(db, "release-endpoint-1")
    drained = []
    monkeypatch.setattr(inbound_tasks, "drain_phone", lambda phone, **kw: drained.append(phone) or 0)
    path = f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review"
    request = {"expected_version": 0, "action": "RELEASE", "reason": "Answered her by hand already"}
    response = client.post(path, json=request)
    assert response.status_code == 200, response.text
    assert response.json() == {"task_id": task.sequence_id, "status": "RELEASED", "reconciliation_version": 1,
                               "action": "RELEASE", "phone_unblocked": True}
    assert drained == [PHONE]
    db.refresh(task)
    assert task.status == "RELEASED" and task.reconciliation_version == 1
    review = db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=task.sequence_id).one()
    assert (review.action, review.operator_email, review.reason) == ("RELEASE", "admin@eko.co.in", request["reason"])
    # Gone from the review list; a repeat (stale or not) cannot release it again.
    assert client.get("/api/v1/inbox/conversations/919000000001/inbound-tasks/uncertain").json() == []
    assert client.post(path, json=request).status_code == 404
    assert client.post(path, json={**request, "expected_version": 1}).status_code == 404


def test_release_review_with_a_stale_version_is_rejected(client, db, monkeypatch):
    from src.services import inbound_tasks

    task = _uncertain_task(db, "release-endpoint-2")
    monkeypatch.setattr(inbound_tasks, "drain_phone", lambda phone, **kw: 0)
    path = f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review"
    keep = client.post(path, json={"expected_version": 0, "reason": "Still checking with the team"})
    assert keep.status_code == 200 and keep.json()["action"] == "KEEP_UNCERTAIN"
    stale = client.post(path, json={"expected_version": 0, "action": "RELEASE", "reason": "Release from an old screen"})
    assert stale.status_code == 409
    db.refresh(task)
    assert task.status == "UNCERTAIN" and task.reconciliation_version == 1
    assert client.post(path, json={"expected_version": 1, "action": "REPLAY",
                                   "reason": "Unknown actions are refused"}).status_code == 422


@pytest.mark.parametrize("who,status", [
    ({"email": "op@example.test", "role": "operator", "allowed_tabs": ["whatsapp-inbox"]}, 200),
    ({"email": "mgr@example.test", "role": "manager", "allowed_tabs": None}, 200),
    ({"email": "op2@example.test", "role": "operator", "allowed_tabs": ["campaigns"]}, 403),
    ({"email": "member@example.test", "role": "member", "allowed_tabs": ["whatsapp-inbox"]}, 403),
    ({"email": "demo@example.test", "role": "demo", "allowed_tabs": None}, 403),
])
def test_release_review_role_rules(client, db, monkeypatch, who, status):
    from types import SimpleNamespace
    from src.services import inbound_tasks

    task = _uncertain_task(db, "release-endpoint-role")
    monkeypatch.setattr(inbound_tasks, "drain_phone", lambda phone, **kw: 0)
    client.app.dependency_overrides[current_user] = lambda: SimpleNamespace(user_id=None, **who)
    response = client.post(
        f"/api/v1/inbox/conversations/919000000001/inbound-tasks/{task.sequence_id}/review",
        json={"expected_version": 0, "action": "RELEASE", "reason": "Role rule check for release"})
    assert response.status_code == status, response.text
    db.refresh(task)
    assert task.status == ("RELEASED" if status == 200 else "UNCERTAIN")


# --- 25 Dec 2026: "File as..." by hand, and reading the files the reader missed ------------------

OTHER = "+919000000077"


def _other_file(db, tmp_path, campaign=False, name="other.jpg"):
    """A photo from a number no campaign reached (another team's chat), held on our server."""
    path = tmp_path / name
    path.write_bytes(b"\xff\xd8\xff" + b"0" * 100)
    if db.get(WhatsAppConversation, OTHER) is None:
        db.add(WhatsAppConversation(phone=OTHER, bot_data={"campaign": True} if campaign else {}))
    msg = WhatsAppMessage(message_id=f"wamid.other{next(_seq)}", phone=OTHER, direction="IN", kind="image",
                          body="[Photo]", payload={"stored": str(path), "mime_type": "image/jpeg"})
    db.add(msg)
    db.commit()
    return msg


def test_a_team_member_files_a_chat_photo_by_hand(db, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    msg = _chat_file(db, tmp_path, "blurry.jpg")
    assert chat_documents.process(db, msg, read=lambda p, m: "a long blur of words that names nothing we know") is None
    assert msg.payload["document"] == {"key": None}
    doc = chat_documents.file_by_hand(db, msg, "pan", "kavya@eko.co.in")
    assert doc == {"key": "pan", "label": "PAN Card", "kept": True, "by_hand": True, "by": "kavya@eko.co.in"}
    db.refresh(msg)
    assert msg.payload["document"]["by_hand"] is True and msg.payload["stored"]
    filed = db.query(OnboardingDocument).filter_by(phone=PHONE).one()
    assert (filed.doc_type, filed.original_name) == ("pan", "PAN Card.jpg")
    assert conv(db).documents_submitted_at is None


def test_filing_by_hand_refuses_what_it_must(db, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    text = inbound(db, "text", text={"body": "hello"})
    with pytest.raises(ValueError, match="photo or a document"):
        chat_documents.file_by_hand(db, text, "pan", "x")
    not_held = inbound(db, "image", image={"id": "media-gone", "mime_type": "image/jpeg"})
    with pytest.raises(ValueError, match="not held"):
        chat_documents.file_by_hand(db, not_held, "pan", "x")
    risky = _chat_file(db, tmp_path, "virus.jpg")
    risky.payload = {**risky.payload, "blocked": "EXE files can carry malware"}
    db.commit()
    with pytest.raises(ValueError, match="unsafe"):
        chat_documents.file_by_hand(db, risky, "pan", "x")
    msg = _chat_file(db, tmp_path, "a.jpg")
    with pytest.raises(ValueError, match="not one of this person's documents"):
        chat_documents.file_by_hand(db, msg, "esaf_bank", "x")      # an ESAF row, for an SBI applicant
    chat_documents.file_by_hand(db, msg, "aadhaar", "x")
    with pytest.raises(chat_documents.AlreadyOnFile, match="already filed as Aadhaar Card"):
        chat_documents.file_by_hand(db, msg, "pan", "x")
    second = _chat_file(db, tmp_path, "b.jpg")
    with pytest.raises(chat_documents.AlreadyOnFile, match="They already have Aadhaar Card on file"):
        chat_documents.file_by_hand(db, second, "aadhaar", "x")
    with pytest.raises(ValueError, match="campaigns reached"):
        chat_documents.file_by_hand(db, _other_file(db, tmp_path), "pan", "x")
    assert db.query(OnboardingDocument).count() == 1


def test_a_digilocker_document_fills_its_row_for_filing_by_hand(db, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    document_store.save(db, PHONE, "pan_digilocker", b"%PDF-1.4", "pan.pdf", "application/pdf")
    db.commit()
    with pytest.raises(chat_documents.AlreadyOnFile, match="PAN Card on file"):
        chat_documents.file_by_hand(db, _chat_file(db, tmp_path), "pan", "x")


def test_filing_by_hand_uses_esaf_rows_and_completing_them_thanks_once(db, tmp_path, monkeypatch):
    from src.services import chat_documents
    tap_campaign(db)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), "esaf": True}
    db.commit()
    thanked = []
    real = onboarding_bot.documents_submitted
    monkeypatch.setattr(onboarding_bot, "documents_submitted",
                        lambda db_, conv_: thanked.append(conv_.phone) or real(db_, conv_))
    with pytest.raises(ValueError, match="not one of this person's documents"):
        chat_documents.file_by_hand(db, _chat_file(db, tmp_path, "x.jpg"), "bank", "x")
    keys = [d["key"] for d in onboarding_bot.required_for(conv(db))]
    assert "esaf_bank" in keys and "esaf_shop_photo" in keys
    for i, key in enumerate(keys):
        doc = chat_documents.file_by_hand(db, _chat_file(db, tmp_path, f"{i}.jpg"), key, "x")
        assert doc["key"] == key
    assert thanked == [PHONE] and conv(db).documents_submitted_at is not None
    assert db.query(OnboardingDocument).filter_by(doc_type="esaf_bank").one().original_name == "Bank Proof.jpg"
    # Checking again does not thank them twice.
    chat_documents._all_in(db, conv(db))
    assert thanked == [PHONE]


def test_the_inbox_files_a_chat_document_and_shows_the_rows(db, client, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    msg = _chat_file(db, tmp_path, "c.jpg")
    chat_documents.process(db, msg, read=lambda p, m: "nothing to see in this long sentence of words here")
    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    assert detail["campaign_contact"] is True
    rows = {r["key"]: r for r in detail["document_rows"]}
    assert rows["pan"] == {"key": "pan", "label": onboarding_bot.DOCUMENT_LABELS["pan"], "required": True,
                           "done": False}
    shown = next(m for m in detail["messages"] if m["id"] == msg.message_id)
    assert shown["payload"]["document"] == {"key": None} and shown["payload"]["available"] is True

    url = f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages/{msg.message_id}/document"
    r = client.post(url, json={"doc_type": "pan"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["key"] == "pan" and body["message"]["payload"]["document"]["kept"] is True
    assert "stored" not in body["message"]["payload"]
    again = client.post(url, json={"doc_type": "aadhaar"})
    assert again.status_code == 409 and "already filed" in again.json()["detail"]
    detail = client.get(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}").json()
    assert {r["key"]: r for r in detail["document_rows"]}["pan"]["done"] is True
    assert [f["doc_type"] for f in detail["document_files"]] == ["pan"]
    missing = client.post(f"/api/v1/inbox/conversations/{PHONE.lstrip('+')}/messages/wamid.nope/document",
                          json={"doc_type": "pan"})
    assert missing.status_code == 404


def test_the_inbox_refuses_to_file_for_a_contact_no_campaign_reached(db, client, tmp_path):
    msg = _other_file(db, tmp_path)
    r = client.post(f"/api/v1/inbox/conversations/{OTHER.lstrip('+')}/messages/{msg.message_id}/document",
                    json={"doc_type": "pan"})
    assert r.status_code == 400 and "campaigns reached" in r.json()["detail"]
    assert db.query(OnboardingDocument).count() == 0
    assert client.get(f"/api/v1/inbox/conversations/{OTHER.lstrip('+')}").json()["campaign_contact"] is False


def _sent_days_ago(db, msg, days):
    msg.created_at = inbox.now() - timedelta(days=days)
    db.commit()


def test_catch_up_reads_the_files_the_reader_missed(db, tmp_path):
    import os
    from src.services import agent_controls, chat_documents
    tap_campaign(db)
    texts = {"pan.jpg": "INCOME TAX DEPARTMENT ABCDE1234F", "old_bill.jpg": "Invoice total amount payable thank you",
             "done.jpg": "GOVERNMENT OF INDIA 2345 6789 0123 Aadhaar", "other.jpg": "INCOME TAX DEPARTMENT"}
    reads = []

    def read(path, mime):
        reads.append(os.path.basename(path))
        return texts[os.path.basename(path)]

    # Missed while the switch was off; one already read; one from another team's chat.
    agent_controls.set_agent(db, "chat_documents", False, "admin@x")
    pan = _chat_file(db, tmp_path, "pan.jpg")
    old_bill = _chat_file(db, tmp_path, "old_bill.jpg")
    _sent_days_ago(db, old_bill, 10)
    done = _chat_file(db, tmp_path, "done.jpg")
    done.payload = {**done.payload, "document": {"key": "aadhaar", "label": "Aadhaar Card", "kept": True}}
    db.commit()
    other = _other_file(db, tmp_path)
    assert chat_documents.catch_up(db, read=read) == {"read": 0, "filed": 0, "not_recognised": 0}
    assert reads == []

    agent_controls.set_agent(db, "chat_documents", True, "admin@x")
    assert [m.message_id for m in chat_documents._waiting(db)] == [old_bill.message_id, pan.message_id]
    assert chat_documents.catch_up(db, read=read) == {"read": 2, "filed": 1, "not_recognised": 1}
    assert sorted(reads) == ["old_bill.jpg", "pan.jpg"]
    db.refresh(old_bill)
    assert old_bill.payload["document"] == {"key": None}
    assert not conv(db).needs_attention                          # an old file is not flagged
    assert db.query(OnboardingDocument).filter_by(phone=PHONE).one().doc_type == "pan"
    db.refresh(other)
    assert "document" not in other.payload
    # Nothing is read twice.
    assert chat_documents.catch_up(db, read=read)["read"] == 0 and len(reads) == 2


def test_catch_up_flags_a_recent_file_it_cannot_place(db, tmp_path):
    from src.services import chat_documents
    tap_campaign(db)
    _chat_file(db, tmp_path, "bill.jpg")
    out = chat_documents.catch_up(db, read=lambda p, m: "Invoice total amount payable thank you for shopping")
    assert out == {"read": 1, "filed": 0, "not_recognised": 1}
    assert conv(db).needs_attention and "could not recognise" in conv(db).attention_reason


def test_catch_up_for_one_person_and_after_each_message(db, tmp_path, monkeypatch):
    from src.services import chat_documents
    tap_campaign(db)
    mine = _chat_file(db, tmp_path, "mine.jpg")
    other = _other_file(db, tmp_path, campaign=True)
    read = lambda p, m: "INCOME TAX DEPARTMENT ABCDE1234F"   # noqa: E731
    assert chat_documents.catch_up(db, read=read, phone=OTHER) == {"read": 1, "filed": 1, "not_recognised": 0}
    db.refresh(mine)
    assert "document" not in mine.payload
    db.refresh(other)
    assert other.payload["document"]["key"] == "pan"

    # The pipeline's step reads the person's earlier files too, right after their new message.
    calls = []
    monkeypatch.setattr(chat_documents, "catch_up", lambda db_, phone=None, **kw: calls.append(phone) or {})
    monkeypatch.setattr(chat_documents, "process", lambda db_, msg, **kw: None)
    from src import database
    monkeypatch.setattr(database, "SessionLocal", TestingSessionLocal)
    latest = say(db, "sent you my PAN")
    chat_documents.process_in_background([latest.message_id])
    assert calls == [PHONE]


def test_the_catch_up_command_only_counts_without_run(db, tmp_path, monkeypatch, capsys):
    from src import database
    from src.services import chat_documents
    tap_campaign(db)
    _chat_file(db, tmp_path, "x.jpg")
    monkeypatch.setattr(database, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_documents, "catch_up", lambda db_: pytest.fail("must not read without --run"))
    assert chat_documents.main(["--catch-up"]) == 0
    assert "1 file(s) of 1 campaign contact(s) were never read." in capsys.readouterr().out
    monkeypatch.setattr(chat_documents, "catch_up", lambda db_: {"read": 1, "filed": 1, "not_recognised": 0})
    assert chat_documents.main(["--catch-up", "--run"]) == 0
    assert "Read: 1. Filed: 1. Not recognised: 0." in capsys.readouterr().out


# --- HDFC and ESAF campaigns (29 Dec 2026) -----------------------------------

def _bank_campaign(db, partner):
    """Send PHONE a newer campaign whose template was written for HDFC or ESAF."""
    template_id, campaign_id = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(WhatsAppTemplate(template_id=template_id, name=f"{partner} intro", body="Namaste {{1}}",
                            language_code="en", buttons=campaign_buttons.quick_replies("en"),
                            generation={"partner": partner}))
    db.add(WhatsAppCampaign(campaign_id=campaign_id, name=partner, template_id=template_id,
                            data_source_type="scraped", status="COMPLETED", total_contacts=1))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=campaign_id, phone=PHONE,
                                     status="READ", provider_message_id=f"wamid.{partner}",
                                     sent_at=datetime.now(timezone.utc)))
    db.commit()


def test_an_esaf_campaigns_lead_is_asked_no_pin_and_10th_is_enough(db):
    _bank_campaign(db, "esaf")
    tap_campaign(db)
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_EDUCATION
    assert c.bot_data["partner"] == "esaf" and c.bot_data["esaf"] is True
    assert [b["id"] for b in StubMeta.sent[-1][3]] == ["edu:10", "edu:grad", "edu:other"]
    qualify(db, "10")
    c = conv(db)
    body = StubMeta.sent[-1][2]
    assert c.bot_step == onboarding_bot.ESAF_REGISTRATION and c.bot_data["education"] == "10"
    assert "₹2,100" in body and "₹1,300 + GST" in body and "zero" not in body.lower()
    assert "SBI" not in body
    tap(db, "esafreg:yes")
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_DOCS and c.bot_data["registration_ok"] is True
    assert "Bank proof in your name" in StubMeta.sent[-1][2]
    # Never asked the SBI investment.
    assert not any("3–5 lakh" in (m[2] or "") for m in StubMeta.sent)


def test_an_esaf_lead_below_10th_is_told_politely(db):
    _bank_campaign(db, "esaf")
    tap_campaign(db)
    qualify(db, "other")
    assert conv(db).bot_step == onboarding_bot.NOT_ELIGIBLE


def test_saying_no_to_the_esaf_registration_closes_it(db):
    _bank_campaign(db, "esaf")
    tap_campaign(db)
    qualify(db, "grad")
    tap(db, "esafreg:no")
    c = conv(db)
    assert c.bot_step == onboarding_bot.ESAF_DECLINED and c.bot_data["registration_ok"] is False


def test_an_hdfc_lead_in_himachal_is_served_and_asked_no_investment(db):
    _bank_campaign(db, "hdfc")
    tap_campaign(db)
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_PIN and c.bot_data["partner"] == "hdfc"
    say(db, "171001")
    c = conv(db)
    assert c.bot_step == onboarding_bot.AWAIT_EDUCATION and c.bot_data["coverage"]["served"] is True
    qualify(db, "12")
    c = conv(db)
    body = StubMeta.sent[-1][2]
    assert c.bot_step == onboarding_bot.AWAIT_DOCS
    assert "PAN Card" in body and "Passport Size Photo" in body
    assert not any("3–5 lakh" in (m[2] or "") for m in StubMeta.sent)
    assert not any("SBI" in (m[2] or "") for m in StubMeta.sent if m[1] == PHONE)
    assert c.disposition == "int_hdfc"
    assert onboarding_bot.documents_for(c) is onboarding_bot.HDFC_DOCUMENTS


def test_sbi_campaigns_are_unchanged_by_the_banks():
    from src.services import bank_partners
    plain = WhatsAppConversation(phone=PHONE, bot_data={"lang": "en"})
    assert bank_partners.of_conversation(plain) == "sbi"
    text = bot_messages.MESSAGES["en"]["ask_pin"]
    assert bank_partners.for_bank(text, "sbi") == text


def test_the_banks_name_replaces_sbi_in_the_bots_texts():
    from src.services import bank_partners
    assert bank_partners.for_bank("Open an SBI Customer Service Point", "hdfc") == \
        "Open an HDFC Bank Customer Service Point"
    assert bank_partners.for_bank("Open an SBI Customer Service Point", "esaf") == "Open an ESAF Bank Banking Agent"
    confirm = bot_messages.MESSAGES["en"].get("ask_pin", "")
    assert "SBI" not in bank_partners.for_bank(confirm + " SBI CSP", "hdfc")


def test_an_hdfc_or_esaf_nudge_names_their_bank(db):
    from src.services import contact_channels, nudge_messages
    from src.models.inbox import FollowUp
    _bank_campaign(db, "hdfc")
    tap_campaign(db)
    c = conv(db)
    f = FollowUp(followup_id=uuid.uuid4().hex, phone=PHONE, purpose="callback_confirm",
                 due_at=datetime.now(timezone.utc), channel="whatsapp_nudge")
    out = contact_channels.WhatsAppNudge().reach(db, c, f)
    assert out.ok
    assert "SBI" not in StubMeta.sent[-1][2]
    # A nudge whose words name SBI reads HDFC Bank's name for an HDFC lead.
    from src.services import bank_partners
    written = next(t for t in nudge_messages.TEXT["more_info"].values() if "SBI" in t)
    assert "SBI" not in bank_partners.for_bank(written, "hdfc")


def test_the_lead_journey_follows_their_banks_steps(db):
    from src.services import lead_journey
    _bank_campaign(db, "esaf")
    tap_campaign(db)
    qualify(db, "10")
    tap(db, "esafreg:yes")
    j = lead_journey.build(db, conv(db))
    keys = [f["key"] for f in j["funnel"]]
    assert keys == lead_journey.FUNNELS["esaf"] and "pin" not in keys and "investment" not in keys
    reached = {f["key"] for f in j["funnel"] if f["at"]}
    assert {"interested", "language", "education", "registration"} <= reached
    assert j["programme"] == "esaf" and j["journey"] == "esaf"
    assert lead_journey.FUNNELS["hdfc"] == ["campaign", "interested", "language", "pin", "education", "docs_ready",
                                            "uploaded", "handed_over"]


def test_int_hdfc_is_a_disposition_that_moves_the_programme(db):
    from src.services import dispositions, handover
    assert dispositions.label("int_hdfc") == "Interested in HDFC"
    tap_campaign(db)
    c = conv(db)
    handover.record(db, c, "int_hdfc", "test@eko.in")
    db.commit()
    assert handover.programme(conv(db)) == "hdfc"


# --- More hard questions reach Claude for a draft; none get stuck (1 Jan 2027) ------------

def _at_invest(db):
    tap_campaign(db)
    say(db, SERVED_PIN)
    qualify(db)
    assert conv(db).bot_step == onboarding_bot.AWAIT_INVEST


def test_a_question_in_a_paused_chat_gets_a_claude_draft_and_nothing_is_sent(db):
    # The 17 Dec 2026 case: a campaign chat at the investment question, bot paused, their own
    # words flagged for the team, and no claude_ask at all. Now Claude is asked too.
    from src.services import claude_answers, tickets
    _at_invest(db)
    c = conv(db)
    c.bot_paused = True
    db.commit()
    count = len(StubMeta.sent)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    c = conv(db)
    assert len(StubMeta.sent) == count                     # the bot stays quiet
    assert c.needs_attention and c.attention_reason == "Kya aap Sunday ko bhi baat karte ho?"
    assert tickets.open_ticket(db, PHONE) is not None
    ask = c.bot_data["claude_ask"]
    assert ask["state"] == "waiting" and ask["source"] == "bot_paused" and ask["programme"] == "sbi"
    waiting = claude_answers.pending(db)
    assert [w["id"] for w in waiting] == [ask["id"]]
    done = claude_answers.ingest(db, ask["id"], _claude_json(can_answer=True, answer="Haan ji, Sunday ko bhi likhiye."))
    assert done["draft"] and len(StubMeta.sent) == count   # a draft for the team, never sent by Claude
    assert conv(db).bot_data["claude_ask"]["state"] == "draft"


def test_a_paused_chat_sends_no_plain_reply_or_voice_note_to_claude(db, heard):
    _at_invest(db)
    c = conv(db)
    c.bot_paused = True
    db.commit()
    say(db, "ok")
    assert "claude_ask" not in (conv(db).bot_data or {})
    heard.update(text="Kya aap Sunday ko bhi baat karte ho", language="hi")
    _voice(db, "v-paused")
    c = conv(db)
    assert c.needs_attention and c.attention_reason.startswith("Kya aap Sunday")
    assert "claude_ask" not in (c.bot_data or {})          # a transcript can be wrong: a person listens


def test_a_switched_off_bot_also_sends_its_questions_to_claude(db):
    _at_invest(db)
    onboarding_bot.save_settings(db, False, ["Interested"])
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    assert conv(db).bot_data["claude_ask"]["source"] == "bot_paused"


def test_a_question_at_the_investment_step_keeps_its_claude_ask_after_the_pacing_write(db, monkeypatch):
    monkeypatch.setattr(onboarding_bot, "FALLBACK_GAP", timedelta(0))
    _at_invest(db)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    first = conv(db).bot_data["claude_ask"]
    assert first["state"] == "waiting" and first["source"] == "bot"
    # Past the questions-in-a-row limit the bot goes quiet, but every question still reaches Claude.
    monkeypatch.setattr(onboarding_bot, "MAX_QUESTION_STREAK", 1)
    say(db, "Kya holiday par bhi office khula rehta hai?")
    second = conv(db).bot_data["claude_ask"]
    assert second["id"] != first["id"] and "holiday" in second["question"] and second["state"] == "waiting"


def test_tapping_the_campaign_button_again_keeps_the_question_waiting_for_claude(db):
    from src.services import claude_answers
    _at_invest(db)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    ask = conv(db).bot_data["claude_ask"]
    tap_campaign(db)                                      # starts the questions over
    c = conv(db)
    assert c.bot_data["claude_ask"] == ask and c.needs_attention
    assert [w["id"] for w in claude_answers.pending(db)] == [ask["id"]]


def test_a_chat_not_from_a_campaign_is_left_alone_unless_already_with_the_team(db):
    from src.services import claude_answers, tickets
    db.query(WhatsAppCampaignRecipient).delete()          # no campaign ever reached this number
    db.commit()
    say(db, "What is the timing of your office tomorrow?")   # another team's chat
    c = conv(db)
    assert not c.needs_attention and "claude_ask" not in (c.bot_data or {})
    assert tickets.open_ticket(db, PHONE) is None and StubMeta.sent == []
    # Left with DISHA's team earlier: a typed question gets a ticket and a Claude draft, nothing sent.
    c.needs_attention, c.attention_reason = True, "Marked earlier"
    db.commit()
    say(db, "Can I open the counter in my brother's shop?")
    c = conv(db)
    assert StubMeta.sent == []
    assert c.attention_reason == "Can I open the counter in my brother's shop?"
    assert tickets.open_ticket(db, PHONE) is not None
    ask = c.bot_data["claude_ask"]
    assert ask["source"] == "not_campaign" and ask["programme"] == claude_answers.UNKNOWN
    assert "campaign" not in c.bot_data and "campaign_lang" not in c.bot_data
    prompt = claude_answers.pending(db)[0]["prompt"]
    assert "NOT known" in prompt and "can_answer" in prompt and "They are in the SBI flow" not in prompt
    say(db, "thanks")                                    # not a question: nothing new for Claude
    assert conv(db).bot_data["claude_ask"]["id"] == ask["id"]


def test_a_wait_that_ran_out_is_left_with_the_team_once_and_not_counted(db):
    from src.services import claude_answers
    _at_invest(db)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    c = conv(db)
    old = (inbox.now() - claude_answers.WAIT - timedelta(minutes=1)).isoformat()
    c.bot_data = {**c.bot_data, "claude_ask": {**c.bot_data["claude_ask"], "at": old}}
    db.commit()
    assert claude_answers.pending_questions(db) == []
    a = conv(db).bot_data["claude_ask"]
    assert a["state"] == "left" and a["expired"] is True and a["left_at"] and "6 hours" in a["why"]
    assert claude_answers.asked_today(db) == 0             # it never reached Claude
    assert claude_answers.expire_waits(db) == 0            # idempotent
    assert conv(db).bot_data["claude_ask"]["left_at"] == a["left_at"]
    assert conv(db).needs_attention                        # still the team's


def test_a_wait_is_left_when_the_window_closed_or_a_person_answered_first(db):
    from src.services import claude_answers, tickets
    _at_invest(db)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    tickets.resolve(db, PHONE, "admin@eko.co.in")
    c = conv(db)
    c.needs_attention = False
    db.commit()
    assert claude_answers.expire_waits(db) == 1
    assert "person answered" in conv(db).bot_data["claude_ask"]["why"]
    # The 24-hour window closed while it waited.
    c = conv(db)
    c.needs_attention = True
    c.bot_data = {**c.bot_data, "claude_ask": {**c.bot_data["claude_ask"], "state": "waiting",
                                                 "at": inbox.now().isoformat()}}
    c.last_inbound_at = inbox.now() - timedelta(hours=24)
    db.commit()
    tickets.raise_or_update(db, c)
    db.commit()
    assert claude_answers.pending_questions(db) == []
    assert "window closed" in conv(db).bot_data["claude_ask"]["why"]


def test_real_question_tells_a_question_from_a_call_request():
    from src.services import claude_answers
    assert not claude_answers.real_question("call me")
    assert not claude_answers.real_question("I want to talk to a person")
    assert not claude_answers.real_question("Can someone call me?")
    assert not claude_answers.real_question("link nahi khul raha, bahut problem ho rahi hai")
    assert claude_answers.real_question("Call me, what documents are needed?")
    assert claude_answers.real_question("mujhe call karo, kitna paisa lagega")
    assert claude_answers.real_question("फॉर्म कब तक अप्रूव होगा")


def test_the_agent_quality_page_counts_claudes_answers(db, client):
    from src.services import claude_answers
    r = client.get("/api/v1/inbox/claude-answers")
    assert r.status_code == 200
    s = r.json()
    assert s["asked"] == {"today": 0, "week": 0} and s["waiting"] == 0 and s["warning"] is False
    # A question left for the team with Claude switched off: the warning shows.
    from src.services import agent_controls
    agent_controls.set_agent(db, "claude_answers", False, "admin@eko.co.in")
    _at_invest(db)
    say(db, "Kya aap Sunday ko bhi baat karte ho?")
    s = client.get("/api/v1/inbox/claude-answers").json()
    assert s["on"] is False and s["left_for_team_week"] == 1 and s["asked"]["week"] == 0 and s["warning"] is True
    # On again: asked, drafted, sent by a person.
    agent_controls.set_agent(db, "claude_answers", True, "admin@eko.co.in")
    say(db, "Kya holiday par bhi office khula rehta hai?")
    s = client.get("/api/v1/inbox/claude-answers").json()
    assert s["waiting"] == 1 and s["asked"]["today"] == 1 and s["warning"] is False
    assert s["by_source"][0]["source"] == "bot"
    ask_id = claude_answers.pending(db)[0]["id"]
    claude_answers.ingest(db, ask_id, _claude_json(can_answer=True, answer="Haan ji, holiday par bhi likhiye."))
    claude_answers.send_draft(db, conv(db), "admin@eko.co.in")
    s = client.get("/api/v1/inbox/claude-answers").json()
    assert s["drafts"]["week"] == 1 and s["sent"]["week"] == 1 and s["waiting"] == 0 and s["left"]["week"] == 0
    assert s["budget"]["questions_today"] == 1
    text = r.text + client.get("/api/v1/inbox/claude-answers").text
    assert PHONE not in text and PHONE.lstrip("+") not in text and "Ravi" not in text and "holiday" not in text


# --- Answers for the programme the lead chose (31 Dec 2026) -----------------------------------

def _on_programme(db, bank):
    """A DISHA lead moved to ESAF (said yes after "SBI investment No") or brought by an HDFC campaign."""
    from sqlalchemy.orm.attributes import flag_modified
    tap_campaign(db)
    c = conv(db)
    c.bot_data = {**(c.bot_data or {}), **({"esaf": True} if bank == "esaf" else {"partner": bank})}
    flag_modified(c, "bot_data")
    db.commit()


_COMMISSION_FIGURE = re.compile(r"₹\s?\d[\d,]*\s*(/|a |per |mahina|month|महीना)|33,768|15,000|1 lakh\+")


def test_an_esaf_lead_asking_the_fees_gets_esaf_s_answer_and_never_no_investment(db):
    from src.services import website_replies
    _on_programme(db, "esaf")
    say(db, "Apply karne ki fees kitni hai?")
    said = StubMeta.sent[-1][2]
    assert "₹2,100" in said and "₹1,300 + GST" in said and "10th" in said
    assert "3–5" not in said and "SBI" not in said and not website_replies.breaks_rules(said)
    assert "koi investment nahi" not in said.lower() and "no investment" not in said.lower()
    # Earnings: a commission on every transaction, never a figure.
    say(db, "kitni kamaai hogi?")
    said = StubMeta.sent[-1][2]
    assert "commission" in said.lower() and "₹" not in said and not _COMMISSION_FIGURE.search(said)


def test_an_hdfc_lead_gets_hdfc_s_answer_and_never_banking_touch_point(db):
    _on_programme(db, "hdfc")
    say(db, "How much investment is needed?")
    said = StubMeta.sent[-1][2]
    assert "HDFC Bank Kiosk Operator" in said and "₹1–3 lakh" in said
    assert "3–5" not in said and "touch point" not in said.lower() and "touchpoint" not in said.lower()
    say(db, "Who can apply, what is the eligibility?")
    said = StubMeta.sent[-1][2]
    assert "12th" in said and all(d in said for d in ("Hamirpur", "Sirmaur", "Una", "Bilaspur", "Mandi"))
    assert "touch point" not in said.lower() and "700" not in said


def test_an_sbi_lead_s_fee_answer_keeps_its_figures_without_banned_words(db):
    from src.services import website_replies
    tap_campaign(db)
    say(db, "Apply karne ki fees kitni hai?")
    said = StubMeta.sent[-1][2]
    assert said.startswith("Apply karne ki koi fee nahi hai.") and "₹3–5 lakh" in said and "₹2,100" in said
    assert not website_replies.breaks_rules(said)


def test_an_sbi_only_faq_entry_is_never_sent_to_an_esaf_lead(db):
    """CIBIL 700+ is SBI's rule: an ESAF lead's question goes to the team instead."""
    _on_programme(db, "esaf")
    say(db, "CIBIL score kitna chahiye?")
    assert "700" not in StubMeta.sent[-1][2] and conv(db).needs_attention


def test_a_learned_answer_for_another_programme_or_breaking_the_word_rules_is_not_reused(db, monkeypatch):
    from src.services import claude_answers
    entry = {"id": "x1", "programme": "sbi", "answers": {"en": "Yes, the SBI branch is near you."}}
    monkeypatch.setattr(claude_answers, "on", lambda db: True)
    monkeypatch.setattr(claude_answers, "match", lambda db, said: entry)
    _on_programme(db, "esaf")
    say(db, "Is there a branch near my village?")
    assert "SBI branch" not in StubMeta.sent[-1][2] and conv(db).needs_attention
    assert conv(db).bot_data["claude_ask"]["learned_id"] is None


def test_a_learned_answer_breaking_the_word_rules_is_not_sent(db, monkeypatch):
    from src.services import claude_answers
    entry = {"id": "x2", "programme": "sbi", "answers": {"en": "Yes, it is completely free and guaranteed."}}
    monkeypatch.setattr(claude_answers, "on", lambda db: True)
    monkeypatch.setattr(claude_answers, "match", lambda db, said: entry)
    tap_campaign(db)
    say(db, "Is there a branch near my village?")
    assert "guaranteed" not in StubMeta.sent[-1][2] and conv(db).needs_attention


def test_no_faq_text_in_eko_knowledge_uses_a_banned_word_in_any_language():
    """The owner, 31 Dec 2026: never free, guaranteed, RBI approved, official, zero/no investment."""
    from src.services import eko_knowledge, website_replies
    for f in eko_knowledge.FAQ:
        for lang in f["answer"]:
            text = eko_knowledge.answer(f["id"], lang)
            assert not website_replies.breaks_rules(text), (f["id"], lang, text)
