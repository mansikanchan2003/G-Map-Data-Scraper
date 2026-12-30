"""Chat with DISHA about Eko (knowledge/eko-kiosk.md, from kiosk.eko.in, read 30 Dec 2026)."""
import pytest

from src.services import disha_chat as dc
from src.services import disha_chat_index as dci
from src.services import disha_chat_kb as kb

from tests.test_disha_chat import ADMIN, db  # noqa: F401


EKO_QS = ["What is Eko?", "ESAF registration fee?", "documents for SBI kiosk operator", "Eko kya hai"]


@pytest.mark.parametrize("q", EKO_QS)
def test_eko_questions_get_an_eko_answer_citing_kiosk_eko_in(db, q):
    card = dc.instant(db, q, ADMIN)
    assert card is not None and card["intent"] == "eko", (q, card and card.get("intent"))
    assert "kiosk.eko.in" in card["text"] and card["sources"][0].startswith("kiosk.eko.in: ")


def test_the_eko_answers_say_the_right_thing(db):
    fee = dc.instant(db, "ESAF registration fee?", ADMIN)["text"]
    assert "2,100" in fee
    docs = dc.instant(db, "documents for SBI kiosk operator", ADMIN)
    assert "SBI" in docs["sources"][0] and "ocument" in docs["sources"][0]
    hinglish = dc.instant(db, "Eko kya hai", ADMIN)
    assert hinglish["text"].startswith("Eko ki website (kiosk.eko.in)")


def test_the_eko_facts_keep_the_house_rules():
    text = open(kb.PACKS["eko"], encoding="utf-8").read()
    # What an answer can show (the sections; the house rules above them name the banned words).
    body = " ".join(s["title"] + " " + s["text"] for s in kb.parse(text)).lower()
    for banned in ("guaranteed", "rbi approved", "zero investment", " free ", "official"):
        assert banned not in body, banned
    # "Banking Touch Point" is ESAF's name only: never in the HDFC section.
    hdfc = [s for s in kb.parse(text) if "hdfc" in s["title"].lower()]
    assert hdfc and all("touch point" not in s["text"].lower() for s in hdfc)
    # Each section names its source: a kiosk.eko.in page, or (ESAF earnings) the owner's rule.
    for s in kb.parse(text):
        assert "kiosk.eko.in" in s["source"] or "owner's standing rule" in s["source"], s["title"]


def test_disha_questions_keep_their_disha_answers(db):
    assert dc.instant(db, "What is ESAF?", ADMIN)["intent"] == "define_esaf"
    assert dc.instant(db, "What is a CSP?", ADMIN)["intent"] == "define_csp"
    card = dc.instant(db, "Where do I see the SBI branches?", ADMIN)
    assert card is None or card["intent"] != "eko"


def test_the_live_app_is_eko_and_summary_says_so(db):
    assert kb.eko_allowed() is True
    assert dc.summary(db, ADMIN)["eko"] is True


def test_claudes_prompt_carries_eko_facts_for_an_eko_question(db):
    prompt, _ = dc.build_prompt(db, "How does the ESAF offer compare with SBI for a shop owner?", "en", ADMIN)
    assert "[eko]" in prompt and dc.EKO_RULES in prompt
    plain, _ = dc.build_prompt(db, "Why does the scraping autopilot pause at night?", "en", ADMIN)
    assert dc.EKO_RULES not in plain


def test_the_static_snapshot_holds_both_knowledge_packs():
    static = dci.load_static()
    assert dci.build_static() == static
    assert static["knowledge"]["eko"]
