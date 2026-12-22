"""
Leads for outside systems (22 Dec 2026): Shiwangi's Onboarding Agent reads the ESAF leads,
the Acquisition page every lead, each with its own key; DISHA's documents open view-only
through signed links, an Aadhaar only once masked; a Kiosk form lead's documents are listed only.
"""
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from src.models.inbox import OnboardingDocument, WhatsAppConversation
from src.services import document_store, partner_leads
from tests.test_applications import TestingSessionLocal, client  # noqa: F401  (the fixture)
from tests.test_kiosk_form_leads import LEADS, form  # noqa: F401  (the fixture)

ESAF_KEY = "e" * 40
ACQ_KEY = "a" * 40


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("PARTNER_ESAF_API_KEY", ESAF_KEY)
    monkeypatch.setenv("PARTNER_ACQUISITION_API_KEY", ACQ_KEY)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://disha.example.in")


@pytest.fixture
def files():
    """Stored files for +919000000001's PAN and Aadhaar; the Aadhaar not masked yet. +919000000002 chose ESAF."""
    db = TestingSessionLocal()
    for key in ("pan", "aadhaar"):
        db.add(document_store._row(f"d-{key}", b"%PDF-1.4 " + key.encode()))
    db.get(WhatsAppConversation, "+919000000002").disposition = "int_esaf"
    db.commit()
    db.close()


def _get(client, path, key):
    return client.get(path, headers={"Authorization": f"Bearer {key}"})


def _doc(lead, doc_type):
    return next(d for d in lead["documents"] if d["type"] == doc_type)


def test_without_keys_both_lists_are_closed(client, monkeypatch):
    monkeypatch.delenv("PARTNER_ESAF_API_KEY", raising=False)
    monkeypatch.delenv("PARTNER_ACQUISITION_API_KEY", raising=False)
    assert client.get("/api/partner/v1/esaf-leads").status_code == 404
    assert _get(client, "/api/partner/v1/leads", "anything").status_code == 404


def test_a_short_key_on_the_server_keeps_the_list_closed(client, monkeypatch):
    monkeypatch.setenv("PARTNER_ACQUISITION_API_KEY", "short")
    assert _get(client, "/api/partner/v1/leads", "short").status_code == 404


def test_each_list_takes_only_its_own_key(client, keys):
    assert client.get("/api/partner/v1/leads").status_code == 401
    assert _get(client, "/api/partner/v1/leads", ESAF_KEY).status_code == 401
    assert _get(client, "/api/partner/v1/esaf-leads", ACQ_KEY).status_code == 401
    assert _get(client, "/api/partner/v1/leads", ACQ_KEY).status_code == 200
    assert _get(client, "/api/partner/v1/esaf-leads", ESAF_KEY).status_code == 200


def test_the_acquisition_page_gets_every_lead_from_disha_and_the_kiosk_form(client, keys, form, files):
    out = _get(client, "/api/partner/v1/leads", ACQ_KEY).json()
    by_id = {a["lead_id"]: a for a in out["data"]}
    assert by_id["919000000001"]["source"] == "DISHA"
    assert by_id["919811111111"]["source"] == "Kiosk Application Form"
    # Asha is on both: one lead, with the form's side beside DISHA's.
    asha = by_id["919000000002"]
    assert asha["on_kiosk_form"] and asha["kiosk_form"]["id"] == 7
    assert out["count"] == len(out["data"]) and out["kiosk_form"]["read"] is True
    # Another team's contact is not an application, so not a lead.
    assert "919000000009" not in by_id
    # The team's comments are not sent.
    assert all("comments" not in a for a in out["data"])


def test_the_onboarding_agent_gets_only_esaf_leads_from_both(client, keys, form, files):
    LEADS.append({"id": 9, "mobile": "9822222222", "first_name": "Esaf", "stage": "Submitted", "partner_bank": "esaf",
                  "created_at": "2026-12-09T09:00:00Z", "changed_at": "2026-12-09T09:00:00Z", "documents": [
                      {"key": "pan", "filename": "pan.jpg", "mime_type": "image/jpeg", "size": 5}]})
    try:
        from src.services import kiosk_form_api
        kiosk_form_api.reset_cache()
        out = _get(client, "/api/partner/v1/esaf-leads", ESAF_KEY).json()
    finally:
        LEADS.pop()
    ids = {a["lead_id"] for a in out["data"]}
    assert "919000000002" in ids  # DISHA's, chose ESAF
    assert "919000000001" not in ids  # DISHA's, for SBI
    assert all(a["programme"] == "esaf" for a in out["data"])
    # The form's own ESAF lead: its documents listed, without a link.
    form_lead = next(a for a in out["data"] if a["lead_id"] == "919822222222")
    assert form_lead["source"] == "Kiosk Application Form" and form_lead["documents"] == []
    assert form_lead["kiosk_form"]["documents"][0]["status"] == "on_kiosk_form"
    assert "view_url" not in form_lead["kiosk_form"]["documents"][0]
    assert "919811111111" not in ids  # the form's SBI lead


def test_a_kiosk_form_lead_s_documents_are_listed_without_a_link(client, keys, form, files):
    out = _get(client, "/api/partner/v1/leads", ACQ_KEY).json()
    asha = next(a for a in out["data"] if a["lead_id"] == "919000000002")
    d = asha["kiosk_form"]["documents"][0]
    assert d["file_name"] == "pan.pdf" and d["status"] == "on_kiosk_form" and "view_url" not in d


def test_documents_open_view_only_and_an_unmasked_aadhaar_gets_no_link(client, keys, files):
    lead = next(a for a in _get(client, "/api/partner/v1/leads", ACQ_KEY).json()["data"] if a["lead_id"] == "919000000001")
    aadhaar = _doc(lead, "aadhaar")
    assert aadhaar["status"] == "waiting_for_masking" and aadhaar["view_url"] is None
    assert _doc(lead, "photo")["status"] == "file_missing"
    pan = _doc(lead, "pan")
    assert pan["status"] == "viewable" and pan["view_url"].startswith("https://disha.example.in/api/partner/v1/documents/d-pan?")
    url = urlparse(pan["view_url"])
    r = client.get(url.path + "?" + url.query)
    assert r.status_code == 200 and r.content == b"%PDF-1.4 pan"
    assert r.headers["content-disposition"].startswith("inline")
    assert "no-store" in r.headers["cache-control"]


def test_an_aadhaar_is_refused_even_with_a_valid_link_until_it_is_masked(client, keys, files):
    exp = int(datetime.now(timezone.utc).timestamp()) + 60
    sig = partner_leads.sign("acquisition", "d-aadhaar", exp)
    path = f"/api/partner/v1/documents/d-aadhaar?caller=acquisition&expires={exp}&sig={sig}"
    assert client.get(path).status_code == 409
    db = TestingSessionLocal()
    db.get(OnboardingDocument, "d-aadhaar").masked_at = datetime.now(timezone.utc)
    db.commit()
    db.close()
    assert client.get(path).status_code == 200


def test_an_expired_changed_or_other_caller_s_link_is_refused(client, keys, files, monkeypatch):
    lead = next(a for a in _get(client, "/api/partner/v1/leads", ACQ_KEY).json()["data"] if a["lead_id"] == "919000000001")
    url = urlparse(_doc(lead, "pan")["view_url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    base = url.path
    assert client.get(f"{base}?caller=esaf&expires={q['expires']}&sig={q['sig']}").status_code == 403
    assert client.get(f"{base}?caller=acquisition&expires={int(q['expires']) + 1}&sig={q['sig']}").status_code == 403
    other = "/api/partner/v1/documents/d-aadhaar"
    assert client.get(f"{other}?caller=acquisition&expires={q['expires']}&sig={q['sig']}").status_code == 403
    assert not partner_leads.link_ok("acquisition", "d-pan", int(q["expires"]), q["sig"], now=int(q["expires"]) + 1)
    # A new key ends every link given with the old one.
    monkeypatch.setenv("PARTNER_ACQUISITION_API_KEY", "b" * 40)
    assert client.get(url.path + "?" + url.query).status_code == 403
