"""Chat with DISHA (23 Dec 2026): the project index, the instant answers, the Claude queue and the
one change it may make (an agent switch, admins only)."""
import json
import os
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base, get_db
from src.main import app
from src.models import AppSetting, User
from src.models.chat import ChatQuestion
from src.services import agent_controls, audit, claude_budget
from src.services import disha_chat as dc
from src.services import disha_chat_index as dci
from src.services import template_workers as tw

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)
ADMIN = SimpleNamespace(role="admin", user_id="u-admin", email="admin.test@eko.co.in", full_name="Test Admin")


@pytest.fixture()
def db(monkeypatch):
    s = Session()
    s.query(ChatQuestion).delete()
    s.query(AppSetting).delete()
    s.commit()
    monkeypatch.delenv("CHAT_CLAUDE_MAX_PER_DAY", raising=False)
    monkeypatch.delenv("CHAT_CLAUDE_ENABLED", raising=False)
    yield s
    s.close()


@pytest.fixture()
def client(db):
    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _db
    from src.services import auth_service
    yield TestClient(app, cookies={auth_service.COOKIE_NAME: "signed-in"})
    app.dependency_overrides.pop(get_db, None)


def _as(monkeypatch, role):
    import src.services.auth_service as auth_service
    user = User(user_id=uuid.uuid4().hex, email=f"{role}.test@eko.co.in", full_name=f"{role} person",
                password_hash="!", role=role, status="APPROVED")
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: user)
    return user


def _bridge_alive(db):
    dc._put_setting(db, dc.BRIDGE_KEY, dc._now().isoformat())


# --- The index ------------------------------------------------------------------------------

def test_the_index_holds_every_table_agent_worker_and_route():
    idx = dci.get()
    assert {t["name"] for t in idx["tables"]} == set(Base.metadata.tables)
    assert idx["counts"]["tables"] == len(Base.metadata.tables)
    assert [s["key"] for s in idx["agents"]["switches"]] == list(agent_controls.AGENTS)
    assert [c["key"] for c in idx["agents"]["context"]] == list(agent_controls.CONTEXT)
    assert [w["key"] for w in idx["agents"]["workers"]] == [w.value for w in tw.WorkerType]
    assert idx["counts"]["workers"] == len(tw.WorkerType)
    # Every route the API documents is in the index (and the hidden ones besides, e.g. /onboard).
    ops = {(m.upper(), p) for p, v in app.openapi()["paths"].items() for m in v}
    ours = {(m, r["path"]) for r in idx["routes"] for m in r["methods"]}
    assert ops <= ours and ("POST", "/api/v1/chat/ask") in ours
    root = os.path.dirname(dci.SRC)
    assert all(os.path.exists(os.path.join(root, r["file"])) for r in idx["routes"])
    # Every file under src/ has its module, and every module of the map is there.
    assert all(f["module"] for f in idx["files"] if f["path"] != "src/__init__.py")
    assert [m["name"] for m in idx["modules"]] == list(__import__("src.architecture.modules", fromlist=["x"]).MODULES)


def test_workers_parents_are_read_from_the_allowlist_in_execute():
    idx = dci.get()
    workers = {w["key"]: w["parents"] for w in idx["agents"]["workers"]}
    assert workers["content_generation"] == ["business_agent", "template_writer"]
    assert workers["business_context_preparation"] == ["business_agent"]
    assert workers["inbound_message_execution"] == ["reply_reader"]
    parents = {p["key"]: p for p in idx["agents"]["parents"]}
    assert len(parents) == 15 and all(workers[w] for w in workers)   # 11 + the four daily agents (24 Dec 2026)
    # Each parent maps to its on/off switch where there is one.
    assert parents["reply_reader"]["switch"] == "bot_reply_disposition"
    assert parents["nudges"]["switch"] == "bot_nudges"
    assert parents["campaign_sender"]["switch"] == "campaign_sending"
    assert parents["discovery_autopilot"]["switch"] is None


def test_the_website_snapshot_matches_the_frontend_and_docs():
    # Refresh with: python -m src.services.disha_chat_index --write-static
    assert dci.build_static() == dci.load_static()
    tabs = {t["id"]: t for t in dci.load_static()["tabs"]}
    assert tabs["whatsapp-inbox"]["label"] == "Inbox" and tabs["agent-quality"]["view"] == "AgentQualityView"


# --- Instant answers ------------------------------------------------------------------------

def test_her_questions_get_instant_answers_in_her_language(db):
    idx = dci.get()
    c = dc.instant(db, "Kitne agents hain?", ADMIN)
    assert c["intent"] == "agents" and f"**{len(agent_controls.AGENTS)} agents**" in c["text"] and "hain" in c["text"]
    assert len(c["table"]["rows"]) == len(agent_controls.AGENTS)

    c = dc.instant(db, "Leads kaunsi table mein hain?", ADMIN)
    assert c["intent"] == "which_table" and c["items"][0]["title"] == "qualified_leads"
    assert "lead_journeys" in [i["title"] for i in c["items"]]

    c = dc.instant(db, "Worker agents dikhao", ADMIN)
    assert c["intent"] == "workers" and f"{len(tw.WorkerType)} worker types" in c["text"]

    c = dc.instant(db, "Kitni tables hain DB mein?", ADMIN)
    assert c["intent"] == "count_tables" and f"{idx['counts']['tables']} tables" in c["text"]

    c = dc.instant(db, "how many tables are there?", ADMIN)
    assert c["text"].startswith("The database has")

    c = dc.instant(db, "कितने एजेंट हैं?", ADMIN)
    assert c["intent"] == "agents" and "एजेंट" in c["text"]

    c = dc.instant(db, "which table holds whatsapp messages", ADMIN)
    assert c["items"][0]["title"] == "whatsapp_messages"

    c = dc.instant(db, "Growth plan kahan hai?", ADMIN)   # names the tab too, not only the screen
    assert c["intent"] == "howto" and any(l["tab"] == "whatsapp-insights" for l in c["links"])
    assert "**Plan** tab" in c["text"] and c["lang"] == "hinglish"

    c = dc.instant(db, "what does the reply reader do", ADMIN)
    assert c["intent"] == "agent" and "Reply Reader" in c["text"]

    c = dc.instant(db, "Template Writer ke workers", ADMIN)
    assert c["intent"] == "workers" and len(c["table"]["rows"]) == 4

    c = dc.instant(db, "kitne api routes hain", ADMIN)
    assert f"{idx['counts']['routes']} routes" in c["text"]

    c = dc.instant(db, "inbox kholo", ADMIN)
    assert c["intent"] == "open" and c["links"][0]["tab"] == "whatsapp-inbox"


@pytest.mark.parametrize("question, intent, check", [
    # Chrome's hi-IN voice writes English words in Devanagari, often with a danda at the end.
    ("कितने एजेंट्स हैं", "agents", lambda c: len(c["agents"]) == len(agent_controls.AGENTS)),
    ("टेम्पलेट राइटर बंद करो।", "switch", lambda c: c["action"]["key"] == "template_writer" and c["action"]["to"] is False),
    ("इनबॉक्स खोलो", "open", lambda c: c["links"][0]["tab"] == "whatsapp-inbox"),
    ("वर्कर एजेंट्स दिखाओ", "workers", lambda c: c["groups"] and c["stat"]["value"] == len(tw.WorkerType)),
    ("कितनी टेबल्स हैं", "count_tables", lambda c: c["stat"]["value"] == dci.get()["counts"]["tables"]),
    ("टेम्पलेट राइटर चालू करो", "switch_noop", lambda c: "Template Writer" in c["text"]),
    ("रिमाइंडर बॉट क्या करता है", "agent", lambda c: c["agent"]["key"] == "bot_nudges"),
    ("डिस्पोज़िशन कहाँ है", "screen", lambda c: c["screen"]["id"] == "dispositions"),
    # en-IN phrasing
    ("switch off template writer", "switch", lambda c: c["action"]["key"] == "template_writer"),
    ("open the inbox", "open", lambda c: c["links"][0]["tab"] == "whatsapp-inbox"),
])
def test_voice_transcripts_are_understood(db, question, intent, check):
    c = dc.instant(db, question, ADMIN)
    assert c is not None and c["intent"] == intent and check(c), (question, c and c["intent"])


def test_devanagari_is_read_with_or_without_the_nukta():
    assert dc.words("फ़ाइलें कितनी हैं") == dc.words("फाइलें कितनी हैं") == ["files", "kitni", "hain"]
    assert dc.words("एजेन्ट्स।") == ["agents"]


@pytest.mark.parametrize("question, intent, check", [
    ("dispositions kahan dekhein", "screen", lambda c: c["screen"]["id"] == "dispositions"),
    ("agent quality kya hai", "screen", lambda c: c["links"][0]["tab"] == "agent-quality"),
    ("inbox kya hai", "screen", lambda c: c["screen"]["id"] == "whatsapp-inbox" and c["screen"]["about"]),
    ("leads kahan dikhte hain", "screen", lambda c: c["screen"]["id"] == "applications"),
    ("business data kahan hai", "screen", lambda c: c["screen"]["id"] == "businesses"),
    ("how do I see campaign insights", "screen", lambda c: c["screen"]["id"] == "whatsapp-insights"),
    ("kaunse agents band hain", "agents", lambda c: all(a["on"] is False for a in c["agents"])),
    ("konse agents chalu hain", "agents", lambda c: all(a["on"] for a in c["agents"])),
    ("how to create a template", "howto", lambda c: c["links"][0]["tab"] == "whatsapp-studio"),
    ("who are you", "self", lambda c: c["suggestions"] and "acquisition assistant" in c["text"]),
    ("chat with disha kya hai", "help", lambda c: True),
    ("send_message function kahan hai", "search", lambda c: c["items"][0]["title"].endswith(".send_message()")),
    ("qualified_leads table", "search", lambda c: c["items"][0]["title"] == "qualified_leads"),
])
def test_common_questions_stay_instant(db, question, intent, check):
    c = dc.instant(db, question, ADMIN)
    assert c is not None and c["intent"] == intent and check(c), (question, c and c["intent"])


def test_the_four_daily_agents_are_counted_with_their_workers(db):
    # Release 24 Dec 2026: the chat index must know the Agent Desk's agents and their workers.
    c = dc.instant(db, "Kitne agents hain?", ADMIN)
    keys = {a["key"]: a for a in c["agents"]}
    for k in ("lead_priority", "dropoff_rescuer", "campaign_planner", "daily_brief"):
        assert k in keys and keys[k]["workers"], k
    assert c["stat"]["value"] == len(agent_controls.AGENTS)
    workers = {w["key"]: w["parents"] for w in dci.get()["agents"]["workers"]}
    assert workers["lead_priority_ranking"] == ["lead_priority"] and workers["daily_brief_compilation"] == ["daily_brief"]
    assert workers["dropoff_stuck_detection"] == ["dropoff_rescuer"] and workers["campaign_planning"] == ["campaign_planner"]


def test_cards_carry_the_shapes_the_chat_draws(db):
    c = dc.instant(db, "Kitne agents hain?", ADMIN)
    a = c["agents"][0]
    assert set(a) >= {"key", "label", "on", "workers", "does"} and c["stat"]["on"] + c["stat"]["off"] == c["stat"]["value"]
    assert c["table"]["rows"]                       # the older fields stay
    c = dc.instant(db, "what does the reply reader do", ADMIN)
    assert c["agent"]["label"] == "Reply Reader" and c["agent"]["on_means"] and c["action"]["kind"] == "agent"
    c = dc.instant(db, "Worker agents dikhao", ADMIN)
    assert sum(len(g["workers"]) for g in c["groups"]) == len(c["table"]["rows"])
    c = dc.instant(db, "kitne api routes hain", ADMIN)
    assert c["stat"]["label"] == "API routes"


def test_writes_are_sent_to_their_own_screen(db):
    c = dc.instant(db, "campaign kaise bhejein", ADMIN)
    assert c["intent"] == "howto" and c["links"][0]["tab"] == "whatsapp-campaign" and c["action"] is None
    c = dc.instant(db, "send campaign to Gujarat", ADMIN)
    assert c["intent"] == "howto" and "Not done from the chat" in c["text"]


def test_instant_answers_are_quick(db):
    dc.instant(db, "Kitne agents hain?", ADMIN)   # the index and the search table are built once
    questions = ["Kitne agents hain?", "Leads kaunsi table mein hain?", "Template Writer band karo", "Worker agents dikhao",
                 "Kitni tables hain DB mein?", "Growth plan kahan hai?", "what does the reply reader do",
                 "which table holds whatsapp messages", "inbox kholo", "kitne api routes hain"]
    for q in questions:
        started = time.perf_counter()
        assert dc.instant(db, q, ADMIN) is not None, q
        assert (time.perf_counter() - started) * 1000 < 300, q


# --- Switching an agent -----------------------------------------------------------------------

def test_band_karo_asks_first_then_switches_for_an_admin(client, db):
    r = client.post("/api/v1/chat/ask", json={"question": "Template Writer band karo"})
    card = r.json()
    assert r.status_code == 200 and card["intent"] == "switch"
    a = card["action"]
    assert a["key"] == "template_writer" and a["current"] is True and a["to"] is False and a["allowed"] is True
    assert agent_controls.is_on(db, "template_writer")      # nothing changes until confirmed

    r = client.post("/api/v1/chat/confirm", json={"kind": "agent", "key": "template_writer", "on": False})
    assert r.status_code == 200 and r.json()["on"] is False
    db.expire_all()
    assert not agent_controls.is_on(db, "template_writer")
    assert agent_controls.state(db)["history"][0]["what"] == "Template Writer"
    assert audit.label("POST", "/api/v1/chat/confirm") == "Switched an agent control from Chat with DISHA"
    assert audit.wanted("POST", "/api/v1/chat/confirm") and not audit.wanted("POST", "/api/v1/chat/ask")

    again = client.post("/api/v1/chat/ask", json={"question": "Template Writer band karo"}).json()
    assert again["intent"] == "switch_noop"
    client.post("/api/v1/chat/confirm", json={"kind": "agent", "key": "template_writer", "on": True})


def test_ambiguous_name_asks_which(db):
    c = dc.instant(db, "template band karo", ADMIN)
    assert c["intent"] == "clarify" and "Template Writer band karo" in c["suggestions"]


@pytest.mark.parametrize("role,status", [("member", 403), ("demo", 403), ("manager", 403), ("operator", 403)])
def test_only_an_admin_may_switch_from_the_chat(client, db, monkeypatch, role, status):
    _as(monkeypatch, role)
    asked = client.post("/api/v1/chat/ask", json={"question": "Reminder Bot band karo"})
    assert asked.status_code == 200 and asked.json()["action"]["allowed"] is False
    r = client.post("/api/v1/chat/confirm", json={"kind": "agent", "key": "bot_nudges", "on": False})
    assert r.status_code == status
    db.expire_all()
    assert agent_controls.is_on(db, "bot_nudges")


def test_unknown_switch_is_refused(client):
    assert client.post("/api/v1/chat/confirm", json={"kind": "agent", "key": "nope", "on": False}).status_code == 404
    assert client.post("/api/v1/chat/confirm", json={"kind": "campaign", "key": "x", "on": False}).status_code == 422


# --- Claude ---------------------------------------------------------------------------------

def _claude_json(answer: dict, tokens=(1800, 120)) -> str:
    return json.dumps({"result": json.dumps(answer), "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
                       "total_cost_usd": 0.002, "duration_ms": 2100})


OPEN_Q = "Why does the scraping autopilot pause at night and how does it pick the next batch?"


def test_redaction_takes_out_emails_numbers_ids_and_team_names():
    t = dc.redact("Ask kavya.s@eko.co.in or call +91 98765 43210, PAN ABCDE1234F, Kavya Sharma knows", ["Kavya Sharma"])
    assert "@" not in t and "98765" not in t and "ABCDE1234F" not in t and "Kavya" not in t and "Sharma" not in t


def test_a_question_goes_to_claude_through_the_bridge_and_is_cached(client, db):
    assert dc.instant(db, OPEN_Q, ADMIN) is None
    _bridge_alive(db)
    r = client.post("/api/v1/chat/ask", json={"question": OPEN_Q + " Mail me at someone@eko.co.in"}).json()
    qid = r["pending"]
    assert r["tier"] == "claude" and r["text"] == "Claude is thinking…"
    assert 0 < r["context_tokens"] <= 3_500
    assert client.get(f"/api/v1/chat/questions/{qid}").json()["status"] == "waiting"

    out = dc.pending(db)
    assert [q["id"] for q in out] == [qid]
    prompt = out[0]["prompt"]
    assert "someone@eko.co.in" not in prompt and "[email]" in prompt and "Facts:" in prompt
    assert len(prompt) <= dc.MAX_CONTEXT_CHARS + 2_500
    assert dc.pending(db) == []                        # being asked: not handed out twice

    res = dc.ingest(db, qid, _claude_json({"answer": "It waits for the network and takes the next district first. Call 9876543210.",
                                            "action": {"kind": "open", "tab": "dashboard"}}))
    assert res["ok"]
    got = client.get(f"/api/v1/chat/questions/{qid}").json()
    assert got["status"] == "answered" and got["card"]["tier"] == "claude"
    assert "9876543210" not in got["card"]["text"] and got["card"]["links"][0]["tab"] == "dashboard"
    # Claude's answer that opens a screen is marked to open it, as an instant "open" answer is.
    assert got["card"]["intent"] == "open"
    db.expire_all()
    assert db.query(ChatQuestion).get(qid).prompt is None
    assert claude_budget.summary(db)["today_ist"]["by_kind"].get("chat") == 1

    # The same question again costs nothing.
    again = client.post("/api/v1/chat/ask", json={"question": OPEN_Q + " Mail me at someone@eko.co.in"}).json()
    assert again.get("cached") is True and "pending" not in again
    assert again["intent"] == "open" and again["links"][0]["tab"] == "dashboard"
    assert db.query(ChatQuestion).count() == 1



def test_the_bridge_waits_in_one_process_for_a_question(client, db):
    import time as _t
    _bridge_alive(db)
    started = _t.monotonic()
    assert dc.wait_pending(db, 0.3, step=0.05) == []          # nobody asked: waits, then nothing
    assert _t.monotonic() - started >= 0.25
    assert dc.bridge_alive(db)                                   # waiting still counts as a heartbeat
    qid = client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()["pending"]
    started = _t.monotonic()
    assert [q["id"] for q in dc.wait_pending(db, 5, step=0.05)] == [qid]
    assert _t.monotonic() - started < 2                          # handed out at once, not after the wait

def test_claude_may_only_propose_an_allowed_switch(db):
    ok = dc.validate({"answer": "Turning it off.", "action": {"kind": "agent", "key": "bot_coach", "on": False}})
    assert ok["action"] == {"kind": "agent", "key": "bot_coach", "on": False}
    for bad in ({"kind": "agent", "key": "rm -rf", "on": False}, {"kind": "agent", "key": "bot_coach", "on": "no"},
                {"kind": "send_campaign", "key": "x"}, {"kind": "open", "tab": "nowhere"}):
        assert dc.validate({"answer": "x", "action": bad})["action"] is None
    with pytest.raises(ValueError):
        dc.validate({"answer": "  "})
    assert "[email]" in dc.validate({"answer": "write to a@b.co"})["answer"]


def test_a_failed_claude_call_leaves_a_polite_note(client, db):
    _bridge_alive(db)
    qid = client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()["pending"]
    dc.pending(db)
    assert dc.ingest(db, qid, json.dumps({"is_error": True, "result": ""}))["ok"] is False
    got = client.get(f"/api/v1/chat/questions/{qid}").json()
    assert got["status"] == "failed" and got["card"]["intent"] == "claude_failed"


def test_someone_elses_question_is_not_shown(client, db, monkeypatch):
    _bridge_alive(db)
    qid = client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()["pending"]
    _as(monkeypatch, "manager")
    assert client.get(f"/api/v1/chat/questions/{qid}").status_code == 404


def test_used_up_budget_keeps_instant_answers(client, db, monkeypatch):
    _bridge_alive(db)
    monkeypatch.setenv("CHAT_CLAUDE_MAX_PER_DAY", "0")
    r = client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()
    assert r["intent"] == "no_claude" and "budget" in r["text"] and "pending" not in r
    assert r["items"]                                   # the closest index entries instead
    assert client.post("/api/v1/chat/ask", json={"question": "Kitne agents hain?"}).json()["intent"] == "agents"


def test_no_bridge_no_claude(client, db):
    r = client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()
    assert r["intent"] == "no_claude" and "bridge" in r["text"] and r["claude"]["bridge_alive"] is False


def test_claude_switched_off_and_demo_never_queue(client, db, monkeypatch):
    _bridge_alive(db)
    agent_controls.set_agent(db, "disha_chat_claude", False, "t")
    assert client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()["intent"] == "no_claude"
    agent_controls.set_agent(db, "disha_chat_claude", True, "t")
    _as(monkeypatch, "demo")
    assert client.post("/api/v1/chat/ask", json={"question": OPEN_Q}).json()["intent"] == "no_claude"
    assert db.query(ChatQuestion).count() == 0


def test_a_member_may_ask_and_read_the_summary(client, db, monkeypatch):
    _as(monkeypatch, "member")
    assert client.post("/api/v1/chat/ask", json={"question": "Kitni tables hain?"}).status_code == 200
    s = client.get("/api/v1/chat/summary").json()
    assert s["can_switch"] is False and s["counts"]["agents"] == len(agent_controls.AGENTS)


def test_an_unanswered_question_gives_up_when_the_bridge_stops(db):
    from datetime import timedelta
    row = ChatQuestion(id="old1", user_id="u", status="waiting", lang="en", question="q", prompt="p", cache_key="k",
                       created_at=dc._now() - timedelta(minutes=5), updated_at=dc._now() - timedelta(minutes=5))
    done = ChatQuestion(id="old2", user_id="u", status="answered", lang="en", question="q", cache_key="k",
                        answer={"answer": "a"}, created_at=dc._now() - timedelta(hours=1),
                        updated_at=dc._now() - timedelta(hours=1))
    db.add_all([row, done])
    db.commit()
    dc._tidy(db)
    db.expire_all()
    assert db.query(ChatQuestion).get("old1").status == "failed"
    assert db.query(ChatQuestion).get("old2") is None
