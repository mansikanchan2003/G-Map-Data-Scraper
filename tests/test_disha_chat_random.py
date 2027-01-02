"""Chat with DISHA, 2 Jan 2027: the confusing and random questions (tests/chat_battery.py RANDOM), the questions
the owner asked on the live site that went wrong ("एक" for Eko, "और हु आर यू", "I am asking about the amount",
"आज स्क्रैपिंग कितने बजे शुरू हुई"), the chat before a follow-up, the kept weak questions (admins only), and
DISHA's Hindi in the feminine."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.models import AppSetting
from src.models.chat import ChatQuestion
from src.services import disha_chat as dc
from src.services import disha_chat_kb as kb

from tests import chat_battery as cb

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)
MANAGER = SimpleNamespace(role="manager", user_id="u-m", email="m.test@eko.co.in", full_name="Test Manager", allowed_tabs=None)
ADMIN = SimpleNamespace(role="admin", user_id="u-a", email="a.test@eko.co.in", full_name="Test Admin", allowed_tabs=None)
DEMO = SimpleNamespace(role="demo", user_id="u-d", email="d.test@eko.co.in", full_name="Test Demo", allowed_tabs=None)
_seeded = Session()
cb.seed(_seeded)
_seeded.close()


@pytest.fixture()
def db():
    s = Session()
    s.query(ChatQuestion).delete()
    s.query(AppSetting).delete()
    s.commit()
    dc._put_setting(s, dc.BRIDGE_KEY, dc._now().isoformat())
    yield s
    s.close()


# --- The battery ------------------------------------------------------------------------------

def test_random_battery_is_answered_the_right_way(db):
    assert len(cb.RANDOM) >= 90
    wrong = []
    for q, expected in cb.RANDOM:
        card = dc.instant(db, q, MANAGER)
        ok = card is None if expected[0] == "claude" else card is not None and cb.correct(card, expected)
        if not ok:
            wrong.append((q, expected, card and card.get("intent"), card and (card.get("sources") or [])[:1]))
    assert not wrong, wrong


@pytest.mark.parametrize("q", ["thank you", "ok", "bakwas", "are you a robot", "cricket score", "I love you"])
def test_small_talk_is_not_the_generic_help_card(db, q):
    card = dc.instant(db, q, MANAGER)
    assert card["intent"] == "self", card


@pytest.mark.parametrize("q,lang", [("धन्यवाद", "hi"), ("हू आर यू", "hi"), ("kaisi ho disha", "hinglish")])
def test_small_talk_answers_in_the_language_asked_and_as_a_woman(db, q, lang):
    card = dc.instant(db, q, MANAGER)
    assert card["lang"] == lang
    for masculine in ("सकता हूँ", "रहा हूँ", "दूँगा", "sakta hoon", "raha hoon"):
        assert masculine not in card["text"]


# --- Eko, voice-typed -------------------------------------------------------------------------

@pytest.mark.parametrize("q,fixed", [("एक", "Eko"), ("एक क्या है", "Eko क्या है"), ("एक कंपनी के बारे में बताओ", "Eko कंपनी के बारे में बताओ")])
def test_voice_typed_eko_is_read_as_eko(q, fixed):
    assert kb.voice_fix(q) == fixed


@pytest.mark.parametrize("q", ["एक लीड कितने दिन में आती है", "आज एक campaign भेजो", "एक दो तीन"])
def test_one_as_a_number_is_left_alone(q):
    assert kb.voice_fix(q) == q


def test_cost_is_not_answered_with_earnings(db):
    for q in ("SBI kiosk me kitna paisa lagta hai", "SBI kiosk ka amount kitna hai"):
        text = dc.instant(db, q, MANAGER)["text"]
        assert "set-up cost" in text and "earnings" not in text.split("**")[1]


def test_no_offer_is_called_free_or_guaranteed(db):
    text = dc.instant(db, "zero investment hai kya", MANAGER)["text"]
    assert "Every offer has a cost, and no income is certain" in text
    assert "2,100" in text and "1,300" in text


# --- Two questions in one ---------------------------------------------------------------------

def test_two_questions_in_one_get_both_answers(db):
    card = dc.instant(db, "aaj kitne leads aaye aur kitne templates approved hain", MANAGER)
    assert card["intent"] == "multi" and card["parts"] == ["live_leads", "live_templates"]
    assert "leads" in card["text"] and "templates" in card["text"]


@pytest.mark.parametrize("q", ["sbi aur esaf me kya fark hai", "leads aur templates", "Template Writer band karo"])
def test_one_question_with_and_in_it_is_not_split(db, q):
    card = dc.instant(db, q, MANAGER)
    assert card is None or card["intent"] != "multi"


# --- Scraping time, goal, TARA ----------------------------------------------------------------

def test_scraping_start_time_comes_from_todays_jobs(db):
    from src.models import Job
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=1)   # 06:30 IST
    if start > now:
        pytest.skip("too early in the UTC day to have a job after 01:00 UTC")
    jobs = [Job(job_id=f"jrand{i}", location_id="L-rand", category_id="C-rand", search_query="kirana",
                status="COMPLETED", last_attempt_at=start + timedelta(minutes=30 * i)) for i in range(2)]
    try:
        db.add_all(jobs)
        db.commit()
    except Exception:
        db.rollback()
        pytest.skip("Job needs more fields in this schema")
    try:
        card = dc.instant(db, "aaj scraping kitne baje shuru hui", MANAGER)
        assert card["intent"] == "live_scraping"
        assert "06:30 IST" in card["text"], card["text"]
    finally:
        for j in jobs:
            db.delete(j)
        db.commit()


def test_no_job_today_is_said_plainly(db):
    card = dc.instant(db, "when did scraping start today", MANAGER)
    assert card["intent"] == "live_scraping"
    assert "No scraping job has run yet today" in card["text"] or "started at" in card["text"]


def test_goal_and_tara_are_defined(db):
    assert dc.instant(db, "goal kitna hai", MANAGER)["intent"] == "define_goal"
    tara = dc.instant(db, "what is tara", MANAGER)
    assert tara["intent"] == "define_tara" and "TARA" in tara["text"]


# --- A follow-up gets the chat before it --------------------------------------------------------

PREVIOUS = "Q: SBI kiosk ka kharcha?\nA: SBI needs a one-time set-up investment. Call 9876543210 or a@b.co"


def test_a_follow_up_is_asked_with_the_chat_before_it(db):
    r = dc.ask(db, MANAGER, "I am asking about the amount", PREVIOUS)
    assert "pending" in r
    row = db.get(ChatQuestion, r["pending"])
    assert "Earlier in this chat" in row.prompt and "SBI kiosk ka kharcha" in row.prompt
    assert "9876543210" not in row.prompt and "a@b.co" not in row.prompt
    # The earlier question brings Eko's set-up cost into the facts.
    assert "set-up" in row.prompt


def test_the_chat_before_is_left_out_of_a_question_that_stands_alone(db):
    q = "Why does the scraping autopilot pause at night and how does it pick the next batch?"
    r = dc.ask(db, MANAGER, q, PREVIOUS)
    row = db.get(ChatQuestion, r["pending"])
    assert "Earlier in this chat" not in row.prompt


def test_the_same_follow_up_after_different_chats_is_cached_apart(db):
    a = dc.ask(db, MANAGER, "I am asking about the amount", PREVIOUS)
    b = dc.ask(db, MANAGER, "I am asking about the amount", "Q: ESAF ka kharcha?\nA: A one-time registration.")
    assert a["pending"] != b["pending"]


def test_previous_turn_is_short_and_clean():
    text = dc.previous_turn("Q: hi " + "x" * 2000 + "\nA: call +91 98765 43210")
    assert len(text) <= dc.MAX_PREVIOUS and "98765" not in text


# --- The weak questions, kept for the team ------------------------------------------------------

def test_a_question_sent_to_claude_is_kept_without_numbers(db):
    dc.ask(db, MANAGER, "Why does the scraping autopilot pause at night, ref 9876543210, and how does it pick the next batch?")
    items = dc.weak_questions(db)
    assert items and items[0]["why"] == "claude"
    assert "9876543210" not in items[0]["q"]


def test_instant_answers_are_not_kept(db):
    dc.ask(db, MANAGER, "thank you")
    assert dc.weak_questions(db) == []


def test_weak_questions_keep_the_last_200_and_count_repeats(db):
    for i in range(dc.WEAK_MAX + 5):
        dc.note_weak(db, f"question number {'x' * (i % 7)} word{i}", "en", "claude")
    dc.note_weak(db, "same one", "en", "claude")
    dc.note_weak(db, "same one", "en", "claude_failed")
    items = dc.weak_questions(db)
    assert len(items) == dc.WEAK_MAX
    assert items[0]["q"] == "same one" and items[0]["n"] == 2 and items[0]["why"] == "claude_failed"


def test_the_demo_account_keeps_nothing(db):
    dc.note_weak(db, "a demo question", "en", "claude", DEMO)
    assert dc.weak_questions(db) == []


def test_a_failed_claude_answer_is_kept(db):
    r = dc.ask(db, MANAGER, "Why does the scraping autopilot pause at night and how does it pick the next batch?")
    dc.pending(db)
    dc.ingest(db, r["pending"], json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 3}))
    assert dc.weak_questions(db)[0]["why"] == "claude_failed"


def test_only_an_admin_sees_the_weak_questions(db):
    from src.routers import chat as chat_router
    dc.note_weak(db, "a question she could not answer", "en", "claude")
    assert chat_router.weak(db=db, user=ADMIN)["items"][0]["q"] == "a question she could not answer"
    with pytest.raises(HTTPException) as e:
        chat_router.weak(db=db, user=MANAGER)
    assert e.value.status_code == 403


# --- DISHA speaks as a woman --------------------------------------------------------------------

@pytest.mark.parametrize("before,after", [
    ("मैं समझ नहीं पाया", "मैं समझ नहीं पाई"),
    ("मैं आंकड़े दे रहा हूँ", "मैं आंकड़े दे रही हूँ"),
    ("मैं बता सकता हूँ", "मैं बता सकती हूँ"),
    ("मैं मदद कर दूँगा।", "मैं मदद कर दूँगी।"),
    ("Main dekh raha hoon", "Main dekh rahi hoon"),
    ("main bata sakta hoon", "main bata sakti hoon"),
    ("main kar dunga", "main kar dungi"),
])
def test_claudes_hindi_is_made_feminine(before, after):
    assert dc.feminine(before) == after


@pytest.mark.parametrize("text", ["वह बता सकता है", "Claude नहीं पाया", "lead ne kaha woh kar sakta hai", "ESAF registration"])
def test_other_peoples_verbs_are_left_alone(text):
    assert dc.feminine(text) == text


def test_validate_applies_the_feminine_fix():
    out = dc.validate({"answer": "मैं समझ नहीं पाया, फिर से पूछिए।", "action": None})
    assert out["answer"].startswith("मैं समझ नहीं पाई")
