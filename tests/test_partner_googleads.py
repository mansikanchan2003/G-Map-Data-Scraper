"""
Pranjal's Google Ads dashboard (30 Dec 2026): DISHA's Inbox through its own key, replies only while
the 24-hour window is open (through the Inbox's own send, signed "Pranjal (API)"), and the Kiosk
website's Google Ads applications in the Applications tab's own format, with comments.
"""
import uuid
from datetime import timedelta

import pytest

from src.models.application import ApplicationComment, KioskLeadComment
from src.models.audit import AuditEntry
from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.services import audit, document_store, inbox, kiosk_form_api, partner_keys
from tests.test_applications import TestingSessionLocal, client  # noqa: F401  (the fixture)
from tests.test_kiosk_form_leads import LEADS, form  # noqa: F401  (the fixture)

KEY = "g" * 40
ESAF_KEY = "e" * 40
ACQ_KEY = "a" * 40
FORM_ONLY = "9833333333"  # only on the form, from a Google Ads click

GOOGLE_LEADS = [
    {"id": 21, "mobile": FORM_ONLY, "first_name": "Gita", "stage": "Qualifying", "partner_bank": "sbi",
     "utm_source": "GoogleAds", "utm_medium": "cpc", "utm_campaign": "kiosk-search", "fbclid": "",
     "aadhaar_number": "1234 5678 9012", "created_at": "2026-12-20T09:00:00Z", "changed_at": "2026-12-21T09:00:00Z",
     "documents": [{"key": "pan", "filename": "pan.jpg", "mime_type": "image/jpeg", "size": 5}],
     "notes": [{"author": "form admin", "note": "Called once", "created_at": "2026-12-21T10:00:00Z"}],
     "activity": [{"event": "started", "created_at": "2026-12-20T09:00:00Z"}]},
    # The same person as DISHA's +919000000001, who also came through a Google Ads click.
    {"id": 22, "mobile": "9000000001", "first_name": "Strong", "stage": "Submitted", "partner_bank": "sbi",
     "utm_source": "google_ads", "fbclid": "", "created_at": "2026-12-19T09:00:00Z",
     "changed_at": "2026-12-19T09:00:00Z", "documents": [], "notes": [], "activity": []},
]


class StubMeta:
    sent = []
    ok = True

    def send_text_message(self, to, body):
        StubMeta.sent.append((to, body))
        if StubMeta.ok:
            return True, f"wamid.{uuid.uuid4().hex}", "200", None, None
        return False, None, "400", "Meta API rejection: test", "131047"


@pytest.fixture
def keys(monkeypatch, form):
    monkeypatch.setenv("PARTNER_GOOGLEADS_API_KEY", KEY)
    monkeypatch.setenv("PARTNER_ESAF_API_KEY", ESAF_KEY)
    monkeypatch.setenv("PARTNER_ACQUISITION_API_KEY", ACQ_KEY)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://disha.example.in")
    monkeypatch.setattr(audit, "session_factory", TestingSessionLocal)
    monkeypatch.setattr(inbox, "MetaWhatsAppService", StubMeta)
    StubMeta.sent, StubMeta.ok = [], True
    partner_keys.reset_limits()
    LEADS.extend(GOOGLE_LEADS)
    kiosk_form_api.reset_cache()
    kiosk_form_api.leads()  # held, so the Inbox's source labels read it
    yield
    del LEADS[-len(GOOGLE_LEADS):]
    kiosk_form_api.reset_cache()
    partner_keys.reset_limits()


def _get(client, path, key=KEY, **params):
    return client.get(path, headers={"Authorization": f"Bearer {key}"}, params=params)


def _post(client, path, json, key=KEY, **headers):
    return client.post(path, json=json, headers={"Authorization": f"Bearer {key}", **headers})


def _audit_rows(path_part):
    db = TestingSessionLocal()
    try:
        return [(r.actor, r.method, r.status, r.detail) for r in db.query(AuditEntry).order_by(AuditEntry.id)
                if path_part in (r.path or "")]
    finally:
        db.close()


def _open_window(phone, hours_ago=1):
    db = TestingSessionLocal()
    c = db.get(WhatsAppConversation, phone)
    c.last_inbound_at = inbox.now() - timedelta(hours=hours_ago)
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=phone, direction="IN", kind="text",
                           body="Is this franchise still open?", created_at=c.last_inbound_at))
    db.commit()
    db.close()


INBOX = "/api/partner/v1/inbox/conversations"
APPS = "/api/partner/v1/googleads/applications"


# ---- keys ---------------------------------------------------------------------------------------

def test_without_a_key_every_route_is_closed(client, monkeypatch):
    monkeypatch.delenv("PARTNER_GOOGLEADS_API_KEY", raising=False)
    monkeypatch.setattr(audit, "session_factory", TestingSessionLocal)
    partner_keys.reset_limits()
    assert client.get(INBOX).status_code == 404
    assert _get(client, APPS, "anything").status_code == 404
    assert _post(client, f"{INBOX}/919000000001/reply", {"message": "hi"}, "anything").status_code == 404
    assert _post(client, f"{APPS}/21/comments", {"body": "hi"}, "anything").status_code == 404
    assert ("partner:googleads", "GET", 404, {"refused": "no key set on the server"}) in _audit_rows(INBOX)


def test_a_wrong_or_missing_key_is_refused_and_logged(client, keys):
    assert client.get(INBOX).status_code == 401
    assert _get(client, APPS, "x" * 40).status_code == 401
    assert ("partner:googleads", "GET", 401, {"refused": "missing or wrong key"}) in _audit_rows(APPS)


def test_other_partners_keys_do_not_open_these_routes_and_this_key_does_not_open_theirs(client, keys):
    for other in (ESAF_KEY, ACQ_KEY):
        assert _get(client, INBOX, other).status_code == 401
        assert _get(client, APPS, other).status_code == 401
    assert _get(client, "/api/partner/v1/leads", KEY).status_code == 401
    assert _get(client, "/api/partner/v1/esaf-leads", KEY).status_code == 401


def test_calls_over_the_rate_limit_get_429(client, keys, monkeypatch):
    from src.routers import partner_leads as router
    monkeypatch.setattr(router, "READS_PER_MINUTE", 2)
    assert _get(client, APPS).status_code == 200
    assert _get(client, APPS).status_code == 200
    r = _get(client, APPS)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


# ---- the Inbox ----------------------------------------------------------------------------------

def test_the_inbox_lists_every_chat_with_its_source_and_window(client, keys):
    _open_window("+919000000001")
    out = _get(client, INBOX).json()
    phones = [c["phone"] for c in out["data"]]
    assert out["count"] == len(phones) == 9  # the whole Inbox, another team's chat too
    line = next(c for c in out["data"] if c["phone"] == "+919000000001")
    assert line["source"]["label"] == "Google Ads"
    assert line["window_open"] is True and line["window_closes_at"]
    assert line["last_message"] == "Is this franchise still open?" and line["unread"] == 1
    assert {"bot_paused", "handled_by", "needs_attention", "disposition"} <= set(line)
    assert ("partner:googleads", "GET", 200) == _audit_rows(INBOX)[-1][:3]


def test_the_inbox_filters_by_source_and_open_window_and_pages(client, keys):
    _open_window("+919000000001")
    google = _get(client, INBOX, source="GoogleAds").json()
    assert [c["phone"] for c in google["data"]] == ["+919000000001"]
    assert _get(client, INBOX, source="google_ads").json()["count"] == 1
    assert _get(client, INBOX, source="Facebook").json()["count"] == 0
    open_ = _get(client, INBOX, window_open="true").json()
    assert [c["phone"] for c in open_["data"]] == ["+919000000001"]
    assert _get(client, INBOX, window_open="false").json()["count"] == 8
    page = _get(client, INBOX, per_page=4, page=3).json()
    assert page["count"] == 9 and len(page["data"]) == 1


def _photo(tmp_path, message_id="m-photo", payload=None):
    f = tmp_path / f"{message_id}.jpg"
    f.write_bytes(b"\xff\xd8\xff photo bytes")
    db = TestingSessionLocal()
    db.add(WhatsAppMessage(message_id=message_id, phone="+919000000001", direction="IN", kind="image",
                           body="[Photo] my shop", created_at=inbox.now(),
                           payload=payload or {"media_id": "x", "mime_type": "image/jpeg", "filename": "shop.jpg",
                                               "stored": str(f)}))
    db.commit()
    db.close()
    return str(f)


def test_one_chat_s_messages_come_newest_first_every_kind_with_files_linked(client, keys, tmp_path):
    _open_window("+919000000001", hours_ago=2)
    stored = _photo(tmp_path)
    db = TestingSessionLocal()
    for i, (kind, sent_by) in enumerate([("text", "bot"), ("text", "reviewer@eko.co.in"), ("reaction", None),
                                         ("system", None)]):
        db.add(WhatsAppMessage(message_id=f"m-{i}", phone="+919000000001", direction="OUT" if sent_by else "IN",
                               kind=kind, body=f"message {i}", sent_by=sent_by,
                               created_at=inbox.now() - timedelta(minutes=30 - i)))
    db.commit()
    db.close()
    out = _get(client, f"{INBOX}/919000000001/messages").json()
    assert out["window_open"] is True
    owner = client.get("/api/v1/inbox/conversations/919000000001").json()["messages"]
    # Every message the owner's thread shows, of every kind, campaign ones too.
    assert sorted(m["id"] for m in out["data"]) == sorted(m["id"] for m in owner)
    assert {"campaign", "reaction", "system", "text", "image"} <= {m["kind"] for m in out["data"]}
    newest = out["data"][0]
    assert newest["id"] == "m-photo" and newest["media"]["view_url"].startswith(
        "https://disha.example.in/api/partner/v1/inbox/media/m-photo?caller=googleads&")
    assert stored not in str(out)  # where it is kept is never said
    assert _get(client, f"{INBOX}/919999999999/messages").status_code == 404


def test_a_chat_file_opens_view_only_through_its_signed_link(client, keys, tmp_path):
    _photo(tmp_path)
    m = _get(client, f"{INBOX}/919000000001/messages").json()["data"][0]
    r = client.get(m["media"]["view_url"].replace("https://disha.example.in", ""))
    assert r.status_code == 200 and r.content == b"\xff\xd8\xff photo bytes"
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["content-disposition"].startswith("inline")
    assert "no-store" in r.headers["cache-control"]
    assert ("partner:googleads", "GET", 200, {"kind": "image"}) in _audit_rows("/inbox/media/m-photo")


def test_a_chat_file_link_expired_changed_or_for_another_caller_is_refused(client, keys, tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from src.routers import partner_inbox
    _photo(tmp_path)
    _photo(tmp_path, "m-other")
    url = urlparse(next(m for m in _get(client, f"{INBOX}/919000000001/messages").json()["data"]
                        if m["id"] == "m-photo")["media"]["view_url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    base = "/api/partner/v1/inbox/media"
    assert client.get(f"{base}/m-other?caller=googleads&expires={q['expires']}&sig={q['sig']}").status_code == 403
    assert client.get(f"{base}/m-photo?caller=googleads&expires={int(q['expires']) + 1}&sig={q['sig']}").status_code == 403
    # Another partner, even with a signature made with its own key, gets no chat files.
    exp = int(q["expires"])
    for other in ("acquisition", "esaf"):
        sig = partner_keys.sign(other, partner_inbox._media_id("m-photo"), exp)
        assert client.get(f"{base}/m-photo?caller={other}&expires={exp}&sig={sig}").status_code == 403
    # A document link's signature does not open a chat file with the same id.
    doc_sig = partner_keys.sign("googleads", "m-photo", exp)
    assert client.get(f"{base}/m-photo?caller=googleads&expires={exp}&sig={doc_sig}").status_code == 403
    past = int(inbox.now().timestamp()) - 1
    sig = partner_keys.sign("googleads", partner_inbox._media_id("m-photo"), past)
    assert client.get(f"{base}/m-photo?caller=googleads&expires={past}&sig={sig}").status_code == 403
    assert ("partner:acquisition", "GET", 403) in [r[:3] for r in _audit_rows("/inbox/media/m-photo")]
    # A new key ends every link given with the old one.
    monkeypatch.setenv("PARTNER_GOOGLEADS_API_KEY", "h" * 40)
    assert client.get(url.path + "?" + url.query).status_code == 403


def test_a_file_blocked_as_unsafe_gets_no_link_and_is_never_served(client, keys, tmp_path):
    _photo(tmp_path, "m-zip", {"media_id": "z", "mime_type": "application/zip", "filename": "SOA.zip"})
    db = TestingSessionLocal()
    db.get(WhatsAppMessage, "m-zip").kind = "document"
    db.commit()
    db.close()
    m = next(x for x in _get(client, f"{INBOX}/919000000001/messages").json()["data"] if x["id"] == "m-zip")
    assert m["media"]["blocked"] and m["media"]["view_url"] is None
    from src.routers import partner_inbox
    exp = int(inbox.now().timestamp()) + 60
    sig = partner_keys.sign("googleads", partner_inbox._media_id("m-zip"), exp)
    assert client.get(f"/api/partner/v1/inbox/media/m-zip?caller=googleads&expires={exp}&sig={sig}").status_code == 403


# ---- replies ------------------------------------------------------------------------------------

def test_a_reply_in_the_window_goes_through_the_inbox_s_own_send_signed_by_the_caller(client, keys):
    _open_window("+919000000001")
    r = _post(client, f"{INBOX}/919000000001/reply", {"message": "  Yes, it is open. When can we call?  "})
    assert r.status_code == 201, r.text
    assert r.json()["sent_by"] == "Pranjal (API)" and r.json()["status"] == "SENT"
    assert StubMeta.sent == [("+919000000001", "Yes, it is open. When can we call?")]
    db = TestingSessionLocal()
    msg = db.get(WhatsAppMessage, r.json()["id"])
    conv = db.get(WhatsAppConversation, "+919000000001")
    assert msg.direction == "OUT" and msg.sent_by == "Pranjal (API)"
    # Taken over from the bot, as a team member's reply takes it over.
    assert conv.bot_paused and conv.handled_by == "Pranjal (API)"
    db.close()
    # The owner's Inbox shows it, with who wrote it.
    thread = client.get("/api/v1/inbox/conversations/919000000001").json()["messages"]
    assert any(m["sent_by"] == "Pranjal (API)" and m["body"].startswith("Yes, it is open") for m in thread)
    assert ("partner:googleads", "POST", 201) == _audit_rows("/reply")[-1][:3]


def test_a_reply_after_the_window_is_refused_with_when_it_closed(client, keys):
    _open_window("+919000000001", hours_ago=25)
    r = _post(client, f"{INBOX}/919000000001/reply", {"message": "Hello?"})
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["window_open"] is False and d["template_needed"] is True and d["window_closed_at"]
    assert "template" in d["message"]
    assert StubMeta.sent == []
    assert _audit_rows("/reply")[-1][2:] == (409, {"refused": "window closed"})


def test_the_window_is_checked_again_at_sending(client, keys, monkeypatch):
    _open_window("+919000000001", hours_ago=23)
    assert _get(client, INBOX, window_open="true").json()["count"] == 1
    later = inbox.now() + timedelta(hours=2)
    monkeypatch.setattr(inbox, "now", lambda: later)
    assert _post(client, f"{INBOX}/919000000001/reply", {"message": "Hi"}).status_code == 409
    assert StubMeta.sent == []


def test_the_same_idempotency_key_sends_once(client, keys):
    _open_window("+919000000001")
    first = _post(client, f"{INBOX}/919000000001/reply", {"message": "Hi"}, **{"Idempotency-Key": "abc-1"})
    again = _post(client, f"{INBOX}/919000000001/reply", {"message": "Hi"}, **{"Idempotency-Key": "abc-1"})
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"] and again.json()["replayed"] is True
    assert len(StubMeta.sent) == 1
    other = _post(client, f"{INBOX}/919000000002/reply", {"message": "Hi"}, **{"Idempotency-Key": "abc-1"})
    assert other.status_code in (404, 409)


def test_a_reply_too_long_or_empty_is_refused(client, keys):
    _open_window("+919000000001")
    assert _post(client, f"{INBOX}/919000000001/reply", {"message": "x" * 4097}).status_code == 422
    assert _post(client, f"{INBOX}/919000000001/reply", {"message": "   "}).status_code == 400
    assert StubMeta.sent == []


# ---- Google Ads applications --------------------------------------------------------------------

def test_only_google_ads_applications_are_listed_in_the_applications_tab_s_format(client, keys):
    db = TestingSessionLocal()
    for key in ("pan", "aadhaar"):
        db.add(document_store._row(f"d-{key}", b"%PDF-1.4 " + key.encode()))
    db.commit()
    db.close()
    out = _get(client, APPS).json()
    ids = sorted(a["lead_id"] for a in out["data"])
    assert ids == ["21", "22"] and out["count"] == 2  # not Asha (DISHA's link) nor Ravi (Facebook)
    tab = {a["phone"]: a for a in client.get("/api/v1/applications").json()["items"]}
    for a in out["data"]:
        mine = tab[a["phone"]]
        # Every field the owner's tab has, with the same values, but the document links.
        assert set(mine) <= set(a)
        for k in mine:
            if k not in ("documents", "drive_folder_url"):
                assert a[k] == mine[k], k
    joined = next(a for a in out["data"] if a["lead_id"] == "22")
    assert joined["origin"] == "disha" and joined["kiosk"]["source"] == "google_ads"
    docs = {d["type"]: d for d in joined["documents"]}
    assert docs["pan"]["status"] == "viewable" and docs["pan"]["view_url"].startswith(
        "https://disha.example.in/api/partner/v1/documents/d-pan?caller=googleads&")
    assert docs["aadhaar"]["status"] == "waiting_for_masking" and docs["aadhaar"]["view_url"] is None
    assert all(d["drive_url"] is None for d in joined["documents"])
    r = client.get(docs["pan"]["view_url"].replace("https://disha.example.in", ""))
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")


def test_one_application_opens_in_full_with_the_aadhaar_masked(client, keys):
    out = _get(client, f"{APPS}/21").json()
    assert out["origin"] == "kiosk" and out["kiosk"]["activity"]
    shown = {f["key"]: f["value"] for f in out["kiosk"]["fields"]}
    assert shown["aadhaar_number"] == "XXXX XXXX 9012"
    assert "5678" not in str(out)
    assert _get(client, f"{APPS}/7").status_code == 404  # Asha: not a Google Ads lead
    assert _get(client, f"{APPS}/8").status_code == 404  # Ravi: Facebook


def test_comments_on_a_form_only_lead_are_kept_and_shown_on_the_owner_s_tab(client, keys):
    r = _post(client, f"{APPS}/21/comments", {"body": "Called, interested, call back tomorrow"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["author"] == "Pranjal (API)" and c["kept_with"] == "kiosk_lead" and c["applied"] is None
    listed = _get(client, f"{APPS}/21/comments").json()
    assert [x["body"] for x in listed["comments"]] == ["Called, interested, call back tomorrow"]
    assert listed["form_notes"][0]["note"] == "Called once"
    row = next(a for a in client.get("/api/v1/applications").json()["items"] if a["phone"] == "+91" + FORM_ONLY)
    assert row["comments"][0]["author"] == "Pranjal (API)"
    db = TestingSessionLocal()
    assert db.query(KioskLeadComment).filter_by(lead_id="21").count() == 1
    db.close()
    assert ("partner:googleads", "POST", 201) in [r[:3] for r in _audit_rows("/21/comments")]


def test_comments_on_a_disha_application_follow_the_tab_s_rules(client, keys):
    r = _post(client, f"{APPS}/22/comments", {"body": "Not interested anymore"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["kept_with"] == "disha_application" and c["author"] == "Pranjal (API)"
    db = TestingSessionLocal()
    stored = db.query(ApplicationComment).filter_by(phone="+919000000001").all()
    assert [s.body for s in stored] == ["Not interested anymore"]
    # The disposition the words point to is set, as the tab sets it.
    conv = db.get(WhatsAppConversation, "+919000000001")
    assert c["applied"] and conv.disposition == c["applied"]["key"]
    db.close()
    tab = next(a for a in client.get("/api/v1/applications").json()["items"] if a["phone"] == "+919000000001")
    assert tab["comments"][-1]["body"] == "Not interested anymore"


def test_comments_are_refused_on_applications_that_are_not_google_ads(client, keys):
    assert _post(client, f"{APPS}/7/comments", {"body": "hi"}).status_code == 404
    assert _get(client, f"{APPS}/8/comments").status_code == 404
    assert _post(client, f"{APPS}/21/comments", {"body": ""}).status_code == 422
    db = TestingSessionLocal()
    assert db.query(KioskLeadComment).count() == 0
    assert db.query(ApplicationComment).filter_by(phone="+919000000002").count() == 0
    db.close()
    assert _audit_rows("/7/comments")[-1][2:] == (404, {"refused": "not a Google Ads application"})


def test_the_google_ads_spellings_match_the_inbox_s_source_label():
    from src.services import lead_source, partner_leads
    for raw in ("GoogleAds", "google_ads", "google-ads", "gads", "adwords", "Google Ads", "googleadwords"):
        assert lead_source.canonical(raw)["key"] == "google_ads"
        assert partner_leads.is_google_ads({"kiosk": {"id": 1, "source": raw}}), raw
    for raw in ("Facebook", "google", "DISHA", "Direct"):
        assert not partner_leads.is_google_ads({"kiosk": {"id": 1, "source": raw}}), raw
