"""
The Applications tab: who has applied through the WhatsApp onboarding bot,
how far they got, and whether they qualify.

Strongly qualified is the team's definition: a PIN in our area, at least
12th / Diploma, and Yes to investing ₹3–5 lakh.
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import ApplicationRemoval
from src.models.inbox import OnboardingDocument, WhatsAppConversation, WhatsAppMessage
from src.services import onboarding_bot as bot

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

SERVED = {"pincode": "363520", "place": "Chotila", "distance_km": 0.0, "served": True}

PEOPLE = {
    # phone: (name, step, bot_data, submitted)
    "+919000000001": ("Strong & submitted", bot.SUBMITTED,
                      {"coverage": SERVED, "education": "grad", "franchise": True, "can_invest": True}, True),
    "+919000000002": ("Strong, no docs yet", bot.AWAIT_UPLOAD,
                      {"coverage": SERVED, "education": "12", "franchise": False, "can_invest": True}, False),
    "+919000000003": ("Below 12th", bot.NOT_ELIGIBLE, {"coverage": SERVED, "education": "other"}, False),
    # Recorded before the PIN result was kept: a not-served PIN ends at NOT_SERVED.
    "+919000000004": ("Outside the area", bot.NOT_SERVED, {"coverage": {"pincode": "110001"}}, False),
    "+919000000005": ("Cannot invest", bot.NOT_INVESTING,
                      {"coverage": SERVED, "education": "12", "franchise": False, "can_invest": False}, False),
    "+919000000006": ("Asked for PIN", bot.AWAIT_PIN, {"pin_attempts": 0}, False),
    "+919000000007": ("Webinar only", bot.WEBINAR_CONFIRMED, {"webinar": {"answer": "yes"}}, False),
    "+919000000008": ("Never in the bot", None, None, False),
    # In the bot, but no AutoGMap campaign reached them: another team's contact.
    "+919000000009": ("Existing CSP", bot.AWAIT_PIN, {"pin_attempts": 0}, False),
}
NOT_OURS = {"+919000000009"}


GEO = {"363520": {"state": "Gujarat", "district": "Surendranagar", "tehsil": "Chotila"},
       "110001": {"state": "Delhi", "district": "New Delhi", "tehsil": None}}
COORDS = {"363520": (22.42, 71.19), "110001": (28.63, 77.22)}
LOOKUPS = []


def _locate(pin):
    if pin not in COORDS:
        raise LookupError(pin)
    return COORDS[pin]


@pytest.fixture
def client(monkeypatch):
    from src.services import pincode_coverage
    LOOKUPS.clear()
    monkeypatch.setattr(pincode_coverage, "geography",
                        lambda db, pin: LOOKUPS.append(pin) or GEO.get(pin))
    monkeypatch.setattr(pincode_coverage, "locate", _locate)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)
    for phone, (name, step, data, submitted) in PEOPLE.items():
        db.add(WhatsAppConversation(phone=phone, profile_name=name, bot_step=step, bot_data=data,
                                    last_message_at=now, documents_submitted_at=now if submitted else None))
    db.flush()
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    db.add(WhatsAppCampaign(campaign_id="C0", name="Earlier campaign", data_source_type="scraped", status="COMPLETED",
                            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    for i, phone in enumerate(p for p in PEOPLE if p not in NOT_OURS):
        db.add(WhatsAppCampaignRecipient(recipient_id=f"R0-{i}", campaign_id="C0", phone=phone, status="DELIVERED",
                                         provider_message_id=f"wamid.0.{i}"))
    for key in ("pan", "aadhaar", "photo", "cibil"):
        db.add(OnboardingDocument(document_id=f"d-{key}", phone="+919000000001", doc_type=key,
                                  original_name=f"{key}.pdf", stored_path=f"/x/{key}.pdf",
                                  content_type="application/pdf", size_bytes=10))
    db.add(OnboardingDocument(document_id="d2-pan", phone="+919000000002", doc_type="pan",
                              stored_path="/x/p.pdf", content_type="application/pdf", size_bytes=10))
    db.commit()
    db.close()

    def override():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    from src.models import User
    from src.routers.auth import current_user
    app.dependency_overrides[get_db] = override
    app.dependency_overrides[current_user] = lambda: User(email="reviewer@eko.co.in", full_name="Reviewer",
                                                          role="manager", status="APPROVED")
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(current_user, None)


def _by_phone(client, **params):
    out = client.get("/api/v1/applications", params=params).json()
    return out["stats"], {a["phone"]: a for a in out["items"]}


def test_people_in_the_onboarding_or_guidance_flow_are_applications(client):
    stats, apps = _by_phone(client)
    assert set(apps) == {f"+91900000000{i}" for i in range(1, 8)}
    assert stats["total"] == 7
    # Asking for personal guidance counts, shown at its own stage.
    assert apps["+919000000007"]["stage"] == bot.STEP_LABELS[bot.WEBINAR_CONFIRMED]
    assert apps["+919000000007"]["verdict"] == "In progress"


def test_the_totals_follow_the_teams_definitions(client):
    stats, apps = _by_phone(client)
    stats.pop("kiosk")  # the Kiosk form's own counts (test_kiosk_form_leads)
    assert stats == {"total": 7, "pin_qualified": 4, "strongly_qualified": 2,
                     "not_qualified": 3, "submitted": 1, "esaf": 0, "removed": 0}
    assert apps["+919000000001"]["verdict"] == "Strongly qualified"
    assert apps["+919000000002"]["strongly_qualified"] is True
    assert apps["+919000000003"]["not_qualified_reasons"] == ["Below 12th"]
    assert apps["+919000000004"]["not_qualified_reasons"] == ["Not qualified for SBI branch code"]
    assert apps["+919000000004"]["verdict"] == "Not qualified for SBI branch code"
    assert apps["+919000000005"]["not_qualified_reasons"] == ["Cannot invest ₹3–5 lakh"]
    assert apps["+919000000006"]["verdict"] == "In progress"


def test_each_row_shows_qualification_stage_and_documents(client):
    _, apps = _by_phone(client)
    first = apps["+919000000001"]
    assert first["qualification"] == "Graduate / Post-Grad"
    assert first["stage"] == "Documents submitted"
    assert (first["documents_count"], first["documents_total"]) == (4, len(bot.DOCUMENTS))
    assert first["required_documents_done"] is True and first["submitted"] is True
    second = apps["+919000000002"]
    assert second["qualification"] == "12th / Diploma"
    assert second["required_documents_done"] is False


def test_comments_are_added_shown_and_deleted(client):
    r = client.post("/api/v1/applications/919000000002/comments", json={"body": "Called, will upload tonight"})
    assert r.status_code == 200, r.text
    _, apps = _by_phone(client)
    [c] = apps["+919000000002"]["comments"]
    assert c["body"] == "Called, will upload tonight" and c["author"]
    assert client.delete(f"/api/v1/applications/comments/{c['comment_id']}").status_code == 200
    _, apps = _by_phone(client)
    assert apps["+919000000002"]["comments"] == []


def test_a_comment_on_someone_who_has_not_applied_is_refused(client):
    r = client.post("/api/v1/applications/919000000008/comments", json={"body": "x"})
    assert r.status_code == 404


def test_removing_keeps_the_chat_and_restore_brings_it_back(client):
    assert client.delete("/api/v1/applications/919000000005").status_code == 200
    stats, apps = _by_phone(client)
    assert "+919000000005" not in apps and stats["total"] == 6 and stats["removed"] == 1
    _, removed = _by_phone(client, removed=True)
    assert list(removed) == ["+919000000005"]

    db = TestingSessionLocal()
    assert db.get(WhatsAppConversation, "+919000000005") is not None  # the Inbox keeps it
    db.close()

    assert client.post("/api/v1/applications/919000000005/restore").status_code == 200
    stats, apps = _by_phone(client)
    assert "+919000000005" in apps and stats["removed"] == 0


def test_the_bot_now_records_whether_a_pin_was_served(monkeypatch):
    from src.services import pincode_coverage
    monkeypatch.setattr(pincode_coverage, "check",
                        lambda db, pin: {"status": "not_served", "pincode": pin, "distance_km": 80.0})
    monkeypatch.setattr(bot, "_say", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_t", lambda *a, **k: "")
    monkeypatch.setattr(bot, "_lang", lambda *a, **k: "en")
    conv = WhatsAppConversation(phone="+919000000099", bot_step=bot.AWAIT_PIN, bot_data={})
    msg = WhatsAppMessage(message_id="m", phone=conv.phone, direction="IN", kind="text", body="110001")
    bot._on_pin(None, conv, msg)
    # Outside our area, they carry on (2026-10-23); the note says the PIN was not served.
    assert conv.bot_data["coverage"]["served"] is False and conv.bot_step == bot.AWAIT_EDUCATION


def test_each_application_shows_its_own_state_district_and_tehsil(client):
    _, apps = _by_phone(client)
    assert (apps["+919000000001"]["state"], apps["+919000000001"]["district"], apps["+919000000001"]["tehsil"]) ==         ("Gujarat", "Surendranagar", "Chotila")
    assert apps["+919000000004"]["district"] == "New Delhi" and apps["+919000000004"]["tehsil"] is None
    assert apps["+919000000006"]["state"] is None  # no PIN given yet


def test_a_pin_is_looked_up_once_and_kept(client):
    _by_phone(client)
    first = len(LOOKUPS)
    assert first == 5  # five applications have a PIN
    _by_phone(client)
    assert len(LOOKUPS) == first


def _add_branches():
    from src.models.location import Location
    from src.models.sbi_branch import SbiBranch
    db = TestingSessionLocal()
    for code, name, pin, ao, (lat, lng) in [("60104", "Chotila", "363520", "AO Ahmedabad", (22.42, 71.19)),
                                            ("497", "Viramgam", "382150", "AO Ahmedabad", (23.12, 72.04)),
                                            ("60086", "Vinchhiya", "360055", "AO Rajkot", (22.21, 71.38))]:
        db.add(SbiBranch(branch_code=code, branch_name=name, pincode=pin, module=ao))
        db.add(Location(location_id=f"loc-{pin}", pincode=pin, latitude=lat, longitude=lng,
                        radius_km=10, anchor_name=name, source_dataset="sbi_branches"))
    db.commit()
    db.close()


def test_each_application_shows_its_nearest_sbi_branch_and_ao(client):
    _add_branches()
    _, apps = _by_phone(client)
    assert apps["+919000000001"]["sbi_branch"] == {"branch_code": "60104", "branch_name": "Chotila",
                                                   "ao": "AO Ahmedabad", "pincode": "363520", "distance_km": 0.0}
    # Far away, still the nearest of the branches, with how far it is.
    # Delhi is over 700 km from any of our (Gujarat) branches: none is its branch.
    assert apps["+919000000004"]["sbi_branch"] is None
    assert apps["+919000000006"]["sbi_branch"] is None  # no PIN given yet


def test_a_branch_added_later_is_found_without_looking_the_pin_up_again(client):
    _, apps = _by_phone(client)
    assert apps["+919000000001"]["sbi_branch"] is None  # no branches yet
    looked_up = len(LOOKUPS)
    _add_branches()
    _, apps = _by_phone(client)
    assert apps["+919000000001"]["sbi_branch"]["branch_code"] == "60104"
    assert len(LOOKUPS) == looked_up


def test_a_pin_the_bot_could_not_place_comes_from_the_chat(client):
    db = TestingSessionLocal()
    for i, body in enumerate(["Interested", "mera pin 363 520 hai", "ok"]):
        db.add(WhatsAppMessage(message_id=f"m{i}", phone="+919000000006", direction="IN", kind="text", body=body,
                               created_at=datetime(2026, 10, 13, 10, i, tzinfo=timezone.utc)))
    db.commit()
    db.close()
    _, apps = _by_phone(client)
    asked = apps["+919000000006"]
    assert asked["pincode"] == "363520" and asked["pincode_unchecked"] is True
    assert asked["district"] == "Surendranagar"
    checked = apps["+919000000001"]
    assert checked["pincode"] == "363520" and checked["pincode_unchecked"] is False


def test_the_persona_is_the_category_the_business_was_found_as(client):
    from src.models import Business
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    db = TestingSessionLocal()
    db.add(Business(business_id="B1", job_id="J1", name="Patel Xerox", phone="+919000000001", category="Copy shop",
                    state="Gujarat", district="Surendranagar", source_query="q", dedup_key="k1"))
    db.add(WhatsAppCampaign(campaign_id="C1", name="Gujarat copy shops", data_source_type="scraped", status="COMPLETED"))
    db.add(WhatsAppCampaign(campaign_id="C2", name="Sheet upload", data_source_type="upload", status="COMPLETED"))
    db.add(WhatsAppCampaignRecipient(recipient_id="R1", campaign_id="C1", phone="+919000000001", business_id="B1",
                                     status="DELIVERED", provider_message_id="wamid.1"))
    db.add(WhatsAppCampaignRecipient(recipient_id="R2", campaign_id="C2", phone="+919000000002", name="Sunita",
                                     variables={"Category": "Kiosk"}, status="SENT", provider_message_id="wamid.2"))
    db.commit()
    db.close()
    _, apps = _by_phone(client)
    assert apps["+919000000001"]["category"] == "Copy shop"
    assert apps["+919000000002"]["category"] == "Kiosk"  # from the uploaded sheet's column
    assert apps["+919000000003"]["category"] is None    # not reached by a campaign


def test_someone_no_campaign_reached_is_not_an_application(client):
    stats, apps = _by_phone(client)
    assert "+919000000009" not in apps and stats["total"] == 7


def test_digits_inside_a_csp_code_are_not_a_pin(client):
    db = TestingSessionLocal()
    for i, body in enumerate(["425414", "Aapka CSP code?", "1A851679"]):
        db.add(WhatsAppMessage(message_id=f"c{i}", phone="+919000000006", direction="IN", kind="text", body=body,
                               created_at=datetime(2026, 10, 13, 11, i, tzinfo=timezone.utc)))
    db.commit()
    db.close()
    _, apps = _by_phone(client)
    assert apps["+919000000006"]["pincode"] == "425414"


def test_several_comments_are_kept_in_order_each_with_its_date(client):
    for body in ("Reached him, asked for CIBIL", "Called back: CIBIL sent, will submit tonight", "Submitted, forwarded to SBI"):
        assert client.post("/api/v1/applications/919000000002/comments", json={"body": body}).status_code == 200
    _, apps = _by_phone(client)
    comments = apps["+919000000002"]["comments"]
    assert [c["body"] for c in comments] == ["Reached him, asked for CIBIL",
                                             "Called back: CIBIL sent, will submit tonight", "Submitted, forwarded to SBI"]
    assert all(c["created_at"] and c["author"] == "Reviewer" for c in comments)


def test_each_row_says_when_the_lead_came_in(client):
    # Their first message or tap, not a later one, and not our own messages.
    db = TestingSessionLocal()
    at = lambda h: datetime(2026, 10, 14, h, 0, tzinfo=timezone.utc)
    for i, (direction, hour) in enumerate([("OUT", 6), ("IN", 8), ("IN", 9)]):
        db.add(WhatsAppMessage(message_id=f"lead-{i}", phone="+919000000002", direction=direction,
                               kind="text", body="x", created_at=at(hour)))
    db.commit()
    db.close()
    _, apps = _by_phone(client)
    assert apps["+919000000002"]["lead_at"].startswith("2026-10-14T08:00")
    # With no message of theirs recorded, when the conversation began.
    assert apps["+919000000001"]["lead_at"] == apps["+919000000001"]["started_at"]


def test_qualified_and_strongly_qualified_leads_are_kept_with_the_nearest_branch(client, monkeypatch):
    from src.models import Location, QualifiedLead
    from src.models.sbi_branch import SbiBranch
    from src.services import pincode_coverage
    db = TestingSessionLocal()
    # Two of our branches, and someone part-way: PIN in our area, education not answered yet.
    db.add(SbiBranch(branch_code="60108", branch_name="MULI", pincode="363510", circle="GANDHINAGAR",
                     module="AO Ahmedabad", region="5"))
    db.add(SbiBranch(branch_code="60077", branch_name="JASDAN", pincode="360050", circle="GANDHINAGAR",
                     module="AO RAJKOT", region="6"))
    db.add(Location(location_id="L1", pincode="363510", latitude=22.65, longitude=71.46))
    db.add(Location(location_id="L2", pincode="360050", latitude=22.04, longitude=71.20))
    db.add(WhatsAppConversation(phone="+919000000010", profile_name="Part-way", bot_step=bot.AWAIT_EDUCATION,
                                bot_data={"coverage": SERVED}, last_message_at=datetime.now(timezone.utc)))
    from src.models.whatsapp import WhatsAppCampaignRecipient
    db.add(WhatsAppCampaignRecipient(recipient_id="R0-x", campaign_id="C0", phone="+919000000010",
                                     status="DELIVERED", provider_message_id="wamid.0.x"))
    db.commit()
    # Chotila (363520) sits about 25 km from Muli and 60 km from Jasdan.
    def locate(pin):
        if pin != "363520":
            raise LookupError(pin)
        return 22.42, 71.20
    monkeypatch.setattr(pincode_coverage, "locate", locate)

    out = client.get("/api/v1/applications/qualified").json()
    leads = {a["phone"]: a for a in out["items"]}
    assert set(leads) == {"+919000000001", "+919000000002", "+919000000004", "+919000000010"}
    assert out["stats"]["strongly_qualified"] == 2 and out["stats"]["qualified"] == 1
    # A real PIN outside our SBI branch area is kept too, for another proposal (2026-10-23).
    assert out["stats"]["other_proposal"] == 1
    other = leads["+919000000004"]
    assert other["level"] == "Not qualified for SBI branch code" and other["still_qualified"]
    assert other["why"][0].startswith("PIN 110001 is outside our SBI branch area")
    strong = leads["+919000000001"]
    assert strong["level"] == "Strongly qualified" and strong["submitted"]
    assert strong["why"] == ["PIN 363520 is in our area (Chotila)", "Graduate or post-graduate", "Can invest ₹3–5 lakh"]
    assert strong["district"] == "Surendranagar" and strong["pincode"] == "363520"
    assert strong["branch"]["code"] == "60108" and strong["branch"]["ao"] == "AO Ahmedabad"
    part = leads["+919000000010"]
    assert part["level"] == "Qualified" and "Education not answered yet" in part["why"]

    # Saying later they cannot invest does not lose them: kept, marked as dropped.
    conv = db.get(WhatsAppConversation, "+919000000002")
    conv.bot_data = {**conv.bot_data, "can_invest": False}
    conv.bot_step = bot.NOT_INVESTING
    db.commit()
    again = {a["phone"]: a for a in client.get("/api/v1/applications/qualified").json()["items"]}
    assert again["+919000000002"]["level"] == "Strongly qualified"
    assert again["+919000000002"]["still_qualified"] is False
    assert again["+919000000002"]["now"].startswith("Not qualified now: cannot invest")
    assert db.query(QualifiedLead).count() == 4
    # A branch states away, kept before the 50 km limit, is cleared (Mohali was put at Viramgam).
    assert leads["+919000000004"]["branch"] is None
    far = db.get(QualifiedLead, "+919000000004")
    far.branch_code, far.branch_name, far.branch_circle, far.branch_distance_km = "497", "VIRAMGAM", "GANDHINAGAR", 905.0
    delhi = db.get(WhatsAppConversation, "+919000000004")
    delhi.bot_data = {**delhi.bot_data, "coverage": {**delhi.bot_data["coverage"], "coords": [28.63, 77.22]}}
    db.commit()
    client.get("/api/v1/applications/qualified")
    db.refresh(far)
    assert far.branch_code is None and far.branch_circle is None and far.branch_distance_km is None
    db.close()


# --- The call-recorder app's list of numbers (11 Nov 2026) -------------------------------------

KEY = "k" * 32


def test_the_call_recorder_app_gets_only_the_applications_numbers(client, monkeypatch):
    monkeypatch.setenv("CALL_RECORDER_API_KEY", KEY)
    client.delete("/api/v1/applications/919000000005")     # taken off the tab: not recorded
    r = client.get("/api/v1/call-recorder/numbers", headers={"X-API-Key": KEY})
    assert r.status_code == 200
    body = r.json()
    _, apps = _by_phone(client)
    got = {n["phone"]: n for n in body["numbers"]}
    assert set(got) == set(apps) and body["count"] == len(apps)
    assert "+919000000005" not in got and "+919000000008" not in got and "+919000000009" not in got
    assert got["+919000000001"] == {**got["+919000000001"], "local": "9000000001", "name": "Strong & submitted"}
    # Names and numbers only: nothing else about the person.
    assert set(got["+919000000001"]) == {"phone", "local", "name", "since", "test"}
    assert not any(n["test"] for n in body["numbers"])


@pytest.mark.parametrize("server_key, sent", [
    (KEY, None), (KEY, "wrong"), ("", ""), ("short", "short"),
])
def test_the_call_recorder_list_needs_the_right_key(client, monkeypatch, server_key, sent):
    monkeypatch.setenv("CALL_RECORDER_API_KEY", server_key)
    headers = {"X-API-Key": sent} if sent is not None else {}
    assert client.get("/api/v1/call-recorder/numbers", headers=headers).status_code == 401


# --- Call recordings from the call-recorder app (11 Nov 2026) ----------------------------------

@pytest.fixture
def recordings_dir(tmp_path, monkeypatch):
    from src.models import User
    from src.routers.auth import current_user
    from src.services import call_recordings
    monkeypatch.setattr(call_recordings, "RECORDINGS_DIR", str(tmp_path))
    monkeypatch.setenv("CALL_RECORDER_API_KEY", KEY)
    # Recordings are the owner's alone (19 Nov 2026): these tests listen as the admin.
    app.dependency_overrides[current_user] = lambda: User(email="mansi@eko.co.in", full_name="Mansi",
                                                          role="admin", status="APPROVED")
    return tmp_path


def _upload(client, phone, rid="r1", data=b"ID3audio", ctype="audio/mpeg", key=KEY):
    return client.post("/api/v1/call-recorder/recordings", headers={"X-API-Key": key},
                       data={"phone": phone, "recording_id": rid, "direction": "incoming",
                             "started_at": "2026-11-11 10:05:00", "duration_seconds": "95"},
                       files={"file": ("call.mp3", data, ctype)})


def test_an_uploaded_recording_of_an_applicant_is_kept_and_shown(client, recordings_dir):
    r = _upload(client, "09000000001")          # the phone's own form of +919000000001
    assert r.status_code == 201
    again = _upload(client, "+91 90000 00001")   # the same recording sent twice: kept once
    assert again.json()["recording_id"] == r.json()["recording_id"]
    rows = client.get("/api/v1/inbox/conversations/919000000001/recordings").json()
    assert len(rows) == 1 and rows[0]["direction"] == "in" and rows[0]["duration_seconds"] == 95
    assert rows[0]["started_at"].startswith("2026-11-11T04:35")     # 10:05 India time
    audio = client.get(f"/api/v1/call-recordings/{rows[0]['recording_id']}/audio")
    assert audio.status_code == 200 and audio.content == b"ID3audio"


def test_a_call_with_someone_not_on_the_applications_tab_is_refused(client, recordings_dir):
    assert _upload(client, "+919000000008").status_code == 422       # never in the bot
    assert _upload(client, "+919811111111").status_code == 422       # anyone else
    assert _upload(client, "+919000000001", ctype="application/pdf", data=b"%PDF").status_code == 422
    assert _upload(client, "+919000000001", key="wrong" * 6).status_code == 401
    assert list(recordings_dir.iterdir()) == []


def test_new_recordings_are_fetched_from_the_apps_endpoint(client, recordings_dir, monkeypatch):
    from src.services import call_recordings
    monkeypatch.setenv("CALL_RECORDINGS_SOURCE_URL", "https://recorder.example/api/recordings")
    calls = []

    class Resp:
        def __init__(self, body=None, content=b"", ctype="audio/mp4"):
            self.body, self.content, self.headers = body, content, {"content-type": ctype}
        def raise_for_status(self):
            pass
        def json(self):
            return self.body

    class Http:
        def get(self, url, headers=None, params=None, timeout=None):
            calls.append(url)
            if url.endswith("/recordings"):
                return Resp({"recordings": [
                    {"id": 1, "number": "+919000000002", "url": "/files/1.m4a", "type": "outgoing", "duration": 30},
                    {"id": 2, "number": "+919811111111", "url": "/files/2.m4a"},       # not an applicant
                ]})
            return Resp(content=b"m4a-bytes")

    db = TestingSessionLocal()
    out = call_recordings.fetch(db, Http())
    assert out["kept"] == 1 and out["skipped"] == 1
    assert "https://recorder.example/files/2.m4a" not in calls            # never downloaded
    assert call_recordings.fetch(db, Http())["kept"] == 0                  # already have it
    rows = call_recordings.for_phone(db, "+919000000002")
    assert len(rows) == 1 and rows[0]["direction"] == "out" and rows[0]["source"] == "pull"
    db.close()


def test_the_zip_for_sumit_has_every_recording_and_only_the_last_digits(client, recordings_dir):
    import io
    import zipfile
    _upload(client, "+919000000001", rid="a")
    _upload(client, "+919000000002", rid="b")
    r = client.get("/api/v1/call-recordings/export")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "recordings.csv" in names and len([n for n in names if n.startswith("recordings/")]) == 2
    csv = z.read("recordings.csv").decode()
    assert "9000000001" not in csv and ",0001" in csv


def test_members_may_not_listen(client, recordings_dir):
    from src.models import User
    from src.routers.auth import current_user
    app.dependency_overrides[current_user] = lambda: User(email="m@eko.co.in", role="member", status="APPROVED")
    assert client.get("/api/v1/call-recordings/export").status_code == 403
    assert client.get("/api/v1/call-recordings/summary").status_code == 403
    assert client.get("/api/v1/call-recordings/numbers.xlsx").status_code == 403


def test_the_call_recorder_excel_has_the_apps_columns_and_the_tabs_people(client):
    import io
    from openpyxl import load_workbook
    r = client.get("/api/v1/call-recordings/numbers.xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Phone", "Name", "Description", "Active")
    _, apps = _by_phone(client)
    assert {row[0] for row in rows[1:]} == {p[-10:] for p in apps}
    assert all(row[3] == "Yes" and row[2] for row in rows[1:])
    assert ws["A2"].number_format == "@"            # the number stays text, never 9.00E+09


def test_the_teams_test_phones_are_listed_and_their_recordings_kept_apart(client, recordings_dir, monkeypatch):
    import io
    import zipfile
    # A team phone, and an applicant's number listed as a test too (the applicant wins).
    monkeypatch.setenv("CALL_RECORDER_TEST_NUMBERS", "+91 98111 22233, 09000000001, 12")
    body = client.get("/api/v1/call-recorder/numbers", headers={"X-API-Key": KEY}).json()
    tests = [n for n in body["numbers"] if n["test"]]
    assert tests == [{"phone": "+919811122233", "local": "9811122233", "name": "Test number", "since": None, "test": True}]
    assert _upload(client, "9811122233", rid="t1").status_code == 201
    assert _upload(client, "+919000000001", rid="real").status_code == 201
    summary = client.get("/api/v1/call-recordings/summary").json()
    assert summary["recordings"] == 1 and summary["tests"] == 1
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/v1/call-recordings/export").content))
    assert len([n for n in z.namelist() if n.startswith("recordings/")]) == 1     # Sumit gets no tests
    # Not in the Excel copy either; and once the setting is cleared, the test phone is refused.
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(client.get("/api/v1/call-recordings/numbers.xlsx").content)).active
    assert "9811122233" not in [r[0] for r in ws.iter_rows(values_only=True)]
    monkeypatch.setenv("CALL_RECORDER_TEST_NUMBERS", "")
    assert _upload(client, "9811122233", rid="t2").status_code == 422


def test_the_teams_test_recordings_are_listed_for_checking(client, recordings_dir, monkeypatch):
    monkeypatch.setenv("CALL_RECORDER_TEST_NUMBERS", "9811122233")
    assert _upload(client, "9811122233", rid="t1").status_code == 201
    assert _upload(client, "+919000000001", rid="real").status_code == 201
    rows = client.get("/api/v1/call-recordings/tests").json()
    assert len(rows) == 1 and rows[0]["phone_ends"] == "2233" and rows[0]["phone"] is None
    audio = client.get(f"/api/v1/call-recordings/{rows[0]['recording_id']}/audio")
    assert audio.status_code == 200


def test_cannot_invest_but_yes_to_esaf_is_still_qualified_and_marked_for_esaf():
    from src.services import applications
    base = {"coverage": SERVED, "education": "12", "can_invest": False}
    no = applications.qualify(WhatsAppConversation(phone="+919000000099", bot_step=bot.NOT_INVESTING, bot_data=base))
    assert no["verdict"] == "Not qualified" and not no["esaf"]
    yes = applications.qualify(WhatsAppConversation(phone="+919000000099", bot_step=bot.AWAIT_DOCS,
                                                    bot_data={**base, "esaf": True}))
    assert yes["strongly_qualified"] and not yes["not_qualified"] and yes["esaf"]
    assert yes["verdict"] == "Strongly qualified · ESAF"
    # Below 12th is still below 12th, ESAF or not.
    low = applications.qualify(WhatsAppConversation(phone="+919000000099", bot_step=bot.AWAIT_DOCS,
                                                    bot_data={**base, "education": "other", "esaf": True}))
    assert low["verdict"] == "Not qualified" and low["not_qualified_reasons"] == ["Below 12th"]


def test_the_call_recorder_key_also_works_as_a_bearer_token_and_refusals_say_why(client, monkeypatch):
    from src.routers import call_recorder
    monkeypatch.setenv("CALL_RECORDER_API_KEY", KEY)
    seen = []
    monkeypatch.setattr(call_recorder, "_audit", lambda m, p, status, why: seen.append((status, why)))
    url = "/api/v1/call-recorder/numbers"
    assert client.get(url, headers={"Authorization": f"Bearer {KEY}"}).status_code == 200
    assert client.get(url, headers={"Authorization": f"bearer {KEY}"}).status_code == 200
    # Pasted with quotes or a trailing line break, it still works.
    assert client.get(url, headers={"X-API-Key": f'"{KEY}"'}).status_code == 200
    assert client.get(url, headers={"Authorization": f"Bearer {KEY} "}).status_code == 200
    r = client.get(url)
    assert r.status_code == 401 and "no key sent" in r.json()["detail"]
    r = client.get(url, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401 and "wrong key in Bearer" in r.json()["detail"]
    r = client.get(url, headers={"Authorization": KEY})
    assert r.status_code == 401 and "not 'Bearer <key>'" in r.json()["detail"]
    assert all(KEY not in (why or "") for _, why in seen)       # the key never reaches the audit log
    assert seen[-1] == (401, "Authorization header is not 'Bearer <key>'")


# --- The documents-submitted email to the admin and Kavya (15 Nov 2026) ------------------------

def test_the_documents_email_says_how_far_our_nearest_branch_is_and_to_pitch_esaf(client, monkeypatch):
    from src.services import documents_report, notifier
    _add_branches()
    db = TestingSessionLocal()
    c = db.get(WhatsAppConversation, "+919000000002")
    # 26.9 km from Vinchhiya: outside our 20 km SBI area, as the applicant of 15 Nov.
    c.bot_data = {"coverage": {"pincode": "360025", "place": "Sardhar, Rajkot, Gujarat", "served": False,
                               "coords": [22.14, 71.12]}, "education": "grad", "can_invest": True}
    db.commit()
    subject, body = documents_report.email(documents_report.build(db, c), "https://indev.eko.in/autogmap")
    assert "Not in our SBI area" in subject
    assert "Vinchhiya, code 60086, PIN 360055" in body and "outside our 20 km area" in body
    assert "Not qualified for our SBI branch codes: PIN 360025 (Sardhar, Rajkot, Gujarat)" in body
    assert "pitch ESAF" in body and "1 documents on the upload form" in body
    assert "#inbox/919000000002" in body
    # Its one document is a PAN: no Aadhaar yet; one from DigiLocker reads as verified.
    assert "Aadhaar       Not given yet" in body
    c.bot_data = {**c.bot_data, "digilocker": {"got": {"aadhaar": "2026-11-15"}}}
    db.commit()
    assert "Verified through DigiLocker" in documents_report.email(documents_report.build(db, c), "https://x")[1]
    sent = []
    monkeypatch.setattr(notifier, "_send", lambda to, s, b: sent.append(to) or True)
    monkeypatch.setattr(notifier, "NOTIFY_ALSO", "team.member@eko.co.in")
    assert documents_report.send("+919000000002", "https://indev.eko.in/autogmap", TestingSessionLocal)
    assert "team.member@eko.co.in" in sent[0] and "admin.test@eko.co.in" in sent[0]
    db.close()


def test_the_documents_email_hands_a_qualified_applicant_to_acquisition_and_an_esaf_one_to_the_team(client):
    from src.services import documents_report
    _add_branches()
    db = TestingSessionLocal()
    c = db.get(WhatsAppConversation, "+919000000001")
    c.bot_data = {**(c.bot_data or {}), "coverage": {**SERVED, "coords": [22.42, 71.19]}}
    db.commit()
    body = documents_report.email(documents_report.build(db, c), "https://x")[1]
    assert "Strongly qualified for SBI: Chotila (code 60104), 0 km away" in body and "Eko Acquisition" in body
    c.bot_data = {**c.bot_data, "can_invest": False, "esaf": True}
    db.commit()
    subject, body = documents_report.email(documents_report.build(db, c), "https://x")
    assert "ESAF" in subject and "₹2,100 registration" in body and "Aceware" in body
    db.close()


def test_a_recorded_call_where_they_chose_esaf_moves_them(client, recordings_dir):
    """18 Nov 2026: Kavya Ma'am's call, written out on our server, changes the disposition."""
    from src.models.inbox import CallRecording, WhatsAppConversation
    from src.services import call_recordings, onboarding_bot
    rid = _upload(client, "09000000001").json()["recording_id"]
    db = TestingSessionLocal()
    rec = db.get(CallRecording, rid)
    said = {"text": "Namaste, main Kavya bol rahi hoon. SBI ke liye 3 lakh lagta hai. "
                    "Itna nahi ho payega. Mujhe ESAF karna hai."}
    assert call_recordings.read_call(db, rec, transcribe_fn=lambda path, fallback_language=None: said) == "int_esaf"
    conv = db.get(WhatsAppConversation, rec.phone)
    assert conv.disposition == "int_esaf" and conv.disposition_by == "call_recording" and onboarding_bot.is_esaf(conv)
    assert "ESAF" in rec.outcome_note and rec.transcript.startswith("Namaste")
    db.close()


def test_each_lead_is_marked_for_sbi_or_esaf_and_has_a_brief(client):
    """19 Nov 2026: For SBI / Interested in ESAF on every lead, an ESAF count, and the Summary page."""
    data = client.get("/api/v1/applications").json()
    by = {a["phone"]: a for a in data["items"]}
    assert all(a["programme"] in ("sbi", "esaf") for a in by.values())
    assert data["stats"]["esaf"] == sum(a["programme"] == "esaf" for a in by.values())
    phone = next(iter(by))
    b = client.get(f"/api/v1/applications/{phone.lstrip('+')}/brief").json()
    assert b["phone"] == phone and [s["title"] for s in b["script"]][0] == "Shuruaat"
    labels = [f["label"] for f in b["facts"]]
    assert "PIN code" in labels and "Padhai" in labels and "Programme" in labels
    text = " ".join(line for s in b["script"] for line in s["lines"]).lower()
    assert "zero investment" not in text.replace("\"zero investment\"", "") and "commission ka" not in text
    assert client.get("/api/v1/applications/919999999999/brief").status_code == 404


def test_sbi_area_is_20_km_from_one_of_our_sbi_branches(client):
    """19 Nov 2026: SBI takes people within 20 km of our branches' PINs, not near any place we scraped."""
    from src.models import Location
    from src.models.sbi_branch import SbiBranch
    db = TestingSessionLocal()
    # A branch about 30 km from Chotila (363520): outside the 20 km.
    db.add(SbiBranch(branch_code="60077", branch_name="Jasdan", pincode="360050", module="Rajkot"))
    db.add(Location(location_id="loc-jasdan", pincode="360050", latitude=22.04, longitude=71.20,
                    radius_km=10, anchor_name="Jasdan", source_dataset="test"))
    db.commit()
    stats, apps = _by_phone(client)
    strong = apps["+919000000001"]
    assert strong["pin_qualified"] is False and "Not qualified for SBI branch code" in strong["not_qualified_reasons"]
    assert strong["nearest_sbi"]["branch_code"] == "60077" and strong["nearest_sbi"]["distance_km"] > 20
    # The branch moved within 20 km: qualified again.
    db.query(Location).filter_by(location_id="loc-jasdan").update({"latitude": 22.40, "longitude": 71.25})
    db.commit()
    stats, apps = _by_phone(client)
    assert apps["+919000000001"]["pin_qualified"] is True and apps["+919000000001"]["verdict"] == "Strongly qualified"
    b = client.get("/api/v1/applications/919000000001/brief").json()
    branch = next(f["value"] for f in b["facts"] if f["label"] == "Nearest SBI branch")
    assert "60077" in branch and "AO Rajkot" in branch and "km" in branch
    db.close()


def test_only_the_owner_may_hear_or_list_recordings(client, recordings_dir):
    """19 Nov 2026: a manager (Kavya Ma'am) sees no recordings; the recorder app's Excel stays hers."""
    from src.models import User
    from src.routers.auth import current_user
    _upload(client, "09000000001")
    app.dependency_overrides[current_user] = lambda: User(email="team.member@eko.co.in", role="manager", status="APPROVED")
    assert client.get("/api/v1/call-recordings/summary").status_code == 403
    assert client.get("/api/v1/call-recordings/export").status_code == 403
    assert client.get("/api/v1/inbox/conversations/919000000001/recordings").json() == []
    assert client.get("/api/v1/call-recordings/numbers.xlsx").status_code == 200


# --- A comment suggests a disposition; a person applies it (3 Dec 2026) -----------------------------

def test_the_team_s_words_and_the_lead_s_words_point_to_a_disposition():
    from src.services.comment_dispositions import suggest
    assert suggest("Call kiya, phone nahi uthaya")["key"] == "rnr_not_picked"
    assert suggest("switch off tha dono baar")["key"] == "unr_switched_off"
    assert suggest("Docs kal bhejega bola")["key"] == "int_docs_pending"
    assert suggest("bola paise nahi hai abhi")["key"] == "hold_financial"
    assert suggest("Busy tha, bola shaam 5 baje call karo")["key"] == "busy_at_time"
    assert suggest("Good guy, has a shop near the bus stand") is None
    # Not the one it already has.
    assert suggest("phone nahi uthaya", current="rnr_not_picked") is None


def test_a_comment_sets_the_disposition_its_words_point_to(client):
    r = client.post("/api/v1/applications/919000000002/comments", json={"body": "Called twice, switched off"})
    s = r.json()["applied"]
    assert s["key"] == "unr_switched_off" and s["label"] == "Switched off"
    _, apps = _by_phone(client)
    app = apps["+919000000002"]
    assert app["disposition"] == "unr_switched_off" and app["comments"][-1]["suggestion"] is None
    # A note that points to nothing leaves the disposition as it is.
    r = client.post("/api/v1/applications/919000000002/comments", json={"body": "Good guy, shop near the bus stand"})
    assert r.json()["applied"] is None
    _, apps = _by_phone(client)
    assert apps["+919000000002"]["disposition"] == "unr_switched_off"


# --- Notes, better (12 Dec 2026): latest event wins, times, Undo, corrections, approved phrases, chips ---

def _admin():
    from src.models import User
    from src.routers.auth import current_user
    app.dependency_overrides[current_user] = lambda: User(email="mansi@eko.co.in", full_name="Mansi",
                                                          role="admin", status="APPROVED")


def _comment(client, body, phone="919000000002"):
    return client.post(f"/api/v1/applications/{phone}/comments", json={"body": body}).json()


def test_the_last_thing_a_note_says_decides_and_the_rest_is_offered(client):
    r = _comment(client, "RNR tha, phir baat hui, docs kal bhejega")
    assert r["applied"]["key"] == "int_docs_pending"
    assert [a["key"] for a in r["applied"]["also"]] == ["rnr_not_picked"]
    assert r["can_undo"]


def test_a_time_in_a_note_is_when_the_call_back_falls(client):
    from src.models.inbox import FollowUp
    r = _comment(client, "Busy tha, kal 11 baje call karna")
    assert r["applied"]["key"] == "busy_at_time"
    db = TestingSessionLocal()
    due = db.query(FollowUp).filter(FollowUp.phone == "+919000000002", FollowUp.purpose == "callback_due").one()
    from src.services import inbox
    assert (inbox.aware(due.due_at) - datetime.fromisoformat(r["applied"]["at"])).total_seconds() == 0
    db.close()


def test_undo_puts_back_what_the_lead_had_and_its_follow_ups(client):
    from src.models.inbox import FollowUp
    first = _comment(client, "Call kiya, phone nahi uthaya")
    assert first["applied"]["key"] == "rnr_not_picked"
    db = TestingSessionLocal()
    rnr_pending = {f.followup_id for f in db.query(FollowUp).filter(
        FollowUp.phone == "+919000000002", FollowUp.disposition == "rnr_not_picked",
        FollowUp.status.in_(("scheduled", "waiting")))}
    db.close()
    wrong = _comment(client, "Phone switch off tha")
    assert wrong["applied"]["key"] == "unr_switched_off"

    r = client.post(f"/api/v1/applications/comments/{wrong['comment_id']}/undo")
    assert r.status_code == 200 and r.json()["key"] == "rnr_not_picked"
    db = TestingSessionLocal()
    rows = db.query(FollowUp).filter(FollowUp.phone == "+919000000002").all()
    assert not [f for f in rows if f.disposition == "unr_switched_off" and f.status in ("scheduled", "waiting")]
    assert rnr_pending <= {f.followup_id for f in rows if f.status in ("scheduled", "waiting")}
    db.close()
    _, apps = _by_phone(client)
    comments = apps["+919000000002"]["comments"]
    assert comments[-1]["undone"] and not comments[-1]["can_undo"]
    assert comments[-2]["can_undo"]          # the first note's disposition is the lead's again
    # Twice is refused.
    assert client.post(f"/api/v1/applications/comments/{wrong['comment_id']}/undo").status_code == 409


def test_undo_is_refused_once_the_disposition_changed_again(client):
    wrong = _comment(client, "Phone switch off tha")
    _comment(client, "Baat hui, SBI interested")
    assert client.post(f"/api/v1/applications/comments/{wrong['comment_id']}/undo").status_code == 409


def test_a_change_by_hand_soon_after_is_a_correction_the_rules_learn_from(client):
    wrong = _comment(client, "Dukaan band thi, kal aana")
    assert wrong["applied"] is None or wrong["applied"]["key"] != "busy_later"
    note = _comment(client, "Phone switch off tha, shayad network")
    assert note["applied"]["key"]
    client.post("/api/v1/applications/919000000002/comments/apply",
                json={"comment_id": note["comment_id"], "disposition": "unr_no_coverage"})
    rules = client.get("/api/v1/applications/note-rules").json()
    c = next(x for x in rules["corrections"] if x["comment_id"] == note["comment_id"])
    assert c["corrected_to"] == "unr_no_coverage" and c["read_as_key"] == note["applied"]["key"]


def test_notes_no_rule_reads_are_listed_and_the_admin_teaches_a_phrase(client):
    unread = _comment(client, "Bhai sahab abhi shaadi mein hain")
    assert unread["applied"] is None
    rules = client.get("/api/v1/applications/note-rules").json()
    assert any(u["comment_id"] == unread["comment_id"] for u in rules["unread"])
    # Only the admin approves phrases.
    assert client.post("/api/v1/applications/note-rules",
                       json={"phrase": "shaadi mein", "disposition": "busy_later"}).status_code == 403
    _admin()
    r = client.post("/api/v1/applications/note-rules", json={"phrase": "Shaadi mein", "disposition": "busy_later"})
    assert r.status_code == 200
    assert {"phrase": "shaadi mein", "key": "busy_later"}.items() <= r.json()["learned"][0].items()
    again = _comment(client, "Abhi bhi shaadi mein hain")
    assert again["applied"]["key"] == "busy_later"
    r = client.post("/api/v1/applications/note-rules/forget", json={"phrase": "shaadi mein"})
    assert r.json()["learned"] == []


def test_every_quick_note_reads_as_its_own_disposition():
    from src.services import comment_dispositions as cd
    for chip in cd.CHIPS:
        found = cd.suggest(chip["text"])
        assert found and found["key"] == chip["key"], chip


def test_who_to_call_first_puts_the_ones_closest_to_applying_on_top():
    from datetime import timedelta
    from src.services import call_plan
    now = datetime.now(timezone.utc)
    asked = {"why": ["Unhone isi time call back karne ko kaha tha (Callback requested)."]}
    hot = call_plan.score(asked, "Strongly qualified", 2, "docs_ready", now - timedelta(days=1), now)
    cold = call_plan.score({"why": []}, None, 0, "interested", now - timedelta(days=20), now)
    assert hot["chance"] == "high" and cold["chance"] == "low"
    assert "Unhone khud yeh time diya tha" in hot["reasons"] and "2 documents bhej chuke hain" in hot["reasons"]


def test_the_call_list_comes_back_ranked(client, monkeypatch):
    from src.services import call_plan
    now = datetime.now(timezone.utc)
    plans = [{"phone": p, "name": p, "call_at": now.isoformat(), "overdue": True, "disposition": "-",
              "goal": "g", "language": "Hindi", "why": []} for p in ("+919000000006", "+919000000002")]
    monkeypatch.setattr(call_plan, "due", lambda db, now=None: plans)
    out = client.get("/api/v1/applications/call-today").json()
    # +919000000002 has sent a document: it comes first.
    assert [c["phone"] for c in out["calls"]] == ["+919000000002", "+919000000006"]
    assert out["calls"][0]["reasons"]
