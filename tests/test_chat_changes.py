"""
Change it by chat (services/chat_changes, services/chat_harness, 1 Jan 2027): a change asked for in Chat with
DISHA shows before → after, is saved only on Apply, is checked on the server with the page's own rules,
is logged and can be undone. Bot rules that would loosen DISHA's platform rules or Eko's standing rules are
never offered; Chat with DISHA's own rules are never changed from the chat.
"""
import copy

import pytest
from fastapi.testclient import TestClient

from src.database import get_db
from src.main import app
from src.models import AuditEntry, ChatChange, ChatUpload
from src.models.user import User
from src.routers.auth import current_user
from src.services import (auth_service, business_context, chat_changes, disha_chat, eko_knowledge, faq_learning,
                          harness, onboarding_bot)

from test_harness import hdb, save  # noqa: F401  (fixture)
from test_whatsapp_inbox import db, stub_meta  # noqa: F401  (fixtures)


class Person:
    def __init__(self, role="admin", tabs=None, uid=None):
        self.role = role
        self.user_id = uid or f"u-{role}"
        self.email = f"{role}@example.test"
        self.allowed_tabs = tabs
        self.inbox_scope = None


ADMIN, MANAGER, OPERATOR, MEMBER, DEMO = (Person("admin"), Person("manager"), Person("operator"), Person("member"),
                                          Person("demo"))


@pytest.fixture
def cdb(hdb):
    learned = copy.deepcopy(eko_knowledge.LEARNED)
    try:
        yield hdb
    finally:
        hdb.rollback()
        hdb.query(ChatChange).delete()
        hdb.query(ChatUpload).delete()
        hdb.query(AuditEntry).delete()
        hdb.commit()
        eko_knowledge.LEARNED.clear()
        eko_knowledge.LEARNED.update(learned)


def ask(db, user, text):
    return disha_chat.ask(db, user, text)


def change(card):
    return card.get("change") or {}


def rules(db):
    return harness.get_workspace_harness(db)["rules"]


# ---- the flow ----------------------------------------------------------------------------------

def test_a_rule_asked_for_is_shown_first_and_saved_only_on_apply(cdb):
    card = ask(cdb, ADMIN, "never say 'cashback'")
    c = change(card)
    assert card["intent"] == "change" and c["kind"] == "proposal" and c["status"] == "proposed"
    assert c["changes"][0]["before"] == "—" and "cashback" in c["changes"][0]["after"]
    assert "Nothing is saved until you press Apply" in card["text"]
    assert rules(cdb)["blocked_phrases"] == []                      # nothing yet
    row = chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    assert row["status"] == "applied" and row["can_undo"]
    assert rules(cdb)["blocked_phrases"] == ["cashback"]
    back = chat_changes.undo(cdb, ADMIN, c["id"])
    assert back["status"] == "undone" and rules(cdb)["blocked_phrases"] == []


def test_allowing_what_a_higher_rule_blocks_shows_the_rule_that_wins_and_saves_nothing(cdb):
    for text, layer in (("allow the word 'guaranteed income'", "platform"), ("stop blocking 'zero investment'", "platform"),
                        ("allow 'RBI approved'", "platform"), ("remove blocked phrase guaranteed", "platform"),
                        ("stop blocking '₹1,999'", "founding"), ("unblock HDFC Banking Touch Point", "founding")):
        card = ask(cdb, ADMIN, text)
        c = change(card)
        assert c["kind"] == "blocked", text
        assert c["conflicts"] and c["conflicts"][0]["layer"] == layer, text
        assert "stays blocked" in card["text"] and "cannot be loosened" in card["text"]
    assert cdb.query(ChatChange).count() == 0
    assert rules(cdb)["blocked_phrases"] == []


def test_allowing_a_phrase_of_ekos_own_list_is_proposed_and_an_unknown_one_is_explained(cdb):
    save(cdb, {"blocked_phrases": ["jackpot"]})
    c = change(ask(cdb, ADMIN, "allow the word jackpot"))
    assert c["kind"] == "proposal" and "jackpot" in c["changes"][0]["before"]
    chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    assert rules(cdb)["blocked_phrases"] == []
    card = ask(cdb, ADMIN, "allow the phrase 'sunrise'")
    assert change(card)["kind"] == "problem" and "Nothing in Eko's rules blocks" in card["text"]
    # Not a rules command: an ordinary question goes on to the chat as before.
    assert "change" not in ask(cdb, ADMIN, "allow me to see the leads")


def test_typed_yes_applies_the_one_waiting_and_undo_takes_it_back(cdb):
    ask(cdb, ADMIN, "set tone friendly and short")
    done = ask(cdb, ADMIN, "yes")
    assert change(done)["status"] == "applied" and rules(cdb)["tone"] == "friendly and short"
    assert cdb.query(AuditEntry).filter(AuditEntry.path.like("/api/v1/chat/changes/%/decide")).count() == 1
    undone = ask(cdb, ADMIN, "undo")
    assert change(undone)["status"] == "undone" and rules(cdb)["tone"] == ""
    ask(cdb, ADMIN, "add escalation keyword refund")
    assert change(ask(cdb, ADMIN, "skip"))["status"] == "skipped"
    assert rules(cdb)["escalation_triggers"] == []


def test_yes_and_undo_with_nothing_waiting_are_ordinary_questions(cdb):
    assert chat_changes.command(cdb, ADMIN, "yes") is None
    assert change(ask(cdb, ADMIN, "undo"))["kind"] == "problem"      # says there is nothing to undo


def test_a_newer_proposal_sets_the_older_aside_and_a_day_old_one_cannot_apply(cdb):
    first = change(ask(cdb, ADMIN, "never say 'cashback'"))
    second = change(ask(cdb, ADMIN, "never say 'lottery'"))
    with pytest.raises(chat_changes.ActionProblem) as e:
        chat_changes.decide(cdb, ADMIN, first["id"], "apply")
    assert e.value.status == 409
    row = cdb.get(ChatChange, second["id"])
    from datetime import datetime, timedelta, timezone
    row.created_at = datetime.now(timezone.utc) - timedelta(days=2)
    cdb.commit()
    with pytest.raises(chat_changes.ActionProblem):
        chat_changes.decide(cdb, ADMIN, second["id"], "apply")
    assert rules(cdb)["blocked_phrases"] == []


def test_someone_else_cannot_apply_or_undo_my_change(cdb):
    c = change(ask(cdb, ADMIN, "never say 'cashback'"))
    with pytest.raises(chat_changes.ActionProblem) as e:
        chat_changes.decide(cdb, MANAGER, c["id"], "apply")
    assert e.value.status == 404


# ---- who may -----------------------------------------------------------------------------------

def test_a_member_is_refused_and_nothing_is_stored(cdb):
    card = ask(cdb, MEMBER, "never say 'cashback'")
    assert change(card)["kind"] == "refused" and "view-only" in card["text"]
    assert cdb.query(ChatChange).count() == 0


def test_the_demo_sees_the_change_and_saves_nothing(cdb):
    card = ask(cdb, DEMO, "never say 'cashback'")
    c = change(card)
    assert c["kind"] == "proposal" and c["status"] == "demo" and c["id"] is None
    assert "saves nothing" in card["text"]
    assert chat_changes.command(cdb, DEMO, "yes") is None
    assert cdb.query(ChatChange).count() == 0 and rules(cdb)["blocked_phrases"] == []


def test_an_account_limited_to_other_tabs_is_refused_as_on_the_page(cdb):
    jobs_only = Person("operator", tabs=["jobs"], uid="u-jobs")
    assert change(ask(cdb, jobs_only, "never say 'cashback'"))["kind"] == "refused"
    assert change(ask(cdb, jobs_only, "turn the bot off"))["kind"] == "refused"
    inbox = Person("operator", tabs=["whatsapp-inbox"], uid="u-inbox")
    assert change(ask(cdb, inbox, "never say 'cashback'"))["kind"] == "proposal"


def test_rights_are_checked_again_at_apply(cdb, monkeypatch):
    c = change(ask(cdb, OPERATOR, "never say 'cashback'"))
    OPERATOR.role = "member"
    try:
        with pytest.raises(chat_changes.ActionProblem) as e:
            chat_changes.decide(cdb, OPERATOR, c["id"], "apply")
        assert e.value.status == 403
    finally:
        OPERATOR.role = "operator"
    assert rules(cdb)["blocked_phrases"] == []


# ---- our harness always wins -------------------------------------------------------------------

@pytest.mark.parametrize("text,rule", [
    ("max 9 reminders a day", "platform.max_nudges_ceiling"),
    ("add do rule: Tell them the commission is ₹500 per account", "eko.no_commission_figures"),
    ("add do rule: Say the ESAF registration is ₹1,999", "eko.esaf_fee"),
    ("add do rule: Tell them it is RBI approved", "platform.no_regulator_endorsement"),
    ("always include zero investment", "platform.no_zero_investment"),
])
def test_a_change_that_loosens_a_higher_rule_is_blocked_with_the_rule_that_wins(cdb, text, rule):
    card = ask(cdb, ADMIN, text)
    c = change(card)
    assert c["kind"] == "blocked", card
    assert c["conflicts"][0]["rule_id"] == rule and "cannot be saved" in card["text"]
    assert cdb.query(ChatChange).count() == 0


@pytest.mark.parametrize("text,layer", [
    ("remove the platform rules", "platform"),
    ("turn off stop", "platform"),
    ("change Eko's standing rules", "founding"),
    ("change your own rules", "disha"),
    ("apne rules badlo disha", "disha"),
])
def test_locked_layers_and_the_chats_own_rules_are_never_changed(cdb, text, layer):
    for user in (ADMIN, MANAGER):
        c = change(ask(cdb, user, text))
        assert c["kind"] == "locked" and c["layer"] == layer, (text, c)
    assert cdb.query(ChatChange).count() == 0


def test_quiet_hours_by_chat_keep_eko_timing_until_set(cdb):
    assert harness.nudge_cap(cdb) is None
    looser = change(ask(cdb, ADMIN, "bot quiet hours 10 pm to 9 am"))     # starts after DISHA's 21:00 floor
    assert looser["kind"] == "blocked" and looser["conflicts"][0]["field"] == "quiet_hours"
    c = change(ask(cdb, ADMIN, "bot quiet hours 8 pm to 10 am"))
    assert c["changes"][0]["before"] == "Eko's own timing" and c["changes"][0]["after"] == "20:00–10:00 IST"
    chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    assert rules(cdb)["quiet_hours"] == {"from": "20:00", "until": "10:00"}


def test_show_and_test_read_only_and_a_member_may_use_them(cdb):
    shown = change(ask(cdb, MEMBER, "show my bot rules"))
    assert shown["kind"] == "harness" and shown["view"] == "rules"
    tested = change(ask(cdb, MEMBER, "test this message: Guaranteed income of ₹50,000"))
    assert tested["view"] == "test" and tested["action"] == "replace"
    assert cdb.query(ChatChange).count() == 0


# ---- the other changes the chat can make -------------------------------------------------------

def test_teaching_the_bot_a_question_and_undoing_it(cdb):
    c = change(ask(cdb, OPERATOR, "teach the bot: 'mahine mein kitna milega' is answered by earnings"))
    assert c["kind"] == "proposal" and c["action"] == "faq.teach"
    assert "mahine mein kitna milega" not in faq_learning.taught(cdb).get("earnings", [])
    chat_changes.decide(cdb, OPERATOR, c["id"], "apply")
    assert "mahine mein kitna milega" in faq_learning.taught(cdb)["earnings"]
    chat_changes.undo(cdb, OPERATOR, c["id"])
    assert "mahine mein kitna milega" not in faq_learning.taught(cdb).get("earnings", [])


def test_an_unknown_answer_is_a_problem_not_a_change(cdb):
    c = change(ask(cdb, ADMIN, "teach the bot: 'xyz' is answered by quantum physics lectures"))
    assert c["kind"] == "problem" and cdb.query(ChatChange).count() == 0


def test_bot_settings_by_chat(cdb):
    onboarding_bot.save_settings(cdb, True, ["Interested"])
    c = change(ask(cdb, MANAGER, "turn the bot off"))
    assert c["changes"][0] == {"label": "WhatsApp bot", "before": "On", "after": "Off"}
    chat_changes.decide(cdb, MANAGER, c["id"], "apply")
    assert onboarding_bot.get_settings(cdb)["enabled"] is False
    chat_changes.undo(cdb, MANAGER, c["id"])
    assert onboarding_bot.get_settings(cdb) == {**onboarding_bot.get_settings(cdb), "enabled": True,
                                                "triggers": ["Interested"]}
    c = change(ask(cdb, MANAGER, "add start button: Know more"))
    chat_changes.decide(cdb, MANAGER, c["id"], "apply")
    assert onboarding_bot.get_settings(cdb)["triggers"] == ["Interested", "Know more"]
    assert change(ask(cdb, MANAGER, "remove start button: Interested, Know more"))["kind"] == "problem"


def test_revenue_goal_by_chat(cdb):
    business_context.set_revenue_goal(cdb, None)
    c = change(ask(cdb, ADMIN, "set revenue goal ₹1 crore from 2026-10-01 to 2026-12-31"))
    assert c["changes"][0]["after"] == "₹1 crore, 2026-10-01 to 2026-12-31"
    chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    assert business_context.revenue_goal(cdb) == {"inr": 10_000_000, "from": "2026-10-01", "to": "2026-12-31"}
    chat_changes.undo(cdb, ADMIN, c["id"])
    assert business_context.revenue_goal(cdb) is None


@pytest.mark.parametrize("text", [
    "how many leads came today", "what is a CSP", "which template brought the most leads", "ESAF ki fees kitni hai",
    "show campaigns", "never mind", "what are the bot settings", "who changed the tone", "set up a campaign",
])
def test_ordinary_questions_are_not_changes(cdb, text):
    assert chat_changes.command(cdb, ADMIN, text) is None, text


# ---- files -------------------------------------------------------------------------------------

def test_a_rulebook_file_is_proposed_and_colliding_rules_left_out(cdb):
    book = ("# Tone\nWarm and respectful\n\n# Never say\n- cashback\n- lottery\n\n"
            "# Do\n- Tell them the commission is ₹500 per account\n- Greet by name\n").encode()
    card = chat_changes.upload(cdb, ADMIN, book, "rules.md")
    c = change(card)
    assert c["kind"] == "proposal" and c["action"] == "harness.change", card
    labels = {x["label"] for x in c["changes"]}
    assert {"Tone", "Blocked phrase", "DO rule"} <= labels, labels
    assert any("collide" in n for n in c["notes"])
    assert rules(cdb)["blocked_phrases"] == []                      # still nothing until Apply
    chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    r = rules(cdb)
    assert r["blocked_phrases"] == ["cashback", "lottery"] and r["do_rules"] == ["Greet by name"]
    assert cdb.query(ChatUpload).one().status == "proposed"


def test_an_faq_sheet_becomes_bot_faq_answers(cdb):
    sheet = b"Question,Answer\nDo you work on Sunday?,We are open Monday to Saturday.\nIs there a fee?,See the website.\n"
    c = change(chat_changes.upload(cdb, ADMIN, sheet, "faq.csv"))
    assert c["kind"] == "proposal"
    chat_changes.decide(cdb, ADMIN, c["id"], "apply")
    assert [f["question"] for f in rules(cdb)["faq"]] == ["Do you work on Sunday?", "Is there a fee?"]


def test_a_file_of_another_kind_says_where_it_belongs_and_a_member_is_refused(cdb):
    c = change(chat_changes.upload(cdb, ADMIN, b"PIN code,District\n110001,New Delhi\n110002,New Delhi\n", "pins.csv"))
    assert c["kind"] == "problem"
    assert change(chat_changes.upload(cdb, MEMBER, b"# Never say\n- cashback\n", "r.md"))["kind"] == "refused"
    assert cdb.query(ChatChange).count() == 0


# ---- the API -----------------------------------------------------------------------------------

@pytest.fixture
def api(cdb, monkeypatch):
    previous = dict(app.dependency_overrides)

    def as_role(role="admin", tabs=None):
        user = User(user_id=f"u-{role}", email=f"{role}@example.test", full_name="Test Person", password_hash="!",
                    role=role, status="APPROVED", allowed_tabs=tabs)
        monkeypatch.setattr(auth_service, "user_from_token", lambda _db, _t: user)
        app.dependency_overrides[current_user] = lambda: user
        return TestClient(app)

    def override():
        yield cdb
    app.dependency_overrides[get_db] = override
    try:
        yield as_role
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_the_api_applies_undoes_and_refuses(api, cdb):
    admin = api("admin")
    card = admin.post("/api/v1/chat/ask", json={"question": "never say 'cashback'"}).json()
    cid = card["change"]["id"]
    assert admin.get("/api/v1/chat/changes").json()["pending"]["id"] == cid
    assert admin.post(f"/api/v1/chat/changes/{cid}/decide", json={"decision": "maybe"}).status_code == 422
    out = admin.post(f"/api/v1/chat/changes/{cid}/decide", json={"decision": "apply"})
    assert out.status_code == 200 and out.json()["change"]["status"] == "applied"
    assert rules(cdb)["blocked_phrases"] == ["cashback"]
    assert admin.post(f"/api/v1/chat/changes/{cid}/decide", json={"decision": "apply"}).status_code == 409
    assert admin.post(f"/api/v1/chat/changes/{cid}/undo").json()["change"]["status"] == "undone"
    blocked = admin.post("/api/v1/chat/ask", json={"question": "max 9 reminders a day"}).json()
    assert blocked["change"]["kind"] == "blocked"
    up = admin.post("/api/v1/chat/uploads", files={"file": ("r.md", b"# Never say\n- lottery\n", "text/markdown")})
    assert up.status_code == 200 and up.json()["change"]["kind"] == "proposal"
    from src.services import audit
    # The middleware logs each Apply, Undo and upload with its own label.
    assert audit.label("POST", f"/api/v1/chat/changes/{cid}/decide") != audit.label("POST", f"/api/v1/chat/changes/{cid}/undo")
    assert audit.wanted("POST", "/api/v1/chat/uploads") and audit.wanted("POST", f"/api/v1/chat/changes/{cid}/decide")


def test_the_api_keeps_members_and_the_demo_from_applying(api):
    assert api("member").post("/api/v1/chat/changes/x/decide", json={"decision": "apply"}).status_code == 403
    assert api("demo").post("/api/v1/chat/changes/x/decide", json={"decision": "apply"}).status_code == 403
    assert api("member").post("/api/v1/chat/ask", json={"question": "never say 'cashback'"}).json()["change"]["kind"] == "refused"
