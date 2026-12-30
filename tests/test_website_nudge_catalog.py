"""The 90 website-lead nudge templates: complete, inside Meta's limits, inside the copy rules."""
import re

from src.services import website_nudge_catalog as catalog
from src.services.eko_knowledge import vocabulary_problems
from src.services.sheet_templates import _check_meta_rules


def test_there_is_one_template_for_every_source_bank_step_and_language():
    entries = catalog.entries()
    assert len(entries) == 90
    keys = {(e["source"], e["bank"], e["step"], e["language"]) for e in entries}
    assert len(keys) == 90
    assert len({e["meta_name"] for e in entries}) == 90
    for e in entries:
        assert e["category"] == "UTILITY"
        assert e["meta_language"] == "en"
        assert e["meta_name"] == f"kiosk_{e['source']}_{e['bank']}_{e['step']}" + (
            "_hinglish" if e["language"] == "hinglish" else "")


def test_every_template_passes_metas_limits_and_the_plans_rules():
    for e in catalog.entries():
        assert catalog.problems(e) == [], (e["meta_name"], catalog.problems(e))
        # The sheet path's own Meta check (it reads named placeholders).
        assert _check_meta_rules(e["body"]) is None, e["meta_name"]


def test_no_template_uses_a_creator_pack_or_banned_word():
    for e in catalog.entries():
        assert vocabulary_problems(e["body"]) == [], e["meta_name"]
        low = e["body"].lower()
        for word in ("free", "zero investment", "guaranteed", "rbi approved", "official", "no investment"):
            assert not re.search(rf"\b{word}\b", low), (e["meta_name"], word)


def test_each_bank_is_called_by_its_own_name_and_hdfc_is_never_a_touch_point():
    for e in catalog.entries():
        text = e["body"]
        assert "Touch Point" not in text and "touch point" not in text.lower()
        if e["bank"] == "hdfc":
            assert "HDFC Bank Kiosk Operator" in text
        if e["bank"] == "esaf":
            assert "ESAF Banking Agent" in text
        if e["bank"] == "sbi":
            assert "SBI Kiosk Operator" in text
        other = {"sbi": ("ESAF", "HDFC"), "esaf": ("SBI", "HDFC"), "hdfc": ("SBI", "ESAF")}[e["bank"]]
        assert not any(o in text for o in other), e["meta_name"]


def test_no_template_names_where_the_lead_came_from_or_carries_money():
    for e in catalog.entries():
        low = e["body"].lower()
        for word in ("google", "instagram", "facebook", "chatgpt", "openai"):
            assert word not in low, (e["meta_name"], word)
        assert "₹" not in e["body"]
        assert not re.search(r"\b(earn\w*|income|commission|kamaa?i)\b", low)


def test_every_template_has_help_and_stop_buttons_and_an_opt_out_line():
    for e in catalog.entries():
        titles = [b["text"] for b in e["buttons"]]
        assert titles == [catalog.HELP_BUTTON[e["language"]], catalog.STOP_BUTTON[e["language"]]]
        assert all(len(t) <= 25 for t in titles)
        assert all(b["type"] == "QUICK_REPLY" for b in e["buttons"])
        assert "STOP" in e["body"].splitlines()[-1]


def test_placeholders_come_in_the_order_the_engine_fills_them():
    for e in catalog.entries():
        want = ["name", "pending_item", "link"] if e["step"] == "pending_step" else ["name", "link"]
        assert e["variables"] == want, e["meta_name"]
        assert set(e["samples"]) == set(want)
        assert e["samples"]["link"] == f"https://kiosk.eko.in/apply?bank={e['bank']}"


def test_the_five_source_sets_are_written_differently():
    for bank in catalog.BANKS:
        for step in catalog.STEPS:
            for lang in catalog.LANGUAGES:
                bodies = {catalog.body(s, bank, step, lang) for s in catalog.SOURCES}
                assert len(bodies) == 5, (bank, step, lang)


def test_find_returns_a_template_by_its_meta_name():
    e = catalog.find("kiosk_chatgpt_hdfc_pending_step_hinglish")
    assert e and e["bank"] == "hdfc" and e["language"] == "hinglish" and e["step"] == "pending_step"
    assert catalog.find("kiosk_nowhere") is None


def test_the_typed_wording_for_sheet_uploads_names_no_buttons_and_still_passes():
    for e in catalog.entries():
        typed = catalog.typed_body(e["body"])
        assert "*" not in typed
        assert "STOP" in typed.splitlines()[-1]
        assert catalog.problems(dict(e, body=typed)) == [], e["meta_name"]
        assert catalog.wordings(e) == [e["body"], typed]
