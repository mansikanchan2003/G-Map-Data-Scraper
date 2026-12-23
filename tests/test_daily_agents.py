"""DISHA's four daily agents (24 Dec 2026): Lead Priority, Drop-off Rescuer, Campaign Planner, Daily Brief."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import Business, WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate
from src.models.agent_runs import AgentRun
from src.models.app_setting import AppSetting
from src.models.application import ApplicationRemoval, QualifiedLead
from src.models.inbox import (AttentionTicket, FollowUp, OnboardingDocument, WhatsAppConversation,
                              WhatsAppMessage)
from src.models.opt_out import OptOut
from src.models.sbi_branch import SbiBranch
from src.models.user import User
from src.services import (agent_controls, agent_desk, campaign_planner, daily_brief, dropoff_rescuer,
                          lead_priority, number_health, template_workers as tw)

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 24, 9, 30, tzinfo=IST).astimezone(timezone.utc)   # Thursday morning
GUARD_OK = {"go": True, "level": "ok", "stop_at": 225, "daily_limit": 250, "used_24h": {"total": 25},
            "reason": "The number is in good standing."}
MODELS = (AgentRun, FollowUp, OnboardingDocument, WhatsAppMessage, AttentionTicket, QualifiedLead,
          ApplicationRemoval, OptOut, WhatsAppCampaignRecipient, WhatsAppCampaign, WhatsAppTemplate, Business,
          SbiBranch, WhatsAppConversation, AppSetting)


@pytest.fixture()
def db(monkeypatch):
    s = Session()
    for m in MODELS:
        s.query(m).delete()
    s.commit()
    monkeypatch.setattr(number_health, "check", lambda db, refresh=False, meta=None: dict(GUARD_OK))
    yield s
    s.rollback()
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


def _as(monkeypatch, role, scope=None):
    import src.services.auth_service as auth_service
    user = User(user_id=uuid.uuid4().hex, email=f"{role}.test@eko.co.in", full_name=f"{role} person",
                password_hash="!", role=role, status="APPROVED", inbox_scope=scope)
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: user)
    return user


def lead(db, phone, step="AWAIT_PIN", replied_ago=timedelta(hours=10), **kw):
    data = kw.pop("data", {"lang": "en"})
    c = WhatsAppConversation(phone=phone, profile_name=kw.pop("name", "Test Lead"), bot_step=step, bot_data=data,
                             last_inbound_at=NOW - replied_ago, last_message_at=kw.pop("last_message_at", NOW - replied_ago),
                             **kw)
    db.add(c)
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=phone, direction="IN", kind="text", body="ok",
                           created_at=NOW - replied_ago))
    db.commit()
    return c


def approved_template(db, purpose="docs_reminder", variant="en"):
    db.add(WhatsAppTemplate(template_id=uuid.uuid4().hex, name=f"nudge_{purpose}_{variant}", status="APPROVED", body="x", origin="nudge",
                            language_code="en_US"))
    db.commit()


# --- Lead Priority ----------------------------------------------------------------------------

def test_priority_ranks_a_fresh_documents_lead_near_a_branch_first_with_its_reasons(db):
    lead(db, "+919800000001", step="AWAIT_DOCS", replied_ago=timedelta(hours=20), data={"lang": "en", "can_invest": True})
    db.add(OnboardingDocument(document_id=uuid.uuid4().hex, phone="+919800000001", doc_type="aadhaar",
                              stored_path="x", content_type="image/jpeg", size_bytes=1))
    db.add(QualifiedLead(phone="+919800000001", level="Qualified", branch_distance_km=12.2, district="Surat"))
    lead(db, "+919800000002", step="AWAIT_PIN", replied_ago=timedelta(days=6))
    db.commit()
    out = lead_priority.build(db, NOW, 20)
    first, second = out["items"]
    assert first["phone"] == "+919800000001" and first["rank"] == 1 and first["score"] > second["score"]
    assert first["reason"] == "Replied yesterday + PAN + photo pending + SBI branch 12 km"
    assert "branch_near" in first["factors"] and first["branch_km"] == 12.2
    assert "replied" in first["reason"].lower()
    assert first["id"] != first["phone"] and "9800000001" not in first["id"]


def test_priority_leaves_out_opted_out_documents_in_said_no_removed_and_closed(db):
    lead(db, "+919800000011")
    db.add(OptOut(phone="+919800000011", source="blocked", created_by="t"))
    lead(db, "+919800000012", documents_submitted_at=NOW - timedelta(hours=1))
    lead(db, "+919800000013", disposition="ni_no_requirement")
    lead(db, "+919800000014")
    db.add(ApplicationRemoval(phone="+919800000014", removed_by="t"))
    lead(db, "+919800000015", step="NOT_ELIGIBLE")
    lead(db, "+919800000016")
    db.commit()
    out = lead_priority.build(db, NOW, 20)
    assert [i["phone"] for i in out["items"]] == ["+919800000016"]
    assert out["excluded"] == {"opted_out": 1, "documents_in": 1, "said_no": 1, "removed": 1, "closed": 1}


# --- Drop-off Rescuer -------------------------------------------------------------------------

def test_rescuer_finds_stuck_leads_and_picks_nudge_or_call(db):
    approved_template(db, "docs_reminder", "en")
    lead(db, "+919800000021", step="AWAIT_DOCS", replied_ago=timedelta(days=3),
         data={"lang": "en", "can_invest": True})                                   # high interest + template
    lead(db, "+919800000022", step="AWAIT_PIN", replied_ago=timedelta(days=4))      # low interest: a call
    lead(db, "+919800000023", step="AWAIT_PIN", replied_ago=timedelta(days=1))      # not stuck long enough
    out = dropoff_rescuer.build(db, NOW, 25)
    by = {p["phone"]: p for p in out["proposals"]}
    assert set(by) == {"+919800000021", "+919800000022"}
    assert by["+919800000021"]["action"] == "nudge" and by["+919800000021"]["purpose"] == "docs_reminder"
    assert by["+919800000021"]["language"] == "English" and by["+919800000021"]["preview"]
    assert by["+919800000022"]["action"] == "call" and "PIN" in by["+919800000022"]["reason"]


def test_rescuer_leaves_out_what_others_already_handle(db):
    lead(db, "+919800000031", step="AWAIT_PIN", replied_ago=timedelta(days=3))
    db.add(FollowUp(followup_id=uuid.uuid4().hex, phone="+919800000031", disposition="cb_later", purpose="callback_due",
                    owner="human", wants="task", due_at=NOW + timedelta(hours=3), status="scheduled", created_by="t"))
    lead(db, "+919800000032", step="AWAIT_PIN", replied_ago=timedelta(days=3), needs_attention=True)
    lead(db, "+919800000033", step="AWAIT_PIN", replied_ago=timedelta(days=3))
    db.add(OptOut(phone="+919800000033", source="said_stop", created_by="t"))
    lead(db, "+919800000034", step="AWAIT_PIN", replied_ago=timedelta(days=3), last_message_at=NOW - timedelta(hours=2))
    lead(db, "+919800000035", step="AWAIT_PIN", replied_ago=timedelta(days=3))
    db.add(FollowUp(followup_id=uuid.uuid4().hex, phone="+919800000035", disposition="x", purpose="more_info",
                    owner="bot", wants="whatsapp_nudge", due_at=NOW - timedelta(days=2), status="sent",
                    created_by="dropoff_rescuer:a@eko.co.in", created_at=NOW - timedelta(days=2)))
    db.commit()
    out = dropoff_rescuer.build(db, NOW, 25)
    assert out["proposals"] == []
    ex = out["excluded"]
    assert (ex["planner_has_it"], ex["with_team"], ex["opted_out"], ex["reminder_bot_still_on_it"],
            ex["rescued_recently"]) == (1, 1, 1, 1, 1)


def test_rescue_due_time_keeps_out_of_quiet_hours():
    late = datetime(2026, 12, 24, 21, 0, tzinfo=IST).astimezone(timezone.utc)
    early = datetime(2026, 12, 24, 6, 0, tzinfo=IST).astimezone(timezone.utc)
    day = datetime(2026, 12, 24, 14, 0, tzinfo=IST).astimezone(timezone.utc)
    assert dropoff_rescuer.due_at(late).astimezone(IST) == datetime(2026, 12, 25, 11, 0, tzinfo=IST)
    assert dropoff_rescuer.due_at(early).astimezone(IST) == datetime(2026, 12, 24, 11, 0, tzinfo=IST)
    assert dropoff_rescuer.due_at(day) == day


# --- Campaign Planner -------------------------------------------------------------------------

def business(db, n, district, category, state="Punjab", start=0):
    for i in range(n):
        db.add(Business(business_id=uuid.uuid4().hex[:16], job_id="job1", name=f"Shop {i}",
                        phone=f"+9198{start + i:08d}", category=category, district=district, state=state,
                        source_query="q", dedup_key=uuid.uuid4().hex, is_valid=True, for_csp=True))
    db.commit()


def test_planner_proposes_unmessaged_places_within_the_number_guard(db):
    business(db, 300, "Ludhiana", "Mobile shop", start=0)
    business(db, 40, "Patiala", "Grocery", start=1000)
    business(db, 5, "Mohali", "Grocery", start=2000)            # too few to plan
    db.add(SbiBranch(branch_code="1", branch_name="Ludhiana Main", pincode="141001", district="Ludhiana"))
    # Ten Patiala shops were messaged already: they are not counted again.
    camp = WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="scraped")
    db.add(camp)
    for i in range(10):
        db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id="c1",
                                         phone=f"+9198{1000 + i:08d}", status="SENT", sent_at=NOW - timedelta(days=3)))
    db.commit()
    out = campaign_planner.build(db, NOW, 3)
    cap = out["capacity"]
    assert cap["left_today"] == 200 and cap["per_campaign"] == 160
    first = out["proposals"][0]
    assert (first["district"], first["category"]) == ("Ludhiana", "Mobile shop")
    assert first["messages"] == 160 and first["left"] == 300 and first["branches"] == 1
    assert any("never messaged" in e for e in first["evidence"])
    patiala = next(p for p in out["proposals"] if p["district"] == "Patiala")
    assert patiala["left"] == 30 and patiala["messages"] == 30
    assert all(p["district"] != "Mohali" for p in out["proposals"])
    assert out["evidence"]["unmessaged"] == 335


def test_planner_plans_nothing_today_when_the_number_guard_says_stop(db, monkeypatch):
    monkeypatch.setattr(number_health, "check", lambda db, refresh=False, meta=None: {
        "go": False, "level": "stop", "stop_at": 225, "used_24h": {"total": 230}, "reason": "limit"})
    business(db, 50, "Ludhiana", "Mobile shop")
    out = campaign_planner.build(db, NOW, 3)
    assert out["capacity"]["left_today"] == 0
    p = out["proposals"][0]
    assert p["wait"] is True and p["messages"] <= int(225 * 0.8)
    assert p["send_date"] > NOW.astimezone(IST).date().isoformat()


# --- Daily Brief ------------------------------------------------------------------------------

def test_brief_counts_yesterday_against_the_day_before(db):
    y = datetime(2026, 12, 23, 12, 0, tzinfo=IST).astimezone(timezone.utc)
    b = datetime(2026, 12, 22, 12, 0, tzinfo=IST).astimezone(timezone.utc)
    lead(db, "+919800000041", replied_ago=NOW - y)
    lead(db, "+919800000042", replied_ago=NOW - b, documents_submitted_at=y)
    db.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone="+919800000041", direction="IN", kind="text",
                           body="hi", created_at=y + timedelta(minutes=5)))
    db.add(WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="scraped"))
    for at in (y, y, y, b):
        db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id="c1", phone="+91999",
                                         status="SENT", sent_at=at))
    db.commit()
    out = daily_brief.build(db, NOW, 1)
    cards = {c["key"]: c for c in out["cards"]}
    assert out["day"] == "2026-12-23"
    assert (cards["sent"]["yesterday"], cards["sent"]["before"], cards["sent"]["delta"]) == (3, 1, 2.0)
    assert (cards["replies"]["yesterday"], cards["replies"]["people"], cards["replies"]["before"]) == (2, 1, 1)
    assert cards["applications"]["yesterday"] == 1 and len(cards["sent"]["series"]) == 7


# --- The desk: switches, runs, contracts ------------------------------------------------------

def test_a_run_records_each_item_and_keeps_a_pending_one_on_rerun(db):
    lead(db, "+919800000051")
    snap = agent_desk.run(db, "lead_priority", "manual", "op@eko.co.in", NOW)
    run_id = snap["result"]["items"][0]["run_id"]
    assert db.query(AgentRun).filter(AgentRun.agent == "lead_priority").count() == 1
    again = agent_desk.run(db, "lead_priority", "manual", "op@eko.co.in", NOW)
    assert again["result"]["items"][0]["run_id"] == run_id
    assert db.query(AgentRun).filter(AgentRun.agent == "lead_priority").count() == 1


def test_switched_off_means_no_run(db):
    agent_controls.set_agent(db, "daily_brief", False, "admin.test@eko.co.in")
    assert agent_desk.run(db, "daily_brief", "manual", "x", NOW) is None
    assert agent_desk.run_due(db, NOW) == 3       # the other three, once
    assert agent_desk.run_due(db, NOW) == 0       # and not again today
    assert agent_desk.load(db, "daily_brief") is None
    assert db.query(AgentRun).filter(AgentRun.agent == "daily_brief").count() == 0


def test_nothing_runs_before_seven_in_the_morning(db):
    early = datetime(2026, 12, 24, 6, 0, tzinfo=IST).astimezone(timezone.utc)
    assert agent_desk.run_due(db, early) == 0


def test_each_daily_agent_runs_only_its_own_worker():
    task = tw.WorkerTask(parent_id="x", parent_agent="daily_brief", worker_type=tw.WorkerType.CAMPAIGN_PLANNING,
                         input={"as_of": NOW})
    with pytest.raises(ValueError):
        tw.execute(task, lambda d: {})
    task = tw.WorkerTask(parent_id="x", parent_agent="nudges", worker_type=tw.WorkerType.DAILY_BRIEF,
                         input={"as_of": NOW})
    with pytest.raises(ValueError):
        tw.execute(task, lambda d: {})


def test_the_four_are_switches_and_on_agent_quality(db):
    from src.services import agent_telemetry
    for a in agent_desk.AGENTS:
        assert a in agent_controls.AGENTS and agent_controls.is_on(db, a)
        assert a in agent_telemetry.AGENTS


# --- The API: roles, approval before any send -------------------------------------------------

def _rescue_ready(db):
    approved_template(db, "docs_reminder", "en")
    lead(db, "+919800000061", step="AWAIT_DOCS", replied_ago=timedelta(days=3), data={"lang": "en", "can_invest": True})
    snap = agent_desk.run(db, "dropoff_rescuer", "manual", "x", NOW)
    return snap["result"]["proposals"][0]


def test_approving_a_rescue_plans_a_followup_and_sends_nothing_itself(client, db, monkeypatch):
    p = _rescue_ready(db)
    assert db.query(FollowUp).count() == 0
    _as(monkeypatch, "operator")
    r = client.post(f"/api/v1/agent-desk/dropoff_rescuer/items/{p['id']}/approve")
    assert r.status_code == 200, r.text
    db.expire_all()
    f = db.query(FollowUp).one()
    assert f.created_by == "dropoff_rescuer:operator.test@eko.co.in" and f.wants == "whatsapp_nudge"
    assert f.status == "scheduled" and f.purpose == "docs_reminder"
    assert db.query(WhatsAppMessage).filter(WhatsAppMessage.direction == "OUT").count() == 0
    assert db.query(AgentRun).filter(AgentRun.run_id == p["run_id"]).one().outcome == "accepted"
    assert client.post(f"/api/v1/agent-desk/dropoff_rescuer/items/{p['id']}/approve").status_code == 409


def test_a_rescue_waits_when_the_number_guard_says_stop_or_they_opted_out(client, db, monkeypatch):
    p = _rescue_ready(db)
    _as(monkeypatch, "manager")
    monkeypatch.setattr(number_health, "check", lambda db, refresh=False, meta=None: {"go": False, "reason": "limit"})
    r = client.post(f"/api/v1/agent-desk/dropoff_rescuer/items/{p['id']}/approve")
    assert r.status_code == 409 and "number guard" in r.json()["detail"]
    monkeypatch.setattr(number_health, "check", lambda db, refresh=False, meta=None: dict(GUARD_OK))
    db.add(OptOut(phone="+919800000061", source="said_stop", created_by="t"))
    db.commit()
    assert client.post(f"/api/v1/agent-desk/dropoff_rescuer/items/{p['id']}/approve").status_code == 409
    db.expire_all()
    assert db.query(FollowUp).count() == 0


@pytest.mark.parametrize("role", ["member", "demo"])
def test_view_only_roles_see_but_cannot_act(client, db, monkeypatch, role):
    p = _rescue_ready(db)
    _as(monkeypatch, role)
    got = client.get("/api/v1/agent-desk/dropoff_rescuer").json()
    assert got["can_act"] is False
    shown = got["result"]["proposals"][0]["phone"]
    assert (shown == "+919800000061") == (role == "demo")
    for path in (f"/api/v1/agent-desk/dropoff_rescuer/items/{p['id']}/approve", "/api/v1/agent-desk/lead_priority/run"):
        assert client.post(path).status_code == 403
    db.expire_all()
    assert db.query(FollowUp).count() == 0


def test_feedback_settles_a_priority_item_once(client, db, monkeypatch):
    lead(db, "+919800000071")
    item = agent_desk.run(db, "lead_priority", "manual", "x", NOW)["result"]["items"][0]
    _as(monkeypatch, "operator")
    url = f"/api/v1/agent-desk/lead_priority/items/{item['id']}/feedback"
    assert client.post(url, json={"verdict": "maybe"}).status_code == 422
    assert client.post(url, json={"verdict": "called"}).status_code == 200
    assert client.post(url, json={"verdict": "not_useful"}).status_code == 409
    got = client.get("/api/v1/agent-desk/lead_priority").json()
    assert got["result"]["items"][0]["outcome"] == "accepted"
    assert got["factor_stats"] and got["factor_stats"][0]["called"] == 1


def test_run_now_is_refused_while_switched_off(client, db, monkeypatch):
    agent_controls.set_agent(db, "campaign_planner", False, "admin.test@eko.co.in")
    _as(monkeypatch, "operator")
    assert client.post("/api/v1/agent-desk/campaign_planner/run").status_code == 409


def test_an_inbox_scoped_account_sees_only_its_leads(client, db, monkeypatch):
    lead(db, "+919800000081")
    lead(db, "+919800000082")
    db.add(WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="scraped"))
    db.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id="c1", phone="+919800000081",
                                     status="SENT", provider_message_id="wamid.1"))
    db.commit()
    agent_desk.run(db, "lead_priority", "manual", "x", NOW)
    _as(monkeypatch, "operator", scope="autogmap")
    got = client.get("/api/v1/agent-desk/lead_priority").json()
    assert [i["phone"] for i in got["result"]["items"]] == ["+919800000081"]
    assert got["can_act"] is False


def test_reading_the_agent_desk_writes_nothing_so_prefetch_may_replay_it(client, db, monkeypatch):
    # The sidebar prefetch (frontend/src/lib/prefetch.ts) replays a page's GETs on hover: reading the
    # desk must not run an agent, save a snapshot or settle an item (release 24 Dec 2026).
    lead(db, "+919800000091")
    agent_desk.run(db, "lead_priority", "manual", "x", NOW)
    _as(monkeypatch, "operator")
    db.expire_all()
    before = (db.query(AgentRun).count(), db.query(AppSetting).count(), db.query(FollowUp).count(),
              [(r.run_id, r.outcome) for r in db.query(AgentRun).order_by(AgentRun.run_id)])
    for path in ["/api/v1/agent-desk"] + [f"/api/v1/agent-desk/{a}" for a in agent_desk.AGENTS]:
        assert client.get(path).status_code == 200, path
    db.expire_all()
    after = (db.query(AgentRun).count(), db.query(AppSetting).count(), db.query(FollowUp).count(),
             [(r.run_id, r.outcome) for r in db.query(AgentRun).order_by(AgentRun.run_id)])
    assert after == before
    for a in ("campaign_planner", "daily_brief", "dropoff_rescuer"):
        assert agent_desk.load(db, a) is None          # never run by being read
