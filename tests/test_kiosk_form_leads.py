"""
The Kiosk Application Form's leads on the Applications tab (11 Dec 2026): read from the
form's Leads API with DISHA's own key, labelled as the form's admin dashboard labels them,
joined to DISHA's row by mobile, and the rest added as rows marked "Kiosk form".
"""
import pytest

from src.services import kiosk_form_api, kiosk_form_leads
from tests.test_applications import _by_phone, client  # noqa: F401  (the fixture)

KEY = "k" * 64

LEADS = [
    {  # the same person as DISHA's +919000000002, who also filled the form
        "id": 7, "mobile": "9000000002", "first_name": "Asha", "last_name": "Patel", "whatsapp": "9000000002",
        "gender": "female", "pincode": "363520", "district": "Surendranagar", "state": "Gujarat", "pan": "ABCDE****F",
        "pan_verified": True, "aadhaar_verified": False, "qualification_verdict": "STRONGLY_QUALIFIED",
        "qualification_ko_failed": "", "qualification_ko_flags": "education,age",
        "qualification_answers": {"investment": "yes", "franchise_background": "yes", "education": "12th"},
        "utm_source": "AutoGMap", "utm_medium": "whatsapp", "utm_campaign": "x", "fbclid": "",
        "submitted_at": "2026-12-05T10:00:00Z", "created_at": "2026-12-04T09:00:00Z", "updated_at": "2026-12-05T10:00:00Z",
        "stage": "Submitted", "partner_bank": "sbi", "pincode_matched": True, "pincode_area": "Chotila",
        "pincode_qualification": "matched", "document_count": 1, "visit_count": 3,
        "changed_at": "2026-12-05T10:00:00Z", "shop_type": "Kirana",
        "documents": [{"key": "pan", "filename": "pan.pdf", "mime_type": "application/pdf", "size": 10,
                       "uploaded_at": "2026-12-05T10:00:00Z"}],
        "notes": [{"author": "kavya", "note": "Called, will visit branch", "created_at": "2026-12-06T10:00:00Z"}],
        "activity": [{"event": "started", "detail": "", "actor": "", "created_at": "2026-12-04T09:00:00Z"},
                     {"event": "admin_edited", "detail": "pincode", "actor": "shashank", "created_at": "2026-12-05T09:00:00Z"}],
    },
    {  # only on the form, from a Facebook ad
        "id": 8, "mobile": "9811111111", "first_name": "Ravi", "last_name": "", "pincode": "110001",
        "district": "New Delhi", "state": "Delhi", "qualification_verdict": "", "fbclid": "abc", "utm_source": "",
        "submitted_at": None, "created_at": "2026-12-08T09:00:00Z", "stage": "Qualifying", "partner_bank": "sbi",
        "pincode_matched": False, "document_count": 0, "visit_count": 1, "changed_at": "2026-12-08T09:00:00Z",
        "documents": [], "notes": [], "activity": [], "brand_new_column": "kept",
    },
]


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


@pytest.fixture
def form(monkeypatch):
    calls = []

    def get(url, headers=None, params=None, timeout=None):
        calls.append({"url": url, "headers": headers, "params": params})
        # Two pages, to follow next_cursor.
        if not params.get("cursor"):
            return _Resp(200, {"status": 0, "count": 1, "next_cursor": "p2", "data": LEADS[:1]})
        return _Resp(200, {"status": 0, "count": 1, "next_cursor": None, "data": LEADS[1:]})

    monkeypatch.setenv("KIOSK_FORM_API_KEY", KEY)
    monkeypatch.setattr(kiosk_form_api.requests, "get", get)
    kiosk_form_api.reset_cache()
    yield calls
    kiosk_form_api.reset_cache()


def test_without_a_key_nothing_is_called_and_the_tab_is_as_before(client, monkeypatch):
    monkeypatch.delenv("KIOSK_FORM_API_KEY", raising=False)
    monkeypatch.setattr(kiosk_form_api.requests, "get", lambda *a, **k: pytest.fail("called without a key"))
    kiosk_form_api.reset_cache()
    stats, apps = _by_phone(client)
    assert stats["kiosk"]["configured"] is False
    assert all(a["origin"] == "disha" and a["kiosk"] is None for a in apps.values())


def test_the_key_is_sent_as_a_bearer_token_and_every_page_is_read(client, form):
    _by_phone(client)
    assert [c["params"].get("cursor") for c in form] == [None, "p2"]
    assert form[0]["headers"]["Authorization"] == f"Bearer {KEY}"
    assert form[0]["url"] == "https://kiosk.eko.in/api/leads/v1"


def test_a_form_lead_is_joined_to_the_disha_application_with_the_same_mobile(client, form):
    stats, apps = _by_phone(client)
    a = apps["+919000000002"]
    assert a["origin"] == "disha" and a["kiosk"]["id"] == 7
    k = a["kiosk"]
    # The form's dashboard labels.
    assert k["stage"] == "Submitted" and k["verdict_label"] == "Strongly qualified"
    assert k["flagged"] == ["12th pass only", "borderline age"]
    assert k["source"] == "DISHA" and k["bank"] == "SBI" and k["pincode_matched"] is True
    assert k["documents"][0]["label"] == "PAN Card (Self Attested)"
    # The heavy parts come only when the lead is opened (22 Dec 2026).
    assert "activity" not in k and "fields" not in k and k["activity_count"] == 2
    full = client.get("/api/v1/applications/kiosk/7").json()
    assert [x["label"] for x in full["activity"]] == ["Started application — Mobile", "Edited by an admin"]
    assert full["activity"][1]["actor"] == "shashank"
    assert {"question": "Do you have Franchise Background?", "answer": "Yes", "id": "franchise_background"} in k["answers"]
    assert {"question": "What is your highest education qualification?", "answer": "12th pass", "id": "education"} in k["answers"]
    labels = {f["label"]: f["value"] for f in full["fields"]}
    assert labels["Bank"] == "SBI" and labels["Shop type"] == "Kirana" and labels["PAN verified"] == "Yes"
    assert labels["Gender"] == "Female"
    # DISHA's own totals are DISHA's own.
    assert stats["total"] == 7 and stats["kiosk"]["total"] == 2
    assert stats["kiosk"]["matched"] == 1 and stats["kiosk"]["only"] == 1


def test_a_lead_only_on_the_form_is_a_row_of_its_own_counted_in_none_of_dishas_boxes(client, form):
    stats, apps = _by_phone(client)
    r = apps["+919811111111"]
    assert r["origin"] == "kiosk" and r["name"] == "Ravi"
    assert r["kiosk"]["source"] == "Facebook" and r["kiosk"]["verdict_label"] == "Not yet"
    assert r["stage"] == "Kiosk form · Qualifying" and r["verdict"] == "Kiosk form: Not yet"
    assert not (r["pin_qualified"] or r["strongly_qualified"] or r["not_qualified"] or r["submitted"])
    # A column the form adds later is still shown, under its own name.
    full = client.get("/api/v1/applications/kiosk/8").json()
    assert {"key": "brand_new_column", "label": "Brand new column", "value": "kept"} in full["fields"]


def test_form_rows_are_not_on_the_removed_list(client, form):
    _, removed = _by_phone(client, removed=True)
    assert "+919811111111" not in removed


def test_a_refused_key_keeps_the_tab_working_and_says_why(client, monkeypatch):
    monkeypatch.setenv("KIOSK_FORM_API_KEY", KEY)
    monkeypatch.setattr(kiosk_form_api.requests, "get", lambda *a, **k: _Resp(401, {"status": 1}))
    kiosk_form_api.reset_cache()
    stats, apps = _by_phone(client)
    assert "refused the key" in stats["kiosk"]["error"]
    assert KEY not in stats["kiosk"]["error"]
    assert all(a["origin"] == "disha" for a in apps.values())
    kiosk_form_api.reset_cache()


def test_the_list_is_read_once_and_kept_for_a_while(client, form):
    _by_phone(client)
    _by_phone(client)
    assert len(form) == 2  # two pages, once


def test_other_callers_get_dishas_rows_only(client, form):
    from src.services import applications
    from tests.test_applications import TestingSessionLocal
    db = TestingSessionLocal()
    try:
        out = applications.list_applications(db)
    finally:
        db.close()
    assert form == [] and all(a["kiosk"] is None for a in out["items"])


def test_last10_matches_any_way_of_writing_a_number():
    assert kiosk_form_leads.last10("+91 90000 00002") == kiosk_form_leads.last10("09000000002") == "9000000002"
    assert kiosk_form_leads.last10("123") == ""


def test_our_old_autogmap_links_show_as_disha():
    from src.services.kiosk_form_leads import source_label
    assert source_label({"utm_source": "AutoGMap"}) == "DISHA"
    assert source_label({"utm_source": "DISHA"}) == "DISHA"
    assert source_label({"utm_source": "Bank Sakhi"}) == "Bank Sakhi"
    assert source_label({"utm_source": ""}) == "Direct"
    assert source_label({"utm_source": "AutoGMap", "fbclid": "x"}) == "Facebook"


def test_an_unknown_form_lead_is_not_found(client, form):
    assert client.get("/api/v1/applications/kiosk/999").status_code == 404


def test_an_old_list_is_served_at_once_and_a_fresh_one_read_in_the_background(client, form, monkeypatch):
    started = []
    monkeypatch.setattr(kiosk_form_api.threading, "Thread",
                        lambda target, **kw: type("T", (), {"start": lambda self: started.append(target)})())
    _by_phone(client)
    assert len(form) == 2 and not started          # the first read waits for the form
    kiosk_form_api._cache["at"] -= kiosk_form_api.CACHE_SECONDS + 1
    stats, _ = _by_phone(client)
    assert stats["kiosk"]["total"] == 2 and len(form) == 2   # the old list, at once
    assert len(started) == 1
    _by_phone(client)
    assert len(started) == 1                       # one background read at a time
    started[0]()
    assert len(form) == 4 and kiosk_form_api._cache["refreshing"] is False
