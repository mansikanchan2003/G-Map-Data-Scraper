"""Chat with DISHA, 25 Dec 2026: why Claude never answered (every CLI output shape the bridge can
hand over), the live answers (numbers from the database, by role), the glossary and "why" answers,
the where-to-look fallback, and the battery of real questions in English, Hindi and Hinglish."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.models import AppSetting
from src.models.chat import ChatQuestion
from src.services import claude_budget
from src.services import disha_chat as dc
from src.services import disha_chat_live as dcl

from tests import chat_battery as cb

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)
MANAGER = SimpleNamespace(role="manager", user_id="u-m", email="m.test@eko.co.in", full_name="Test Manager", allowed_tabs=None)
_seeded = Session()
cb.seed(_seeded)
_seeded.close()


@pytest.fixture()
def db(monkeypatch):
    s = Session()
    s.query(ChatQuestion).delete()
    s.query(AppSetting).delete()
    s.commit()
    monkeypatch.delenv("CHAT_CLAUDE_MAX_PER_DAY", raising=False)
    monkeypatch.delenv("CHAT_CLAUDE_ENABLED", raising=False)
    dc._put_setting(s, dc.BRIDGE_KEY, dc._now().isoformat())
    yield s
    s.close()


def _queue(db, q="Why does the scraping autopilot pause at night and how does it pick the next batch?"):
    r = dc.ask(db, MANAGER, q)
    assert "pending" in r, r
    dc.pending(db)
    return r["pending"]


# --- The CLI's output, every shape ------------------------------------------------------------

USAGE = {"input_tokens": 3000, "output_tokens": 80, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
SUCCESS = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "usage": USAGE}


@pytest.mark.parametrize("result", [
    '{"answer": "Autopilot waits for the network.", "action": null}',
    '```json\n{"answer": "Autopilot waits for the network.", "action": null}\n```',
    'Here you go:\n{"answer": "Autopilot waits for the network.", "action": null}\nHope it helps.',
    '{"answer": "Autopilot waits for the network {and} \\"quotes\\".", "action": null}',
])
def test_a_success_in_any_wrapping_is_answered(db, result):
    qid = _queue(db)
    r = dc.ingest(db, qid, json.dumps({**SUCCESS, "result": result}))
    assert r["ok"] and r["subtype"] == "success"
    card = dc.status(db, MANAGER, qid)["card"]
    assert card["intent"] == "claude" and card["text"].startswith("Autopilot waits for the network")
    assert claude_budget.summary(db)["today_ist"]["by_kind"]["chat"] == 1


def test_plain_prose_is_shown_as_the_answer(db):
    qid = _queue(db)
    assert dc.ingest(db, qid, json.dumps({**SUCCESS, "result": "The autopilot pauses while the network is down."}))["ok"]
    assert "network is down" in dc.status(db, MANAGER, qid)["card"]["text"]


def test_stream_lines_are_read(db):
    qid = _queue(db)
    lines = [json.dumps({"type": "system", "subtype": "init"}),
             json.dumps({**SUCCESS, "result": '{"answer": "From the stream.", "action": null}'})]
    assert dc.ingest(db, qid, "\n".join(lines))["ok"]


def test_error_max_turns_keeps_its_reason_on_the_row(db):
    qid = _queue(db)
    out = {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 2, "usage": USAGE, "exit_code": 1}
    r = dc.ingest(db, qid, json.dumps(out))
    assert r == {"ok": False, "id": qid, "reason": "error_max_turns", "subtype": "error_max_turns"}
    row = db.get(ChatQuestion, qid)
    assert row.status == "failed" and row.answer["reason"] == "error_max_turns" and row.prompt is None
    card = dc.status(db, MANAGER, qid)["card"]
    assert card["intent"] == "claude_failed" and "tool" in card["text"] and card["links"]   # never a dead end
    assert claude_budget.summary(db)["today_ist"]["by_kind"]["chat"] == 1                     # it reached the model


@pytest.mark.parametrize("out,reason", [
    ({"is_error": True, "subtype": "cli_exit_127", "result": "sh: claude: not found"}, "cli_exit_127"),
    ({"is_error": True, "result": "Invalid API key · Please run /login"}, "not_logged_in"),
    ({"is_error": True, "result": ""}, "cli_error"),                   # the old bridge's generic failure
    ({"type": "result", "subtype": "error_during_execution", "is_error": True}, "error_during_execution"),
])
def test_a_cli_that_never_reached_the_model_costs_no_budget(db, out, reason):
    qid = _queue(db)
    r = dc.ingest(db, qid, json.dumps(out))
    assert not r["ok"] and r["reason"] == reason
    assert db.get(ChatQuestion, qid).answer["reason"] == reason
    assert claude_budget.summary(db)["today_ist"]["by_kind"].get("chat", 0) == 0


@pytest.mark.parametrize("result,reason", [
    ("Credit balance is too low", "no_credit"),
    ("API Error: 500 Internal server error", "api_error"),
    ("Something odd happened for someone@example.com on 9876543210\nsecond line " + "x" * 300, "cli_error"),
])
def test_a_failure_keeps_a_short_masked_detail_for_the_log(db, result, reason):
    # 25 Dec 2026: two questions failed with "cli_error" and nothing else, so nobody could tell why.
    qid = _queue(db)
    r = dc.ingest(db, qid, json.dumps({"type": "result", "is_error": True, "result": result}))
    assert r["reason"] == reason
    row = db.get(ChatQuestion, qid)
    detail = row.answer["detail"]
    assert detail == r["detail"] and 0 < len(detail) <= 160 and "\n" not in detail
    assert "@" not in detail and "9876543210" not in detail
    if reason != "cli_error":
        assert row.answer["why"] == dc._WHY[reason]


def test_empty_and_empty_answer_fail_with_a_reason(db):
    qid = _queue(db)
    assert dc.ingest(db, qid, "")["reason"] == "empty"
    qid = _queue(db, "Why does the scraping autopilot pause at night and how is the next state chosen?")
    assert dc.ingest(db, qid, json.dumps({**SUCCESS, "result": '{"answer": "  ", "action": null}'}))["reason"] == "no_answer"


def test_unknown_question_is_reported(db):
    assert dc.ingest(db, "nope", json.dumps(SUCCESS))["reason"] == "no_such_question"


# --- The prompt -------------------------------------------------------------------------------

def test_prompt_carries_live_counts_but_no_personal_data(db):
    prompt, tokens = dc.build_prompt(db, "how are we doing against the goal this month", "en", MANAGER)
    assert "[live, as of" in prompt and "leads (documents submitted)" in prompt
    assert tokens <= 3500 and len(prompt) <= dc.MAX_CONTEXT_CHARS + 2500 + dc.LIVE_CHARS
    from src.models import Business
    from src.models.inbox import WhatsAppConversation, WhatsAppMessage
    for name, in db.query(Business.name).all():
        assert name not in prompt
    for phone, name in db.query(WhatsAppConversation.phone, WhatsAppConversation.profile_name).all():
        assert phone not in prompt and (not name or name not in prompt)
    for text, in db.query(WhatsAppMessage.body).all():
        assert not text or text not in prompt
    assert "no code fence" in prompt


def test_prompt_counts_follow_the_accounts_tabs(db):
    limited = SimpleNamespace(role="member", user_id="u-x", allowed_tabs=["dashboard"])
    line = dcl.prompt_summary(db, limited)
    assert "businesses found" in line and "leads" not in line and "templates" not in line


# --- Live answers and who sees them -----------------------------------------------------------

def test_live_numbers_match_the_database(db):
    c = dc.instant(db, "How many templates are approved?", MANAGER)
    assert c["intent"] == "live_templates" and c["stat"]["value"] == 2 and c["live"]["metric"] == "templates"
    c = dc.instant(db, "Punjab mein kitni dukaan scrape hui?", MANAGER)
    assert c["intent"] == "live_scraping" and c["stat"]["value"] == 3 and c["lang"] == "hinglish"
    c = dc.instant(db, "आज कितने डॉक्यूमेंट जमा हुए?", MANAGER)
    assert c["intent"] == "live_documents" and c["lang"] == "hi"
    c = dc.instant(db, "Aaj kitne logon ne WhatsApp pe reply kiya?", MANAGER)
    assert c["intent"] == "live_replies" and c["lang"] == "hinglish" and c["text"].startswith("Aaj **")


def test_a_limited_account_is_not_shown_numbers_of_a_tab_it_cannot_open(db):
    limited = SimpleNamespace(role="member", user_id="u-x", allowed_tabs=["dashboard"])
    c = dc.instant(db, "aaj kitne leads aaye?", limited)
    assert c["intent"] == "live_leads" and c["live"].get("hidden") and "stat" not in c


@pytest.mark.parametrize("q", ["Which chats need attention?", "How many chats need attention?",
                               "Kaunsi chats ko attention chahiye?"])
def test_attention_questions_get_the_live_number(db, q):
    assert dc.instant(db, q, MANAGER)["intent"] == "live_attention"


def test_why_a_chat_needs_attention_is_not_a_number(db):
    assert dc.instant(db, "Why does a chat need attention?", MANAGER)["intent"] != "live_attention"


@pytest.mark.parametrize("q", ["Where is the growth plan?", "Growth plan kahan hai?", "ग्रोथ प्लान कहाँ है?"])
def test_the_growth_plan_is_found_on_its_tab(db, q):
    c = dc.instant(db, q, MANAGER)
    assert "Plan" in c["text"] and any("Insights" in (l.get("label") or "") for l in c.get("links") or []), c


def test_replies_count_messages_stored_the_way_the_inbox_stores_them(db):
    # The inbox writes direction "IN"/"OUT" (src/services/inbox.py); "inbound" never reaches the database.
    from src.models.inbox import WhatsAppMessage
    before = dcl.count(db, "replies")
    assert before["total"] > 0 and before["today"] >= 0
    db.add(WhatsAppMessage(message_id="m-out", phone="910000000000", direction="OUT", kind="text", body="hi",
                           created_at=dc._now()))
    db.add(WhatsAppMessage(message_id="m-in", phone="910000000000", direction="IN", kind="text", body="hi",
                           created_at=dc._now()))
    db.commit()
    try:
        after = dcl.count(db, "replies")
        assert after["total"] == before["total"] + 1 and after["today"] == before["today"] + 1
    finally:
        db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id.in_(["m-out", "m-in"])).delete(synchronize_session=False)
        db.commit()


def test_one_is_said_in_the_singular():
    # "1 person ... (1 message in)", never "1 people ... (1 messages in)"; plural stays plural.
    one = {"today": 1, "week": 3, "month": 9, "people_today": 1, "people_week": 2, "people_month": 4}
    en = dcl._c_replies(one, "en", "today", set(), "")[0]
    assert "**1 person wrote to us on WhatsApp** today (1 message in)." in en
    hi = dcl._c_replies(one, "hi", "today", set(), "")[0]
    assert "1 व्यक्ति ने" in hi and "1 मैसेज आया" in hi
    week = dcl._c_replies(one, "en", "week", set(), "")[0]
    assert "**2 people wrote" in week and "(3 messages in)" in week
    table = dcl._c_replies(one, "en", "today", set(), "")[2]
    assert table["rows"][2] == ["Last 30 days", 4, 9]          # people over 30 days, not "-"
    att = dcl._c_attention({"needs_attention": 1, "with_a_person": 1, "bot_paused": 0}, "en", "today", set(), "")[0]
    assert att.startswith("**1 chat needs attention**; 1 is with a person")
    att = dcl._c_attention({"needs_attention": 7, "with_a_person": 2, "bot_paused": 1}, "en", "today", set(), "")[0]
    assert att.startswith("**7 chats need attention**; 2 are with a person")


def test_messages_sent_are_counted_like_the_daily_brief(db):
    from src.services import daily_brief
    s = dcl.count(db, "sent")
    assert s["today"] == {"sent": 2, "delivered": 2, "read": 1, "failed": 0}
    assert s["yesterday"] == {"sent": 2, "delivered": 2, "read": 0, "failed": 1}
    assert s["week"]["sent"] == 4 and s["week"]["failed"] == 1
    w = dcl._windows()
    brief_sent = next(c for c in daily_brief._counters(db) if c["key"] == "sent")["count"]
    assert brief_sent(w["yesterday"], w["today"]) == s["yesterday"]["sent"]   # the brief's "Messages sent"
    assert brief_sent(w["today"], dc._now() + timedelta(minutes=1)) == s["today"]["sent"]

    c = dc.instant(db, "How many messages were sent today?", MANAGER)
    assert c["intent"] == "live_sent" and c["stat"]["value"] == 2
    assert c["text"].startswith("**2 campaign messages went out** today: 2 delivered, 1 read so far. Yesterday: 2 sent.")
    c = dc.instant(db, "How many messages did we send yesterday?", MANAGER)
    assert c["intent"] == "live_sent" and c["stat"]["value"] == 2 and "1 could not be sent" in c["text"]
    c = dc.instant(db, "कल कितने मैसेज भेजे गए?", MANAGER)
    assert c["intent"] == "live_sent" and c["lang"] == "hi" and c["live"]["window"] == "yesterday"
    c = dc.instant(db, "Aaj kitne messages bheje gaye?", MANAGER)
    assert c["intent"] == "live_sent" and c["text"].startswith("Aaj **2 campaign messages gaye**")
    # The campaign card and how-to questions keep their answers.
    assert dc.instant(db, "How did the last campaign do?", MANAGER)["intent"] == "live_campaigns"
    assert dc.instant(db, "kitne campaign bheje gaye", MANAGER)["intent"] == "live_campaigns"
    assert dc.instant(db, "How do I send messages today?", MANAGER)["intent"] != "live_sent"


def test_welcome_tiles_match_the_answers_and_follow_the_accounts_tabs(db):
    tiles = dcl.today_tiles(db, MANAGER)
    leads, replies, sent = dcl.count(db, "leads"), dcl.count(db, "replies"), dcl.count(db, "sent")
    assert (tiles["leads"], tiles["leads_yesterday"]) == (leads["today"], leads["yesterday"])
    assert tiles["replied"] == replies["people_today"]
    assert (tiles["sent"], tiles["sent_yesterday"]) == (sent["today"]["sent"], sent["yesterday"]["sent"]) == (2, 2)
    assert tiles["attention"] == dcl.count(db, "attention")["needs_attention"] == 1   # the seeded waiting chat
    assert all(isinstance(tiles[k], int) for k in ("replied_yesterday", "sent_yesterday"))
    limited = SimpleNamespace(role="member", user_id="u-x", allowed_tabs=["dashboard"])
    assert set(dcl.today_tiles(db, limited).values()) == {None}
    assert dc.summary(db, MANAGER)["today"] == tiles


def test_demo_sees_every_number_and_nothing_is_saved(db):
    demo = SimpleNamespace(role="demo", user_id="u-demo", allowed_tabs=None)
    before = db.query(AppSetting).count()
    c = dc.instant(db, "How did the last campaign do?", demo)
    assert c["intent"] == "live_campaigns" and c["stat"]["value"] == 90
    assert db.query(AppSetting).count() == before


@pytest.mark.parametrize("q,intent", [
    ("What is ESAF?", "define_esaf"), ("CSP kya hota hai", "define_csp"), ("operator aur manager mein kya farak hai", "define_roles"),
    ("Why are leads not showing?", "why"), ("campaign fail kyun hua", "why"), ("How can I see a lead's documents?", "howto"),
    ("tempalte kitne aprooved hain", "live_templates"),          # typos
    ("what does the drop-off rescuer do", "agent"),              # "off" in a name is not an order
])
def test_key_intents(db, q, intent):
    assert dc.instant(db, q, MANAGER)["intent"] == intent


def test_fallback_without_claude_links_screens(db, monkeypatch):
    monkeypatch.setenv("CHAT_CLAUDE_MAX_PER_DAY", "0")
    c = dc.ask(db, MANAGER, "how is the goal calculated")
    assert c["intent"] == "no_claude" and "budget" in c["text"]
    assert "whatsapp-insights" in {l["tab"] for l in c["links"]}


# --- The battery ------------------------------------------------------------------------------

def test_battery_is_answered_instantly_and_correctly(db):
    assert len(cb.BATTERY) >= 80
    wrong = []
    for q, expected in cb.BATTERY:
        card = dc.instant(db, q, MANAGER)
        if card is None or not cb.correct(card, expected):
            wrong.append((q, expected, card and card.get("intent")))
    assert len(wrong) <= 4, wrong
