"""Chat with DISHA about herself (knowledge/disha-self.md, 2 Jan 2027): "what can you do", "aap kaun ho", "hello"
answer instantly in the asker's language, and never take over a question that is more than small talk."""
import re

import pytest

from src.services import disha_chat as dc
from src.services import disha_chat_index as dci
from src.services import disha_chat_kb as kb

from tests.test_disha_chat import ADMIN, db  # noqa: F401

DEVANAGARI = re.compile(r"[\u0900-\u097f]")

CASES = [
    ("what can you do", "What can you do", "en"),
    ("What can you do?", "What can you do", "en"),
    ("tum kya kya kar sakti ho", "What can you do", "hinglish"),
    ("तुम क्या-क्या कर सकती हो?", "What can you do", "hi"),
    ("aap kaun ho", "Who are you", "hinglish"),
    ("आप कौन हो", "Who are you", "hi"),
    ("who are you", "Who are you", "en"),
    ("what is your name", "Who are you", "en"),
    ("hello", "Hello", "en"),
    ("Hi DISHA!", "Hello", "en"),
    ("नमस्ते", "Hello", "hi"),
    ("kaisi ho", "How are you", "hinglish"),
    ("who made you", "Who made you", "en"),
    ("tell me a joke", "Tell me a joke", "en"),
    ("bye", "Bye", "en"),
]


@pytest.mark.parametrize("q,title,lang", CASES)
def test_small_talk_gets_her_own_answer_in_the_askers_language(db, q, title, lang):
    card = dc.instant(db, q, ADMIN)
    assert card is not None and card["intent"] == "self", (q, card and card.get("intent"))
    assert card["sources"] == ["knowledge/disha-self.md: " + title]
    assert card["lang"] == lang
    if lang == "hi":
        assert DEVANAGARI.search(card["text"])
    else:
        assert not DEVANAGARI.search(card["text"]), card["text"]


@pytest.mark.parametrize("q", ["hello, how many leads today?", "what can you do for campaigns", "kitne leads aaye aaj",
                               "what is the name of the leads table", "How many agents are there?", "hi leads",
                               "What is Eko?", "ESAF registration fee?"])
def test_more_than_small_talk_keeps_its_own_answer(db, q):
    card = dc.instant(db, q, ADMIN)
    assert card is None or card["intent"] != "self", (q, card and card.get("text"))


def test_she_is_the_acquisition_assistant_and_names_all_three_banks(db):
    text = open(kb.PACKS["self"], encoding="utf-8").read()
    secs = {s["title"]: s for s in kb.parse(text)}
    for title in ("What can you do", "Who are you", "What is Eko"):
        for field in ("text", "text_hi"):
            t = secs[title][field]
            for bank in ("SBI", "ESAF", "HDFC"):
                assert bank in t, (title, field, bank)
    assert "growth assistant" not in text.lower().replace('never a "growth assistant"', "")
    assert "acquisition assistant" in secs["Who are you"]["text"]
    for lang in ("en", "hinglish", "hi"):
        card = dc.instant(db, {"en": "what can you do", "hinglish": "tum kya kar sakti ho",
                               "hi": "तुम क्या कर सकती हो"}[lang], ADMIN)
        assert all(b in card["text"] for b in ("SBI", "ESAF", "HDFC")), (lang, card["text"])


def test_instant_sections_have_all_three_languages():
    for s in kb.parse(open(kb.PACKS["self"], encoding="utf-8").read()):
        if s.get("instant"):
            assert s["text"] and s.get("text_hi") and s.get("text_hl"), s["title"]


def test_phrase_matching_finds_whole_keys_only():
    q = kb.norm("Tum KYA-kya kar sakti ho??")
    assert q == "tum kya kya kar sakti ho"
    assert kb.phrase_in("kya kya kar sakti", q)
    assert not kb.phrase_in("kya kar sakti", kb.norm("kya karsakti"))
    assert not kb.phrase_in("hi", kb.norm("high leads"))
    # a longer key beats a shorter one of another section
    sec = kb.self_answer("what can you do")
    assert sec["title"] == "What can you do"


def test_claudes_prompt_knows_who_she_is(db):
    prompt, _ = dc.build_prompt(db, "How does the scraping autopilot decide where to search?", "en", ADMIN)
    assert dc.PERSONA in prompt and "acquisition assistant" in prompt and "HDFC" in prompt


def test_the_static_snapshot_holds_the_self_pack():
    static = dci.load_static()
    assert static["knowledge"]["self"]
    assert any(s.get("instant") for s in static["knowledge"]["self"])


# 2 Jan 2027, the owner: "it hardly has any knowledge". Hindi brand spellings are recognised, the bot's
# confirmed FAQ reaches Claude's facts, and SBI's FAQ figures never answer an ESAF or HDFC question.
def test_hindi_brand_spellings_are_recognised():
    from src.services import disha_chat_kb as kb
    assert "eko" in kb.tokens("ऐको क्या है")
    assert "esaf" in kb.tokens("ई-सैफ़ क्या है") and "esaf" in kb.tokens("ईसैफ में कितना पैसा लगता है")
    assert kb.wants_eko("एसबीआई किओस्क कैसे खोलें")
    assert kb.wants_eko("HDFC ke liye kya chahiye")


def test_bot_faq_reaches_claude_but_never_for_esaf_or_hdfc():
    from src.services import disha_chat as dc
    assert any("documents" in l.lower() for l in dc.faq_lines("documents kya lagenge"))
    assert dc.faq_lines("ईसैफ में कितना पैसा लगता है") == []
    assert dc.faq_lines("HDFC documents") == []


def test_persona_is_a_woman_in_hindi():
    from src.services import disha_chat as dc
    assert "feminine" in dc.PERSONA and "acquisition assistant" in dc.PERSONA
