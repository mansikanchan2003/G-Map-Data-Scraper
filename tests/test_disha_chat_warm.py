"""Chat with DISHA answers every kind of question warmly (30 Dec 2026). The owner asked by voice
"क्या मैं दिशा का नाम चेंज कर सकती हूं" and got a cold "this is not in my information": the prompt said "use ONLY
the facts; if they do not cover the question, say so in one line", and the search, by English words only, found
nothing for a Hindi question. Now the question is searched in English too (disha_chat.search_words), the
everyday how-tos (knowledge/disha-app.md) answer instantly or reach Claude's prompt, every prompt carries a map
of the screens, and the rules ask for a warm answer with steps, never a bare "I don't know".

Retrieval only: no test here calls Claude."""
import pytest

from src.services import disha_chat as dc
from src.services import disha_chat_kb as kb

from tests.test_disha_chat import ADMIN, db  # noqa: F401

RENAME_HI = "क्या मैं दिशा का नाम चेंज कर सकती हूं"
RENAME_HINGLISH = "kya main disha ka naam badal sakti hoon"
RENAME_EN = "Can I rename DISHA?"

# (question, a fact that must reach Claude's prompt)
EVAL = [
    (RENAME_HI, "[app] Change DISHA's name, logo or colours"),
    (RENAME_HINGLISH, "[app] Change DISHA's name, logo or colours"),
    (RENAME_EN, "[app] Change DISHA's name, logo or colours"),
    ("logo kaise badle", "[app] Change DISHA's name, logo or colours"),
    ("how do I upload a sheet", "[app] Upload a sheet"),
    ("excel file kahan upload karun", "[app] Upload a sheet"),
    ("where do I see campaign results", "[app] See campaign results"),
    ("नतीजे कहाँ देखूं", "[app] See campaign results"),
    ("why did my campaign fail", "[table] whatsapp_campaign_recipients"),
    ("how do I send a campaign to my customers", "[app] Send a WhatsApp campaign"),
    ("naya template kaise banaye", "[app] Make a new WhatsApp template"),
    ("मैं टीम में किसी को कैसे जोड़ूं", "[app] Add a person to the team"),
    ("bot ke sawal kaise badlun", "[app] Change what the bot says"),
    ("how do I teach the bot an answer", "[app] Change what the bot says"),
    ("I forgot my password", "[app] Forgot password or cannot sign in"),
    ("पासवर्ड भूल गई", "[app] Forgot password or cannot sign in"),
    ("how do I add SBI branches from excel", "[app] Upload a sheet"),
    ("where is template studio", "[tab] Template Studio"),
    ("which table stores leads", "[table] lead_journeys"),
    ("ESAF registration fee kitni hai", "[eko] ESAF Banking Agent"),
    ("What is Eko?", "[eko] What is Eko"),
]


def _facts(prompt: str) -> str:
    return prompt.split("Facts:\n", 1)[1]


@pytest.mark.parametrize("question,fact", EVAL, ids=[q for q, _ in EVAL])
def test_the_fact_that_answers_reaches_claudes_prompt(db, question, fact):
    prompt, tokens = dc.build_prompt(db, question, dc.lang_of(question), ADMIN)
    assert fact in _facts(prompt), question
    assert "[screens] " in _facts(prompt)                 # the map of every screen, always
    assert tokens <= 3_500


def test_every_prompt_asks_for_a_warm_answer_and_never_a_bare_refusal(db):
    for question in (RENAME_HI, "how do I upload a sheet", "What is Eko?"):
        prompt, _ = dc.build_prompt(db, question, dc.lang_of(question), ADMIN)
        assert "warm, friendly and helpful" in prompt and "Never reply with a bare" in prompt
        assert "concrete steps" in prompt and "आप" in prompt
        assert "Use ONLY" not in prompt and "say so in one line" not in prompt
        # The safety rules stay.
        assert "Never invent files, tables, figures" in prompt and "Never write names, phone numbers or emails" in prompt
        assert "the app will ask them to confirm" in prompt



def test_the_question_is_searched_in_english_too():
    assert {"name", "change"} <= set(dc.search_words(RENAME_HI))
    assert {"name", "change"} <= set(dc.search_words(RENAME_HINGLISH))
    assert {"rename", "name", "change"} <= set(dc.search_words(RENAME_EN))
    # Words of the sentence are not searched: "main" found src/main.py.
    assert "main" not in dc.search_words(RENAME_HINGLISH) and "sakti" not in dc.search_words(RENAME_HINGLISH)


@pytest.mark.parametrize("question,opener", [(RENAME_HI, "ज़रूर"), (RENAME_HINGLISH, "Zaroor"), (RENAME_EN, "Happy to help")])
def test_can_i_rename_disha_is_answered_instantly_kindly_and_rightly(db, question, opener):
    card = dc.instant(db, question, ADMIN)
    assert card is not None and card["intent"] == "howto_app", (question, card and card["intent"])
    text = card["text"]
    assert text.startswith(opener)
    # One app for the whole team: no setting renames it or changes its look; the admin can take a change up.
    assert "not changed from the app" in text and "DISHA team" in text and "theme" in text
    assert card["links"] == []


@pytest.mark.parametrize("question,title", [
    ("how do I upload a sheet", "Upload a sheet"),
    ("मैं टीम में किसी को कैसे जोड़ूं", "Add a person to the team"),
    ("logo kaise badle", "Change DISHA's name, logo or colours"),
])
def test_the_everyday_how_tos_answer_instantly(db, question, title):
    card = dc.instant(db, question, ADMIN)
    assert card is not None and card["intent"] == "howto_app" and f"**{title}**" in card["text"]


def test_the_how_tos_name_only_real_screens():
    tabs = {t["label"] for t in dc.dci.get()["tabs"]}
    for sec in kb.sections("app"):
        screen = sec["source"].replace("Screen: ", "").rstrip(".")
        assert screen in tabs | {"sign-in page", "header"}, (sec["title"], screen)


def test_the_how_tos_keep_the_house_rules():
    text = open(kb.PACKS["app"], encoding="utf-8").read()
    body = " ".join(s["text"] for s in kb.parse(text)).lower()
    for word in ("free", "guaranteed", "rbi approved", "zero investment", "banking touch point"):
        assert word not in body, word


def test_the_fallback_without_claude_is_kind(db, monkeypatch):
    monkeypatch.setenv("CHAT_CLAUDE_MAX_PER_DAY", "0")
    card = dc.ask(db, ADMIN, "how is the goal calculated")
    assert card["intent"] == "no_claude" and "I could not find" not in card["text"] and card["links"]
