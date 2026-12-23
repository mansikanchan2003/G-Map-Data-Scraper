"""
"Agent ne kya seekha": the learning timeline (the user, 23 Dec 2026).

Every lesson, rule, reminder version, timing, FAQ link and learned answer, in
force, undone or dismissed; the correction it came from with names and numbers
taken out; the agent's KPIs before and after; and how often it was used since.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import AppSetting, User, WhatsAppConversation  # noqa: F401  (registers the tables)
from src.models.agent_runs import AgentRun
from src.routers.auth import current_user
from src.services import agent_telemetry, learning_loop, learning_timeline

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

PHONE = "+919000000077"


@pytest.fixture
def db(monkeypatch):
    s = Session()
    monkeypatch.setattr(learning_loop, "_gate", lambda rules: {"total": 31, "passed": 31, "failures": []})
    try:
        yield s
    finally:
        s.rollback()
        for model in (AgentRun, WhatsAppConversation, AppSetting):
            s.query(model).delete()
        s.commit()
        s.close()


def _client(db, role="admin"):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: User(email=f"{role}@eko.co.in", role=role, status="APPROVED")
    return TestClient(app)


@pytest.fixture
def client(db):
    previous = dict(app.dependency_overrides)
    try:
        yield _client(db)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def _run(db, agent, output, final=None, prompt=None, at=None, outcome=None, context=None, subject="t-1",
         evaluation=None, by="kavya@eko.co.in"):
    rid = agent_telemetry.log(db, agent, "chat" if agent.startswith("bot_") else "template", subject, output,
                              prompt=prompt, context=context, final_output=final,
                              finalized_by=by if final is not None or outcome else None,
                              outcome=outcome or ("edited" if final is not None and final != output else "pending"),
                              evaluation=evaluation)
    db.commit()
    if at is not None:
        db.query(AgentRun).filter(AgentRun.run_id == rid).update({"created_at": at})
        db.commit()
    return rid


def _lesson(db):
    _run(db, "template_writer", "Pakki kamaai ka mauka!\nAaj hi apply karein!",
         final="Kamaai ka ek naya mauka!\nAaj hi apply karein!")
    p = next(p for p in learning_loop.proposals(db) if p["kind"] == "copy_lesson")
    return learning_loop.accept(db, p["id"], "mansi@eko.co.in")


def _rule(db):
    db.add(WhatsAppConversation(phone=PHONE, profile_name="Ravi Kumar"))
    db.commit()
    _run(db, "bot_reply_disposition", "busy_busy", final="busy_later", subject=PHONE,
         prompt="Ravi bol raha hoon, busy hoon abhi, call 9876543210")
    p = next(p for p in learning_loop.proposals(db) if p["kind"] == "rule_phrase")
    return learning_loop.accept(db, p["id"], "mansi@eko.co.in")


def _coach(db):
    from src.services import bot_coach
    from src.services import onboarding_bot as bot
    bot_coach.ingest(db, json.dumps({"summary": "s",
                                     "nudge_timing": [{"step": bot.AWAIT_PIN, "hours": 3}],
                                     "nudge_variant": [{"purpose": "bot_nudge", "language": "hinglish",
                                                        "text": "Koi jaldi nahi ji, jab samay mile tab bas ek jawab bhej dijiye."}],
                                     "faq_link": [{"question": "fees kitni lagti hai apply karne ki", "faq_id": "fees"}]}))
    return {p["kind"]: p for p in learning_loop.proposals(db) if p["agent"] == "bot_coach"}


def _items(client, **params):
    r = client.get("/api/v1/agents/learning/timeline", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_every_kind_shows_on_its_agents_timeline_with_status_and_who_decided(db, client):
    lesson = _lesson(db)
    rule = _rule(db)
    coach = _coach(db)
    learning_loop.accept(db, coach["nudge_timing"]["id"], "mansi@eko.co.in")
    learning_loop.accept(db, coach["nudge_variant"]["id"], "mansi@eko.co.in")
    learning_loop.dismiss(db, coach["faq_link"]["id"], "mansi@eko.co.in")
    learning_loop.undo(db, rule["id"], "kavya@eko.co.in")

    out = _items(client)
    by_id = {i["id"]: i for i in out["items"]}
    assert out["total"] == 5 and out["in_force"] == 3
    assert by_id[lesson["id"]]["status"] == "in_force" and by_id[lesson["id"]]["family"] == "lesson"
    assert by_id[lesson["id"]]["agents"] == ["template_writer", "business_agent"]
    assert by_id[lesson["id"]]["accepted_by"] == "mansi@eko.co.in"
    assert "Kamaai ka ek naya mauka" in by_id[lesson["id"]]["change"]["after"]
    undone = by_id[rule["id"]]
    assert undone["status"] == "undone" and undone["undone_by"] == "kavya@eko.co.in" and undone["undone_at"]
    assert undone["gate"] == {"passed": 31, "total": 31} and undone["family"] == "rule"
    dismissed = by_id[coach["faq_link"]["id"]]
    assert dismissed["status"] == "dismissed" and dismissed["dismissed_by"] == "mansi@eko.co.in"
    assert dismissed["family"] == "faq" and dismissed["change"] and dismissed["usage"] is None
    assert by_id[coach["nudge_timing"]["id"]]["family"] == "timing"
    assert by_id[coach["nudge_variant"]["id"]]["proposed_by"].startswith("Bot coach")

    chips = {a["key"]: a for a in out["agents"]}
    assert chips["template_writer"]["count"] == 1 and chips["bot_nudges"]["count"] == 2
    assert chips["bot_reply_disposition"]["in_force"] == 0 and chips["bot_faq"]["count"] == 1
    only = _items(client, agent="bot_nudges")
    assert {i["family"] for i in only["items"]} == {"timing", "variant"} and only["total"] == 2


def test_the_source_correction_has_no_names_or_numbers(db, client):
    rule = _rule(db)
    item = next(i for i in _items(client)["items"] if i["id"] == rule["id"])
    text = json.dumps(item)
    assert "Ravi" not in text and "9876543210" not in text and PHONE not in text
    [src] = item["sources"]
    assert "[name]" in src["asked"] and "[number]" in src["asked"]
    assert src["wrote"] == learning_loop.reading_label("busy_busy") != "busy_busy"
    assert src["changed_to"] == learning_loop.reading_label("busy_later")
    assert src["by"] == "kavya@eko.co.in" and src["agent"] == "bot_reply_disposition"


def test_before_and_after_kpis_and_too_little_data():
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = ([(at - timedelta(days=d), "accepted", 0.0) for d in (1, 2, 3)]
            + [(at - timedelta(days=d), "edited", 0.2) for d in (4, 5, 6)]
            + [(at - timedelta(days=30), "edited", 0.9)]               # outside the window
            + [(at + timedelta(days=d), "accepted", 0.0) for d in (1, 2, 3, 4, 5)]
            + [(at + timedelta(days=6), "edited", 0.1)] + [(at + timedelta(days=7), "failed", None)])
    out = learning_timeline.impact(rows, at, at + timedelta(days=40), 14)
    assert out["before"] == {"runs": 6, "acceptance_rate": 0.5, "avg_edit_ratio": 0.1, "completion_rate": 1.0}
    assert out["after"] == {"runs": 7, "acceptance_rate": 0.8333, "avg_edit_ratio": 0.0167, "completion_rate": 0.8571}
    assert not out["too_little_data"] and out["after_days"] == 14
    assert out["delta"]["acceptance_rate"] == {"change": 0.3333, "direction": "better"}
    assert out["delta"]["avg_edit_ratio"]["direction"] == "better"
    assert out["delta"]["completion_rate"]["direction"] == "worse"
    # Undone three days in: the after window stops there, and four runs are too few.
    short = learning_timeline.impact(rows, at, at + timedelta(days=4, hours=12), 14)
    assert short["after"]["runs"] == 4 and short["too_little_data"] and short["delta"] is None
    assert short["after_days"] == 4.5


def test_impact_is_shown_per_agent_in_the_timeline(db, client):
    lesson = _lesson(db)
    accepted = datetime.now(timezone.utc) - timedelta(days=2)
    data = learning_loop._load(db)
    data["accepted"][0]["accepted_at"] = accepted.isoformat()
    learning_loop._save(db, data)
    for d in range(1, 7):
        _run(db, "template_writer", "a", final="b", at=accepted - timedelta(days=d))
    for d in range(1, 4):
        _run(db, "template_writer", "a", final="a", outcome="accepted", at=accepted + timedelta(minutes=d))
    item = next(i for i in _items(client)["items"] if i["id"] == lesson["id"])
    tw = next(x for x in item["impact"] if x["agent"] == "template_writer")
    assert tw["before"]["runs"] == 6 and tw["before"]["acceptance_rate"] == 0.0
    # The three, and the correction the lesson came from (made today): four, too few to compare.
    assert tw["after"]["runs"] == 4 and tw["too_little_data"] and tw["delta"] is None
    _run(db, "template_writer", "a", final="a", outcome="accepted", at=accepted + timedelta(hours=5))
    item = next(i for i in _items(client)["items"] if i["id"] == lesson["id"])
    tw = next(x for x in item["impact"] if x["agent"] == "template_writer")
    assert not tw["too_little_data"] and tw["after"]["acceptance_rate"] == 0.8
    assert tw["delta"]["acceptance_rate"] == {"change": 0.8, "direction": "better"}
    assert _items(client, window=1)["window"] == 1


def test_drafts_record_the_lessons_they_were_given_and_the_timeline_counts_them(db, client):
    from src.services import template_studio
    lesson = _lesson(db)
    _, _, history = template_studio.trimmed_context(db, [], [], {})
    context = template_studio.prompt_context([], [], history, None)
    chunk = next(c for c in context if c["source"] == "accepted_lesson")
    assert chunk["ref"] == lesson["id"]
    _run(db, "template_writer", "draft", context=context, at=datetime.now(timezone.utc))
    _run(db, "business_agent", "draft", context=context, at=datetime.now(timezone.utc))
    # A draft from before the ids were recorded is matched by the lesson's words.
    _run(db, "template_writer", "draft", context=[{"source": "accepted_lesson", "ref": None,
                                                   "text": lesson["lesson"], "tokens": 1}], at=datetime.now(timezone.utc))
    _run(db, "template_writer", "draft", context=[], at=datetime.now(timezone.utc))
    item = next(i for i in _items(client)["items"] if i["id"] == lesson["id"])
    assert item["usage"]["count"] == 3 and item["usage"]["unit"] == "drafts"


def test_rule_hits_are_counted_from_the_runs_record_and_older_runs_by_its_words(db, client):
    rule = _rule(db)
    said = rule["phrase"]
    # SQLite's default timestamp has whole seconds, so a run in the accept's own second would land before it.
    now = lambda: datetime.now(timezone.utc)  # noqa: E731
    _run(db, "bot_reply_disposition", "busy_later", prompt=said, subject=PHONE, at=now(),
         evaluation={"confidence": 0.95, "learning": [rule["id"]]})
    _run(db, "bot_reply_disposition", "busy_later", prompt=f"Sir {said} ji", subject=PHONE, at=now(),
         evaluation={"confidence": 0.95})
    _run(db, "bot_reply_disposition", "busy_later", prompt=said, subject=PHONE, at=now(),
         evaluation={"confidence": 0.95, "learning": []})
    _run(db, "bot_reply_disposition", "busy_later", prompt="kuch aur", subject=PHONE, at=now(),
         evaluation={"confidence": 0.95})
    usage = next(i for i in _items(client)["items"] if i["id"] == rule["id"])["usage"]
    assert usage["count"] == 2 and usage["recorded"] == 1 and usage["inferred"] == 1
    assert learning_loop.learned_rule(db, f"Sir {said}") == rule["id"]
    with learning_loop.trying([]):
        assert learning_loop.learned_rule(db, said) is None


def test_timings_and_learned_answers_are_counted_since_counting_began(db, client):
    coach = _coach(db)
    timing = learning_loop.accept(db, coach["nudge_timing"]["id"], "mansi@eko.co.in")
    learning_loop.note_use(db, timing["id"])
    learning_loop.note_use(db, timing["id"])
    db.commit()
    usage = next(i for i in _items(client)["items"] if i["id"] == timing["id"])["usage"]
    assert usage["count"] == 2 and usage["method"] == "counting" and usage["counting_since"]


def test_the_log_keeps_everything_and_pages(db, client):
    for n in range(30):
        learning_loop.dismiss(db, f"p{n}", "mansi@eko.co.in")
    state = client.get("/api/v1/agents/learning").json()
    assert len(state["log"]) == 20 and state["log_total"] == 30
    page = client.get("/api/v1/agents/learning/log", params={"offset": 20, "limit": 50}).json()
    assert page["total"] == 30 and len(page["entries"]) == 10
    assert len(learning_loop._load(db)["log"]) == 30


def test_an_undo_recorded_before_the_timeline_is_rebuilt_from_the_log(db, client):
    lesson = _lesson(db)
    data = learning_loop._load(db)
    # As the old code left it: removed from accepted, only a line in the log.
    data["accepted"] = []
    data["log"].insert(0, {"what": "undone", "id": lesson["id"], "lesson": lesson["lesson"], "by": "mansi@eko.co.in",
                           "at": datetime.now(timezone.utc).isoformat()})
    learning_loop._save(db, data)
    item = next(i for i in _items(client)["items"] if i["id"] == lesson["id"])
    assert item["status"] == "undone" and item["accepted_by"] == "mansi@eko.co.in"
    assert item["kind"] == "copy_lesson" and not item["details_missing"]


def test_everyone_signed_in_can_see_it_and_only_the_admin_decides(db):
    previous = dict(app.dependency_overrides)
    try:
        lesson_run = _run(db, "template_writer", "Pakki kamaai ka mauka!", final="Kamaai ka ek naya mauka!")
        assert lesson_run
        member = _client(db, role="member")
        assert member.get("/api/v1/agents/learning/timeline").status_code == 200
        assert member.get("/api/v1/agents/learning/log").status_code == 200
        pid = learning_loop.proposals(db)[0]["id"]
        assert member.post(f"/api/v1/agents/learning/{pid}/accept").status_code == 403
        assert member.post(f"/api/v1/agents/learning/{pid}/dismiss").status_code == 403
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_empty_timeline(db, client):
    out = _items(client)
    assert out["total"] == 0 and out["items"] == [] and len(out["agents"]) == 6
