"""Chat with DISHA learns from feedback, and answers what the WhatsApp campaigns cost (2 Jan 2027)."""
import json
import uuid
from datetime import timedelta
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
from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate
from src.services import agent_controls, pricing
from src.services import disha_chat as dc
from src.services import disha_chat_feedback as fb
from src.services import disha_chat_live as dcl

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)
ADMIN = SimpleNamespace(role="admin", user_id="u-admin", email="admin.test@eko.co.in", full_name="Test Admin")
MEMBER = SimpleNamespace(role="member", user_id="u-member", email="member.test@eko.co.in", full_name="Test Member")
DEMO = SimpleNamespace(role="demo", user_id="u-demo", email="demo.test@eko.co.in", full_name="Demo")


@pytest.fixture()
def db(monkeypatch):
    s = Session()
    s.query(ChatQuestion).delete()
    s.query(AppSetting).delete()
    s.query(WhatsAppCampaignRecipient).delete()
    s.query(WhatsAppCampaign).delete()
    s.query(WhatsAppTemplate).delete()
    s.query(User).delete()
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


def _claude_on(db):
    dc._put_setting(db, dc.BRIDGE_KEY, dc._now().isoformat())
    agent_controls.set_agent(db, dc.AGENT, True, "test")


def _campaign(db, name, sent, *, category=None, days_ago=0):
    tid = None
    if category:
        tid = uuid.uuid4().hex[:16]
        db.add(WhatsAppTemplate(template_id=tid, name=f"t-{tid}", body="Hello", category=category))
    c = WhatsAppCampaign(campaign_id=uuid.uuid4().hex[:16], name=name, template_id=tid, data_source_type="scraped",
                         status="COMPLETED", total_contacts=sent, successful_count=sent,
                         created_at=dc._now() - timedelta(days=days_ago))
    db.add(c)
    db.commit()
    return c


# --- What the WhatsApp campaigns cost -------------------------------------------------------

SPEND_QUESTIONS = [
    "how much money have we spent on WhatsApp campaigns so far",
    "kitna amount spend hua WhatsApp campaigns me",
    "kitna paisa spend hua WhatsApp campaigns me",
    "abhi tak campaign pe kitna kharcha",
    "paisa kitna laga campaign me",
    "WhatsApp ka bill kitna",
    "total spend",
    "what have the campaigns cost us",
    "व्हाट्सएप कैंपेन पर अब तक कितना खर्चा हुआ",
    "how much did we spend this month on whatsapp",
    "messages par kitna kharcha hua",
]
SETUP_QUESTIONS = [
    "ESAF ka kitna amount lagta hai",
    "SBI kiosk ka kharcha kitna",
    "kiosk kholne me kitna paisa lagta hai",
    "HDFC kiosk ka cost kya hai",
    "what is the investment for an SBI CSP",
]


@pytest.mark.parametrize("q", SPEND_QUESTIONS)
def test_money_beside_campaigns_asks_what_the_campaigns_cost(db, q):
    card = dc.instant(db, q, ADMIN)
    assert card is not None and card["intent"] == "live_whatsapp_spend", (q, card and card.get("intent"))


@pytest.mark.parametrize("q", SETUP_QUESTIONS)
def test_money_beside_the_kiosk_still_asks_the_set_up_cost(db, q):
    card = dc.instant(db, q, ADMIN)
    assert card is None or card["intent"] != "live_whatsapp_spend", q


def test_the_spend_uses_the_campaign_history_estimate(db):
    _campaign(db, "Gujarat wave", 1000)                       # no template: marketing
    _campaign(db, "Reminder", 200, category="UTILITY", days_ago=10)
    _campaign(db, "Old wave", 500, days_ago=60)
    card = dc.instant(db, "abhi tak WhatsApp campaigns par kitna amount spend hua", ADMIN)
    expected = [pricing.estimate("MARKETING", 1000), pricing.estimate("UTILITY", 200), pricing.estimate("MARKETING", 500)]
    total = round(sum(e["total"] for e in expected), 2)
    assert card["intent"] == "live_whatsapp_spend"
    assert dcl._rupees(total) in card["text"]
    assert "GST" in card["text"] and "Meta" in card["text"] and "invoice" in card["text"]
    assert "Gujarat wave" in card["text"]                      # the costliest campaign is named
    rows = {r[0]: r for r in card["table"]["rows"]}
    assert rows["All time"][2] == 1700
    assert rows["Last 30 days"][1] == dcl._rupees(round(expected[0]["total"] + expected[1]["total"], 2))
    assert rows["Today (IST)"][3] == 1
    # "this week" asks for the last 7 days only.
    week = dc.instant(db, "how much did we spend on whatsapp campaigns this week", ADMIN)
    assert week["stat"]["value"] == round(expected[0]["total"]) and week["stat"]["prefix"] == "₹"


def test_spend_needs_the_campaign_screen(db):
    limited = SimpleNamespace(role="member", user_id="u-l", email="l@x", full_name="L", allowed_tabs=["dashboard"])
    card = dc.instant(db, "WhatsApp campaigns par kitna kharcha hua", limited)
    assert card["intent"] == "live_whatsapp_spend" and card["live"].get("hidden")


def test_the_prompt_carries_the_spend_as_numbers_only(db):
    _campaign(db, "Secret label", 100)
    line = dcl.prompt_summary(db, ADMIN)
    assert "WhatsApp campaign spend" in line and "Secret label" not in line


def test_i_am_asking_about_the_amount_follows_the_campaign_question(db):
    prev = "Q: WhatsApp campaigns me abhi tak kitna hua\nA: 3 campaigns in all."
    card = dc.ask(db, ADMIN, "I am asking about the amount", prev)
    assert card["intent"] == "live_whatsapp_spend"
    card = dc.ask(db, ADMIN, "amount batao", prev)
    assert card["intent"] == "live_whatsapp_spend"
    # After a kiosk question the same words are not about the campaigns.
    card = dc.ask(db, ADMIN, "I am asking about the amount", "Q: SBI kiosk kaise milega\nA: Apply on kiosk.eko.in.")
    assert card.get("intent") != "live_whatsapp_spend"
    # With nothing before, it is not guessed.
    assert (dc.instant(db, "I am asking about the amount", ADMIN) or {}).get("intent") != "live_whatsapp_spend"


# --- Feedback typed in the chat -------------------------------------------------------------

PREV = "Q: ESAF registration kitni hai\nA: ESAF registration ₹1,999 hai."


@pytest.mark.parametrize("text,vote", [
    ("galat hai", "down"), ("ye sahi nahi hai", "down"), ("wrong answer", "down"), ("ये गलत है", "down"),
    ("aise bolo: ESAF registration ₹2,100 hai", "down"), ("you should say ₹2,100", "down"),
    ("bolna chahiye tha ki ₹2,100 hai", "down"), ("ulta jawab de rahi ho", "down"),
    ("sahi hai", "up"), ("perfect", "up"), ("bilkul sahi", "up"),
])
def test_feedback_is_detected_after_an_answer(text, vote):
    assert fb.detect(text, PREV) == vote


@pytest.mark.parametrize("text", ["galat kyun hai?", "how many leads today", "ESAF kya hai", "kya ye wrong number hai?"])
def test_questions_are_not_feedback(text):
    assert fb.detect(text, PREV) is None


def test_without_an_answer_before_only_the_marker_counts():
    assert fb.detect("galat hai", None) is None
    assert fb.detect("feedback: HDFC ka naam sahi bolo", None) == "down"


def test_typed_feedback_is_kept_redacted_and_acknowledged_warmly(db):
    db.add(User(user_id="u1", email="x@eko.co.in", full_name="Priyanka Sharma", password_hash="!", role="member",
                status="APPROVED"))
    db.commit()
    card = dc.ask(db, MEMBER, "galat hai, Priyanka ne bola 9876543210 pe call karo, mail a.b@eko.co.in", PREV)
    assert card["intent"] == "feedback" and card["feedback"]["saved"]
    assert "seekhungi" in card["text"]                       # feminine Hinglish
    item = fb._load(db)[-1]
    assert item["status"] == "pending" and item["role"] == "member" and item["vote"] == "down"
    assert item["question"] == "ESAF registration kitni hai" and "1,999" in item["answer"]
    for secret in ("9876543210", "a.b@eko.co.in", "Priyanka", "Sharma"):
        assert secret not in json.dumps(item, ensure_ascii=False)
    assert "full_name" not in item and "email" not in item


def test_hindi_feedback_gets_a_feminine_hindi_thank_you(db):
    card = dc.ask(db, MEMBER, "ये गलत है", PREV)
    assert "सीखूँगी" in card["text"]


def test_demo_saves_no_feedback(db):
    card = dc.ask(db, DEMO, "galat hai", PREV)
    assert card["intent"] == "feedback" and not card["feedback"]["saved"]
    assert fb._load(db) == []
    assert fb.record(db, DEMO, question="q", answer="a", vote="down")["demo"]


# --- Learning through the bridge ------------------------------------------------------------

def _claude(obj):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(obj, ensure_ascii=False),
                       "usage": {"input_tokens": 10, "output_tokens": 10}})


GOOD = {"is_feedback": True, "lesson": "ESAF's registration is ₹2,100, not ₹1,999.",
        "answer": "ESAF Banking Agent ka registration ₹2,100 hai, sabke liye zaroori. Micro ATM optional hai: ₹1,300 + GST.",
        "keys": ["esaf registration fee", "esaf ka registration kitna"], "live": False}


def _learn(db, obj=GOOD, q="ESAF registration kitni hai", lang="hinglish"):
    fb.record(db, MEMBER, question=q, answer="ESAF registration ₹1,999 hai.", vote="down", text="galat hai", lang=lang)
    _claude_on(db)
    out = dc.pending(db)
    job = next(j for j in out if j["id"].startswith("fb-"))
    assert "House rules" in job["prompt"] and "₹2,100" in job["prompt"]
    return dc.ingest(db, job["id"], _claude(obj)), job


def test_feedback_waits_while_the_bridge_is_off(db):
    agent_controls.set_agent(db, dc.AGENT, False, "test")
    fb.record(db, MEMBER, question="q one", answer="a", vote="down", text="wrong")
    assert dc.pending(db) == []                               # Claude off: nothing handed out
    assert fb._load(db)[-1]["status"] == "pending"


def test_a_lesson_is_learned_used_instantly_and_in_claudes_facts(db):
    res, _ = _learn(db)
    assert res["status"] == "learned"
    item = fb._load(db)[-1]
    assert item["lesson"]["answer"].startswith("ESAF Banking Agent ka registration ₹2,100")
    # The same question asked again after learning: the new answer is kept beside the old one.
    assert item["after"]["uses_lesson"] and "₹2,100" in item["after"]["answer"]
    card = dc.instant(db, "ESAF registration kitni hai", MEMBER)
    assert card["intent"] == "lesson" and "₹2,100" in card["text"]
    card = dc.instant(db, "esaf ka registration kitna", MEMBER)          # a key phrase
    assert card["intent"] == "lesson"
    prompt, _ = dc.build_prompt(db, "ESAF ki registration fee kya hai", "hinglish", MEMBER)
    assert "[Lesson from feedback]" in prompt


@pytest.mark.parametrize("bad,why", [
    ("ESAF registration optional hai, ₹2,100 dene ki zaroorat nahi.", "optional"),
    ("ESAF registration sirf ₹1,999 hai.", "wrong ESAF amount"),
    ("ESAF agent ko ₹15,000 monthly commission milta hai.", "commission"),
    ("Ye zero investment business hai.", "zero investment"),
    ("SBI kiosk RBI approved aur guaranteed income hai.", "RBI"),
    ("Micro ATM lena mandatory hai.", "Micro ATM is required"),
    ("I am DISHA, your growth assistant.", "growth assistant"),
])
def test_a_lesson_that_breaks_a_house_rule_is_rejected_and_never_used(db, bad, why):
    res, _ = _learn(db, {**GOOD, "answer": bad})
    assert res["status"] == "rejected"
    item = fb._load(db)[-1]
    assert any(why.lower() in w.lower() for w in item["rejected_why"]), item["rejected_why"]
    card = dc.instant(db, "ESAF registration kitni hai", MEMBER)
    assert not card or card.get("intent") != "lesson"


def test_masculine_hindi_is_put_right_before_the_lesson_is_kept(db):
    assert fb.rule_problems("मैं आपकी मदद कर सकता हूँ।")
    res, _ = _learn(db, {**GOOD, "answer": "मैं आपकी मदद कर सकता हूँ। ESAF का रजिस्ट्रेशन ₹2,100 है।"}, lang="hi")
    assert res["status"] == "learned" and "सकती हूँ" in fb._load(db)[-1]["lesson"]["answer"]


def test_the_house_rules_pass_a_correct_answer():
    assert fb.rule_problems(GOOD["answer"]) == []
    assert fb.rule_problems("Micro ATM optional hai: ₹1,300 + GST, sirf lene walon ke liye.") == []
    assert fb.rule_problems("मैं आपकी मदद कर सकती हूँ।") == []


def test_not_feedback_is_noted_and_a_failed_reply_goes_back_to_pending(db):
    res, job = _learn(db, {"is_feedback": False, "lesson": "", "answer": "", "keys": [], "live": False})
    assert res["status"] == "noted"
    fb.record(db, MEMBER, question="another thing", answer="x", vote="down", text="wrong")
    out = dc.pending(db)
    job = next(j for j in out if j["id"].startswith("fb-"))
    res = dc.ingest(db, job["id"], "not json at all")
    assert not res["ok"] and fb._load(db)[-1]["status"] == "pending"


def test_a_lesson_never_sent_back_is_retried_then_failed(db, monkeypatch):
    fb.record(db, MEMBER, question="q", answer="a", vote="down", text="wrong")
    items = fb._load(db)
    items[-1].update(status="learning", attempts=fb.MAX_ATTEMPTS, asked_at=(dc._now() - timedelta(minutes=10)).isoformat())
    fb._save(db, items)
    assert fb.for_bridge(db, 1) == []
    assert fb._load(db)[-1]["status"] == "failed"


def test_negative_feedback_on_a_learned_question_counts_as_a_repeat(db):
    _learn(db)
    lesson_id = fb._load(db)[-1]["id"]
    out = fb.record(db, MEMBER, question="ESAF registration kitni hai?", answer="...", vote="down", text="phir galat")
    assert out["repeat_of"] == lesson_id
    view = fb.view(db, MEMBER)
    assert view["stats"]["repeats"] == 1 and view["stats"]["fixed_rate"] == 0
    # A thumbs up on the same question confirms it instead.
    fb.record(db, MEMBER, question="ESAF registration kitni hai", answer="...", vote="up")
    assert next(i for i in fb._load(db) if i["id"] == lesson_id)["confirmed"] == 1


def test_a_lesson_only_answers_its_own_language(db):
    _learn(db)
    card = dc.instant(db, "ESAF registration kitni hai", MEMBER)
    assert card["intent"] == "lesson"
    card = dc.instant(db, "what is the ESAF registration", MEMBER)
    assert not card or card.get("intent") != "lesson"


# --- The API --------------------------------------------------------------------------------

def test_thumbs_and_lessons_endpoints(client, db, monkeypatch):
    _as(monkeypatch, "member")
    r = client.post("/api/v1/chat/feedback", json={"vote": "down", "question": "HDFC kya hai", "answer": "Banking Touch Point",
                                                   "text": "naam galat hai", "lang": "hinglish"})
    assert r.status_code == 200 and r.json()["saved"] and "seekhungi" in r.json()["message"]
    r = client.post("/api/v1/chat/feedback", json={"vote": "up", "question": "leads today", "answer": "3"})
    assert r.status_code == 200
    view = client.get("/api/v1/chat/lessons").json()
    assert view["stats"]["feedback"] == 2 and view["stats"]["pending"] == 1 and not view["can_decide"]
    assert view["items"][0]["vote"] == "up"                   # newest first


def test_demo_thumbs_save_nothing(client, db, monkeypatch):
    _as(monkeypatch, "demo")
    r = client.post("/api/v1/chat/feedback", json={"vote": "down", "question": "q", "answer": "a"})
    assert r.status_code == 200 and not r.json()["saved"] and r.json()["demo"]
    assert fb._load(db) == []


@pytest.mark.parametrize("role,code", [("member", 403), ("operator", 403), ("manager", 200), ("admin", 200)])
def test_only_admins_and_managers_decide_a_lesson(client, db, monkeypatch, role, code):
    _learn(db)
    fid = fb._load(db)[-1]["id"]
    _as(monkeypatch, role)
    r = client.post(f"/api/v1/chat/lessons/{fid}/decide", json={"decision": "disable"})
    assert r.status_code == code
    if code == 200:
        assert r.json()["status"] == "disabled"
        assert (dc.instant(db, "ESAF registration kitni hai", MEMBER) or {}).get("intent") != "lesson"
        r = client.post(f"/api/v1/chat/lessons/{fid}/decide", json={"decision": "approve"})
        assert r.json()["status"] == "learned" and r.json()["approved"]
        assert dc.instant(db, "ESAF registration kitni hai", MEMBER)["intent"] == "lesson"


def test_a_rejected_lesson_cannot_be_approved(client, db, monkeypatch):
    _learn(db, {**GOOD, "answer": "Ye zero investment business hai."})
    fid = fb._load(db)[-1]["id"]
    _as(monkeypatch, "admin")
    assert client.post(f"/api/v1/chat/lessons/{fid}/decide", json={"decision": "approve"}).status_code == 409
    assert client.post("/api/v1/chat/lessons/nope/decide", json={"decision": "approve"}).status_code == 404
