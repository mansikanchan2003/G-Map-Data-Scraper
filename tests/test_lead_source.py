"""The Inbox's lead-source label (lead_source, 29 Dec 2026): where each lead came from."""
import pytest

from src.services import kiosk_form_api, lead_source
from tests.test_whatsapp_inbox import OTHER, PHONE, client, db, say, stub_meta  # noqa: F401  (fixtures)

WEB = "+919000000003"


@pytest.mark.parametrize("raw,key,label", [
    ("GoogleAds", "google_ads", "Google Ads"), ("googleads", "google_ads", "Google Ads"),
    ("facebook", "facebook", "Facebook"), ("fb", "facebook", "Facebook"),
    ("instagram", "instagram", "Instagram"), ("ig", "instagram", "Instagram"),
    ("chatgpt.com", "chatgpt", "ChatGPT"), ("https://chatgpt.com/", "chatgpt", "ChatGPT"),
    ("AutoGMap", "disha", "DISHA"), ("DISHA", "disha", "DISHA"),
    ("google", "google", "Google"), ("", "direct", "Direct"), (None, "direct", "Direct"),
])
def test_the_forms_many_spellings_fold_into_one_name_each(raw, key, label):
    assert lead_source.canonical(raw) == {"key": key, "label": label}


def test_a_facebook_click_with_no_tag_is_facebook_and_an_unknown_source_keeps_its_name():
    assert lead_source.canonical(None, fbclid="abc")["label"] == "Facebook"
    assert lead_source.canonical("YouTube") == {"key": "other:youtube", "label": "YouTube"}


@pytest.fixture
def form(monkeypatch):
    leads = [{"id": "1", "mobile": WEB[-10:], "utm_source": "GoogleAds", "utm_medium": "cpc"},
             {"id": "2", "mobile": "91" + PHONE[-10:], "utm_source": "fb"}]
    monkeypatch.setattr(kiosk_form_api, "peek", lambda: leads)
    return leads


def test_each_lead_in_the_inbox_says_where_it_came_from(db, client, form):
    say(db, "hello")                                    # PHONE: our campaign reached them, and they filled the form via Facebook
    from src.services import inbox
    inbox.record_inbound(db, {"from": WEB.lstrip("+"), "id": "wamid.web1", "type": "text", "text": {"body": "hi"}}, "Web")
    inbox.record_inbound(db, {"from": OTHER.lstrip("+"), "id": "wamid.oth1", "type": "text", "text": {"body": "hi"}}, "Other")
    db.commit()
    listing = {c["phone"]: c for c in client.get("/api/v1/inbox/conversations").json()}

    web = listing[WEB]["source"]
    assert (web["label"], web["via"]) == ("Google Ads", "form")
    assert "GoogleAds / cpc" in web["detail"]

    ours = listing[PHONE]["source"]
    assert ours["label"] == "Facebook" and "also reached by a DISHA campaign" in ours["detail"]

    assert listing[OTHER]["source"] is None             # not a lead: another team's chat

    one = client.get(f"/api/v1/inbox/conversations/{WEB.lstrip('+')}").json()
    assert one["source"]["label"] == "Google Ads"


def test_a_campaign_lead_not_on_the_form_is_disha(db, client, monkeypatch):
    monkeypatch.setattr(kiosk_form_api, "peek", lambda: [])
    say(db, "hello")
    s = {c["phone"]: c for c in client.get("/api/v1/inbox/conversations").json()}[PHONE]["source"]
    assert (s["label"], s["via"]) == ("DISHA", "campaign")


def test_without_the_forms_key_the_inbox_never_calls_it(db, client, monkeypatch):
    monkeypatch.delenv("KIOSK_FORM_API_KEY", raising=False)
    monkeypatch.setattr(kiosk_form_api.requests, "get", lambda *a, **k: pytest.fail("called without a key"))
    say(db, "hello")
    s = {c["phone"]: c for c in client.get("/api/v1/inbox/conversations").json()}[PHONE]["source"]
    assert s["label"] == "DISHA"


def test_peek_never_waits_for_the_form(monkeypatch):
    kiosk_form_api.reset_cache()
    monkeypatch.setenv("KIOSK_FORM_API_KEY", "k")
    started = []
    monkeypatch.setattr(kiosk_form_api.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": lambda self: started.append(name)})())
    assert kiosk_form_api.peek() is None and started == ["kiosk-form-leads"]
    assert kiosk_form_api.peek() is None and started == ["kiosk-form-leads"]   # one read at a time
    kiosk_form_api.reset_cache()
