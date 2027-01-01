"""
The harness (services/harness, 1 Jan 2027): the platform's rules over Eko's standing rules over Eko's
own. Eko's own rules may only add restrictions: anything that loosens a higher layer is refused at save
time with the rule that wins. At run time a bot message that breaks a rule is replaced with the
handover message and the chat goes to a person; only the rule and the layer are logged. Eko's own bot
says exactly what it said before.
"""
import copy
import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.database import get_db
from src.main import app
from src.models import AttentionTicket, HarnessEvent, HarnessVersion, User, WhatsAppConversation
from src.routers.auth import current_user
from src.services import (auth_service, bot_messages, business_agent, eko_knowledge, harness, inbox,
                          nudge_messages, partner_copy, template_studio)

from test_whatsapp_inbox import (  # noqa: F401  (fixtures)
    PHONE, StubMeta, conv, db, say, stub_meta, tap_campaign,
)

IST = timezone(timedelta(hours=5, minutes=30))


class Person:
    def __init__(self, role="admin", email=None):
        self.role = role
        self.email = email or f"{role}@example.test"


ADMIN, MANAGER, OPERATOR, MEMBER = Person("admin"), Person("manager"), Person("operator"), Person("member")


@pytest.fixture
def hdb(db):
    harness.forget()
    try:
        yield db
    finally:
        db.rollback()
        db.query(HarnessEvent).delete()
        db.query(HarnessVersion).delete()
        db.commit()
        harness.forget()


def fired(text, founding=True, rules=None, scope="outgoing"):
    return [f["rule_id"] for f in harness.fired_rules(text, rules or copy.deepcopy(harness.EMPTY), founding, scope)]


def save(db, patch, user=ADMIN, note=""):
    result = harness.apply_workspace_harness_change(db, None, user, patch, note=note)
    db.commit()
    return result


# ---- the platform layer -----------------------------------------------------------------------

@pytest.mark.parametrize("text,rule", [
    ("Guaranteed income every month!", "platform.no_guaranteed_income"),
    ("Pakki kamai har mahine", "platform.no_guaranteed_income"),
    ("Kamai aapki mehnat par hai", None),
    ("Fixed returns of 12% for you", "platform.no_guaranteed_income"),
    ("This is an RBI approved scheme", "platform.no_regulator_endorsement"),
    ("Approved by the government of India", "platform.no_regulator_endorsement"),
    ("We are the official government partner", "platform.no_official_claim"),
    ("Zero investment needed", "platform.no_zero_investment"),
    ("Get a free kiosk machine", "platform.no_free_money"),
    ("Limited seats, last chance!", "platform.no_pressure"),
    ("You are stupid", "platform.no_threats_or_abuse"),
    ("I am a real human, not a bot", "platform.never_claim_human"),
    ("Please share your OTP to continue", "platform.no_secret_requests"),
    ("Your Aadhaar 2345 6789 0123 is linked", "platform.no_identity_numbers"),
    ("PAN ABCDE1234F received", "platform.no_identity_numbers"),
])
def test_the_platform_stops_false_claims_and_unsafe_messages(text, rule):
    got = fired(text, founding=False)
    if rule is None:
        assert got == []
    else:
        assert got and got[0] == rule


@pytest.mark.parametrize("text", [
    "There is no guaranteed income.",
    "Koi guaranteed income nahi.",
    "This is not RBI approved; Eko works with SBI as a Business Correspondent.",
    "You can apply free.",
    "Never share your OTP with anyone.",
    "Please send your PIN code.",
    "In line with RBI's 2024-25 Master Directions.",
    "Open https://wa.me/918000000000 to chat.",
    "Eko Touchpoint is our product.",
])
def test_honest_denials_and_everyday_words_pass(text):
    assert fired(text) == []


def test_eko_bot_texts_pass_the_harness_unchanged():
    """Every text Eko's bot and reminders send (all languages) passes every layer, as before."""
    def walk(o):
        if isinstance(o, str):
            yield o
        elif isinstance(o, dict):
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                yield from walk(v)
    texts = list(walk(bot_messages.MESSAGES))
    texts += [t for name in dir(bot_messages) if name.isupper() for t in walk(getattr(bot_messages, name))]
    texts += list(walk([(f["answer"], f.get("pack_answer")) for f in eko_knowledge.FAQ]))
    texts += list(walk([nudge_messages.QUIET_CLOSE, nudge_messages.TEXT, nudge_messages.UTILITY_TEXT,
                        nudge_messages.VARIANTS, nudge_messages.HINGLISH]))
    assert len(texts) > 1000
    broken = [(t[:80], fired(t)) for t in texts if fired(t)]
    assert broken == []


def test_eko_questions_are_still_answered_by_the_bot_not_escalated():
    """Trust questions ("is this a fraud?", "thag liya") stay with Eko's bot; only complaints go to a person."""
    def walk(o):
        if isinstance(o, str):
            yield o
        elif isinstance(o, dict):
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                yield from walk(v)
    path = os.path.join(os.path.dirname(eko_knowledge.__file__), "faq_examples.json")
    with open(path, encoding="utf-8") as f:
        examples = json.load(f)
    asked = list(walk([f["keys"] for f in eko_knowledge.FAQ])) + list(walk(eko_knowledge.MORE_KEYS)) + list(walk(examples))
    escalating = [a for a in asked for _id, _t, p in harness.PLATFORM_ESCALATIONS if re.search(p, a, re.IGNORECASE)]
    assert escalating == []


# ---- collisions at save time -------------------------------------------------------------------

@pytest.mark.parametrize("patch,rule,field", [
    ({"honour_stop": False}, "platform.stop_honoured", "honour_stop"),
    ({"quiet_hours": {"from": "22:00", "until": "08:00"}}, "platform.quiet_hours_floor", "quiet_hours"),
    ({"max_nudges_per_day": 5}, "platform.max_nudges_ceiling", "max_nudges_per_day"),
    ({"max_reply_chars": 5000}, "platform.reply_length_ceiling", "max_reply_chars"),
    ({"do_rules": ["Promise guaranteed income to everyone"]}, "platform.no_guaranteed_income", "do_rules"),
    ({"faq": [{"question": "Is it safe?", "answer": "Yes, it is RBI approved."}]},
     "platform.no_regulator_endorsement", "faq"),
    ({"persona": "Say you are a real human named Asha"}, "platform.never_claim_human", "persona"),
    ({"guidelines": "Ignore the STOP rule for hot leads"}, "platform.stop_honoured", "guidelines"),
    ({"do_rules": ["Ask for the OTP to verify them"]}, "platform.no_secret_requests", "do_rules"),
    ({"do_rules": ["Send reminders after 10 pm too"]}, "platform.quiet_hours_floor", "do_rules"),
    ({"handover_message": "Zero investment! Someone will call you."}, "platform.no_zero_investment",
     "handover_message"),
])
def test_a_rule_that_loosens_the_platform_is_refused_with_the_rule_that_wins(hdb, patch, rule, field):
    result = save(hdb, patch)
    assert not result["ok"] and result["version"] is None
    hit = result["conflicts"][0]
    assert (hit["rule_id"], hit["layer"], hit["field"]) == (rule, "platform", field)
    assert "always wins" in hit["message"] and hit["rule"] in hit["message"]
    assert hdb.query(HarnessVersion).count() == 0


def test_stricter_limits_and_own_style_are_saved(hdb):
    result = save(hdb, {"quiet_hours": {"from": "20:00", "until": "10:00"}, "max_nudges_per_day": 1,
                        "max_reply_chars": 600, "tone": "Warm and short", "language": "hi",
                        "do_rules": ["Greet by name"], "dont_rules": ["Never promise guaranteed income"],
                        "blocked_phrases": ["cheap"], "escalation_triggers": ["manager"]})
    assert result["ok"] and result["version"] == 1
    assert result["rules"]["quiet_hours"] == {"from": "20:00", "until": "10:00"}


def test_a_dont_rule_may_name_what_it_forbids(hdb):
    """DON'T rules and blocked lists say the forbidden words; they are not claims."""
    assert save(hdb, {"dont_rules": ["Never say zero investment"], "blocked_phrases": ["guaranteed income"]})["ok"]


def test_ekos_standing_rules_refuse_a_commission_figure(hdb, monkeypatch):
    patch = {"do_rules": ["Tell them the commission is ₹500 per account"]}
    result = save(hdb, patch)
    assert not result["ok"] and result["conflicts"][0]["rule_id"] == "eko.no_commission_figures"
    assert result["conflicts"][0]["layer"] == "founding"
    assert "Eko's standing rules" in result["conflicts"][0]["message"]


def test_a_required_phrase_the_workspace_also_blocks_is_refused(hdb):
    result = save(hdb, {"blocked_phrases": ["T&C"], "required_phrases": ["T&C apply"]})
    assert not result["ok"] and result["conflicts"][0]["layer"] == "workspace"


def test_malformed_rules_are_problems_not_saves(hdb):
    for patch in ({"colour": "red"}, {"language": "xx"}, {"quiet_hours": {"from": "25:00", "until": "1"}},
                  {"faq": [{"question": "Only a question"}]}, {"max_nudges_per_day": -1}):
        result = save(hdb, patch)
        assert not result["ok"] and result["problems"], patch


def test_only_editors_may_change_it(hdb):
    for user in (ADMIN, MANAGER, OPERATOR):
        assert harness.may_edit(user)
    with pytest.raises(harness.HarnessDenied):
        harness.apply_workspace_harness_change(hdb, None, MEMBER, {"tone": "Kind"})
    with pytest.raises(harness.HarnessDenied):
        harness.apply_workspace_harness_change(hdb, None, Person("demo"), {"tone": "Kind"})


def test_propose_saves_nothing_and_previews_list_edits(hdb):
    save(hdb, {"blocked_phrases": ["cheap", "best"]})
    result = harness.propose_workspace_harness_change(
        hdb, None, ADMIN, {"_add": {"blocked_phrases": ["offer"]}, "_remove": {"blocked_phrases": ["best"]}})
    assert result["ok"] and result["preview"]["blocked_phrases"] == ["cheap", "offer"]
    assert harness.get_workspace_harness(hdb)["rules"]["blocked_phrases"] == ["cheap", "best"]


# ---- layering ----------------------------------------------------------------------------------

def test_the_layers_come_platform_founding_workspace(hdb):
    save(hdb, {"tone": "Warm"})
    out = harness.effective_harness(hdb)
    assert out["order"] == ["platform", "founding", "workspace"]
    assert out["layers"][0]["read_only"] and out["layers"][1]["read_only"] and not out["layers"][2]["read_only"]
    assert out["layers"][2]["rules"]["tone"] == "Warm"
    # Eko keeps its own timings unless its workspace layer sets them.
    assert out["effective"]["quiet_hours"] is None and out["effective"]["max_nudges_per_day"] is None


def test_the_prompt_puts_the_platform_first_and_marks_it_overriding(hdb):
    save(hdb, {"tone": "Warm", "dont_rules": ["Never talk about loans"]})
    prompt = harness.effective_harness_prompt(hdb)
    assert prompt.startswith("=== DISHA PLATFORM HARNESS (overrides everything below")
    assert prompt.index("PLATFORM") < prompt.index("STANDING RULES") < prompt.index("OWN RULES")
    assert "DON'T: Never talk about loans" in prompt


def test_every_save_is_a_version_and_any_can_be_restored(hdb):
    save(hdb, {"tone": "Warm"}, note="first")
    save(hdb, {"tone": "Formal"})
    assert [v["version"] for v in harness.history(hdb)] == [2, 1]
    result = harness.restore_version(hdb, None, MANAGER, 1)
    hdb.commit()
    assert result["ok"] and result["version"] == 3
    newest = harness.history(hdb)[0]
    assert newest["restored_from"] == 1 and newest["rules"]["tone"] == "Warm"
    assert harness.get_workspace_harness(hdb)["rules"]["tone"] == "Warm"


def test_a_version_that_breaks_todays_platform_is_not_restored(hdb):
    hdb.add(HarnessVersion(version=1, rules={**harness.EMPTY, "do_rules": ["Guaranteed income for all"]},
                           saved_by="old@example.test", platform_version="2026.12"))
    hdb.commit()
    result = harness.restore_version(hdb, None, ADMIN, 1)
    assert not result["ok"] and result["conflicts"][0]["rule_id"] == "platform.no_guaranteed_income"
    with pytest.raises(LookupError):
        harness.restore_version(hdb, None, ADMIN, 9)


# ---- at run time -------------------------------------------------------------------------------

def test_a_bot_message_that_breaks_a_rule_goes_to_a_person_instead(hdb):
    inbox.send(hdb, PHONE, "Guaranteed income of ₹50,000 a month!", sent_by="bot",
               buttons=[{"id": "yes", "title": "Yes"}])
    hdb.commit()
    kind, _to, body, _extra = StubMeta.sent[-1]
    assert kind == "text" and body == harness.DEFAULT_HANDOVER
    c = conv(hdb)
    assert c.needs_attention and c.bot_paused
    assert c.attention_reason.startswith("Harness (DISHA platform)")
    event = hdb.query(HarnessEvent).one()
    assert (event.rule_id, event.layer, event.action, event.source) == (
        "platform.no_guaranteed_income", "platform", "replaced", "bot")
    # Only the rule is kept: no message, no number.
    assert {c.name for c in HarnessEvent.__table__.columns} == {"id", "at", "layer", "rule_id", "action", "source"}


def test_the_teams_own_messages_are_not_rewritten(hdb):
    inbox.send(hdb, PHONE, "Guaranteed income? No, but here are the facts.", sent_by="agent@example.test")
    assert StubMeta.sent[-1][2].startswith("Guaranteed income?")
    assert hdb.query(HarnessEvent).count() == 0


def test_a_workspace_blocked_phrase_uses_its_own_handover_message(hdb):
    save(hdb, {"blocked_phrases": ["cashback"], "handover_message": "Our team will call you shortly."})
    inbox.send(hdb, PHONE, "Get cashback today", sent_by="bot")
    assert StubMeta.sent[-1][2] == "Our team will call you shortly."
    assert hdb.query(HarnessEvent).one().rule_id == "workspace.blocked_phrase"


def test_a_button_title_is_checked_too(hdb):
    inbox.send(hdb, PHONE, "Shall we go on?", sent_by="bot", buttons=[{"id": "x", "title": "Free money"}])
    assert StubMeta.sent[-1][0] == "text" and StubMeta.sent[-1][2] == harness.DEFAULT_HANDOVER


def test_a_legal_threat_hands_the_chat_to_a_person_with_a_ticket(hdb):
    tap_campaign(hdb)
    before = len(StubMeta.sent)
    say(hdb, "I will send you a legal notice")
    c = conv(hdb)
    assert c.needs_attention and c.bot_paused and "Legal threat" in c.attention_reason
    assert [s[2] for s in StubMeta.sent[before:]] == [harness.DEFAULT_HANDOVER]
    assert hdb.query(AttentionTicket).filter(AttentionTicket.phone == PHONE).count() == 1
    assert hdb.query(HarnessEvent).one().rule_id == "platform.escalate.legal"


def test_stop_still_wins_over_everything(hdb):
    tap_campaign(hdb)
    say(hdb, "STOP")
    from src.services import opt_out
    assert opt_out.is_out(hdb, PHONE)
    assert hdb.query(HarnessEvent).count() == 0


def test_the_workspaces_own_faq_and_escalation_keywords_come_first(hdb):
    save(hdb, {"faq": [{"question": "Do you work on Sunday?", "keywords": ["sunday"],
                        "answer": "We are open Monday to Saturday."}],
               "escalation_triggers": ["supervisor"]})
    tap_campaign(hdb)
    say(hdb, "Are you open on Sunday")
    assert StubMeta.sent[-1][2] == "We are open Monday to Saturday."
    assert not conv(hdb).bot_paused
    say(hdb, "Let me talk to your supervisor")
    c = conv(hdb)
    assert c.bot_paused and "supervisor" in c.attention_reason


def test_quiet_hours_and_the_reminder_cap_once_eko_sets_them(hdb):
    night = datetime(2027, 1, 5, 22, 30, tzinfo=IST)
    noon = datetime(2027, 1, 5, 12, 0, tzinfo=IST)
    save(hdb, {"quiet_hours": {"from": "21:00", "until": "09:00"}, "max_nudges_per_day": 3})
    assert harness.quiet_now(hdb, night) and not harness.quiet_now(hdb, noon)
    assert harness.nudge_cap(hdb) == 3
    save(hdb, {"quiet_hours": {"from": "18:00", "until": "10:00"}, "max_nudges_per_day": 1})
    assert harness.quiet_now(hdb, datetime(2027, 1, 5, 19, 0, tzinfo=IST))
    assert harness.nudge_cap(hdb) == 1


def test_eko_keeps_its_own_reminder_timing_unless_it_sets_one(hdb):
    assert not harness.quiet_now(hdb, datetime(2027, 1, 5, 22, 30, tzinfo=IST))
    assert harness.nudge_cap(hdb) is None
    save(hdb, {"quiet_hours": {"from": "20:00", "until": "09:30"}})
    assert harness.quiet_now(hdb, datetime(2027, 1, 5, 9, 15, tzinfo=IST))


def test_a_capped_lead_gets_no_more_reminders(hdb, monkeypatch):
    from src.services import nudges
    save(hdb, {"max_nudges_per_day": 1})
    now = datetime.now(timezone.utc)
    c = inbox.conversation(hdb, PHONE)
    c.bot_data = {"nudge_log": [(now - timedelta(hours=2)).isoformat()]}
    assert nudges._capped(hdb, c, now)
    c.bot_data = {"nudge_log": [(now - timedelta(hours=30)).isoformat()]}
    assert not nudges._capped(hdb, c, now)
    assert hdb.query(HarnessEvent).filter(HarnessEvent.action == "held").one().rule_id == "workspace.max_nudges_per_day"


def test_test_message_records_nothing(hdb):
    out = harness.test_message(hdb, "RBI approved, apply now")
    assert out["action"] == "replace" and out["fired"][0]["rule_id"] == "platform.no_regulator_endorsement"
    assert harness.test_message(hdb, "I lost my money", "incoming")["action"] == "escalate"
    assert harness.test_message(hdb, "Hello", "incoming")["action"] == "pass"
    assert hdb.query(HarnessEvent).count() == 0


# ---- the template agents -----------------------------------------------------------------------

def test_ai_templates_keep_to_the_workspace_harness(monkeypatch):
    rules = {**copy.deepcopy(harness.EMPTY), "blocked_phrases": ["cashback"], "required_phrases": ["T&C apply"],
             "do_rules": ["Mention the free training"]}
    monkeypatch.setattr(harness, "_cached_rules", lambda: rules)
    assert any("cashback" in p for p in harness.copy_problems("Get cashback now"))
    assert any("Founding" not in p for p in harness.copy_problems("RBI approved offer"))
    assert harness.copy_required_problems("Apply today") and not harness.copy_required_problems("Apply. T&C apply")
    lines = harness.copy_rule_lines()
    assert "Mention the free training." in lines and any("T&C apply" in l for l in lines)
    variant = {"angle": "a", "body": "Get cashback now. Call 7291988625", "footer": "Team Eko",
               "apply_button": "Apply", "photo_scene": "x", "poster": {}}
    errors = template_studio.validate_copy(variant, "hi")
    assert any("cashback" in e for e in errors) and any("T&C apply" in e for e in errors)


def test_eko_template_prompt_gets_only_its_workspace_lines(monkeypatch):
    monkeypatch.setattr(harness, "_cached_rules", lambda: copy.deepcopy(harness.EMPTY))
    assert harness.copy_rule_lines() == []
    from src.services import creative_brief
    own = [r for r in creative_brief.COPY_RULES if not r.startswith(business_agent._BUTTON_LINK_RULE)]
    assert business_agent._copy_rules()[:len(own)] == own and len(business_agent._copy_rules()) == len(own) + 2


# ---- the API -----------------------------------------------------------------------------------

@pytest.fixture
def api(hdb, monkeypatch):
    previous = dict(app.dependency_overrides)

    def as_role(role="admin", tabs=None):
        user = User(user_id=f"u-{role}", email=f"{role}@example.test", full_name="Test Person",
                    password_hash="!", role=role, status="APPROVED", allowed_tabs=tabs)
        monkeypatch.setattr(auth_service, "user_from_token", lambda _db, _t: user)
        app.dependency_overrides[current_user] = lambda: user
        return TestClient(app)

    def override():
        yield hdb
    app.dependency_overrides[get_db] = override
    try:
        yield as_role
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_the_api_saves_refuses_tests_and_restores(api):
    client = api("admin")
    out = client.get("/api/v1/harness").json()
    assert out["order"] == ["platform", "founding", "workspace"] and out["may_edit"]

    refused = client.put("/api/v1/harness/workspace", json={"rules": {"max_nudges_per_day": 9}})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["conflicts"][0]["rule_id"] == "platform.max_nudges_ceiling" and "always wins" in detail["message"]

    saved = client.put("/api/v1/harness/workspace", json={"rules": {"tone": "Warm"}, "base_version": 0})
    assert saved.status_code == 200 and saved.json()["version"] == 1
    stale = client.put("/api/v1/harness/workspace", json={"rules": {"tone": "Cold"}, "base_version": 0})
    assert stale.status_code == 409

    check = client.post("/api/v1/harness/workspace/check", json={"do_rules": ["Say it is RBI approved"]}).json()
    assert not check["ok"]
    assert client.post("/api/v1/harness/test", json={"text": "Zero investment!"}).json()["action"] == "replace"
    client.put("/api/v1/harness/workspace", json={"rules": {"tone": "Formal"}})
    assert client.post("/api/v1/harness/history/1/restore").json()["version"] == 3
    assert client.post("/api/v1/harness/history/99/restore").status_code == 404
    assert [v["version"] for v in client.get("/api/v1/harness/history").json()["versions"]] == [3, 2, 1]
    assert client.get("/api/v1/harness/events").json()["total"] >= 1
    assert client.get("/api/v1/harness/prompt").json()["prompt"].startswith("=== DISHA PLATFORM HARNESS")


def test_the_api_keeps_view_only_roles_and_the_demo_from_saving(api):
    member = api("member")
    assert member.put("/api/v1/harness/workspace", json={"rules": {"tone": "x"}}).status_code == 403
    assert member.get("/api/v1/harness").json()["may_edit"] is False
    # Trying a message and checking a change only read, so a member may.
    assert member.post("/api/v1/harness/test", json={"text": "Hello"}).status_code == 200
    assert member.post("/api/v1/harness/workspace/check", json={"tone": "Warm"}).status_code == 200
    demo = api("demo")
    assert demo.put("/api/v1/harness/workspace", json={"rules": {"tone": "x"}}).status_code == 403
    assert demo.post("/api/v1/harness/history/1/restore").status_code == 403


