"""Opt-in concurrency checks on the fixed disposable PostgreSQL test service."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
import threading
import uuid
from unittest.mock import Mock

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from src.models.inbox import (WhatsAppConversation, WhatsAppInboundTask,
                              WhatsAppInboundTaskReview, WhatsAppMessage,
                              WhatsAppOutboundIntent)
from src.models.whatsapp import (WhatsAppAccount, WhatsAppCampaign,
                                 WhatsAppCampaignRecipient, WhatsAppDispatchAttempt,
                                 WhatsAppTemplate, WhatsAppUsageEvent)
from src.services.whatsapp_dispatch_ownership import (
    claim_attempt, recover_expired_prepared_attempts, renew_lease,
    transition_to_sending,
)
from src.services.whatsapp_usage import record_dispatch_event, reconcile_provider_status
from src.services import inbox, inbound_tasks
from src.services import outbound_outbox

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def pg_sessions():
    url = os.environ.get("DISHA_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("DISHA_TEST_POSTGRES_URL is required")
    parsed = make_url(url)
    if (parsed.host, parsed.port, parsed.database, parsed.username, parsed.query) != (
            "127.0.0.1", 55519, "disha_p22c_test", "disha_test", {}):
        pytest.fail("Refusing non-disposable PostgreSQL target")
    admin = create_engine(url)
    schema = "wa_dispatch_" + uuid.uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parents[1] / "alembic"))
        scripts = ScriptDirectory.from_config(config)
        with engine.begin() as conn:
            with __import__("alembic.operations", fromlist=["Operations"]).Operations.context(
                    __import__("alembic.migration", fromlist=["MigrationContext"]).MigrationContext.configure(conn)):
                for revision in reversed(list(scripts.walk_revisions())):
                    revision.module.upgrade()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT column_name FROM information_schema.columns "
                                     "WHERE table_schema=:s AND table_name='whatsapp_dispatch_attempts'"),
                                {"s": schema}).scalar() == "dispatch_id"
            columns = {row[0] for row in conn.execute(text("SELECT column_name FROM information_schema.columns "
                                                           "WHERE table_schema=:s AND table_name='whatsapp_dispatch_attempts'"),
                                                      {"s": schema})}
            assert {"worker_owner_id", "lease_expires_at", "fencing_token"} <= columns
        yield sessionmaker(bind=engine, expire_on_commit=False), engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def seed(sessions, *, expired=False, owned=False):
    db = sessions()
    try:
        db.add(WhatsAppAccount(account_id="acct-pg", phone_number="+919999999999",
                               phone_number_id="phone-id-pg"))
        db.add(WhatsAppTemplate(template_id="temp-pg", name="synthetic", body="Hi"))
        db.flush()
        db.add(WhatsAppCampaign(campaign_id="camp-pg", name="synthetic", template_id="temp-pg",
                             account_id="acct-pg", data_source_type="upload", status="PENDING"),
        )
        db.flush()
        db.add(WhatsAppCampaignRecipient(recipient_id="rec-pg", campaign_id="camp-pg",
                                         phone="+919888888888", status="PROCESSING"))
        db.flush()
        db.add(WhatsAppDispatchAttempt(dispatch_id="dispatch-pg", idempotency_key="rec-pg:1",
                                    campaign_id="camp-pg", recipient_id="rec-pg", account_id="acct-pg",
                                    attempt_number=1, state="PREPARED",
                                    lease_expires_at=(NOW - timedelta(seconds=1) if expired else
                                                      NOW + timedelta(minutes=1)) if owned else None,
                                    worker_owner_id="worker-old" if owned else None,
                                    fencing_token=1 if owned else None))
        db.commit()
    finally:
        db.close()
def test_pg_two_workers_only_one_claim_and_stale_fence_fails(pg_sessions):
    sessions, _ = pg_sessions
    seed(sessions)
    barrier = threading.Barrier(2)
    def contender(owner):
        db = sessions()
        try:
            barrier.wait(timeout=5)
            return owner, claim_attempt(db, "dispatch-pg", owner, now=NOW)
        finally:
            db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(contender, ("worker-a", "worker-b")))
    winners = [(owner, token) for owner, token in outcomes if token is not None]
    assert len(winners) == 1
    loser = next(owner for owner, token in outcomes if token is None)
    db = sessions()
    try:
        assert not transition_to_sending(db, "dispatch-pg", loser, 1, now=NOW)
    finally:
        db.close()
    # A valid claim cannot be stolen by a different worker.
    db = sessions()
    try:
        assert claim_attempt(db, "dispatch-pg", "intruder", now=NOW) is None
    finally:
        db.close()
    db = sessions()
    try:
        owner, token = winners[0]
        assert renew_lease(db, "dispatch-pg", owner, token, now=NOW)
    finally:
        db.close()


def test_pg_expired_reclaim_fences_stale_owner_and_recovery_is_idempotent(pg_sessions):
    sessions, _ = pg_sessions
    seed(sessions, expired=True, owned=True)
    db = sessions()
    try:
        token = claim_attempt(db, "dispatch-pg", "worker-new", now=NOW)
        assert token == 2
        assert not renew_lease(db, "dispatch-pg", "worker-old", 1, now=NOW)
        assert not transition_to_sending(db, "dispatch-pg", "worker-old", 1, now=NOW)
    finally:
        db.close()
    db = sessions()
    try:
        assert recover_expired_prepared_attempts(db, "camp-pg", now=NOW) == 0
        assert recover_expired_prepared_attempts(db, "camp-pg", now=NOW + timedelta(minutes=1)) == 1
        assert recover_expired_prepared_attempts(db, "camp-pg", now=NOW + timedelta(minutes=2)) == 0
    finally:
        db.close()


def test_pg_two_recovery_workers_reclaim_expired_attempt_once(pg_sessions):
    sessions, _ = pg_sessions
    seed(sessions, expired=True, owned=True)
    barrier = threading.Barrier(2)
    def recover():
        db = sessions()
        try:
            barrier.wait(timeout=5)
            return recover_expired_prepared_attempts(
                db, "camp-pg", now=NOW + timedelta(seconds=1))
        finally:
            db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(lambda _n: recover(), range(2)))
    assert sorted(counts) == [0, 1]
    db = sessions()
    try:
        attempt = db.get(WhatsAppDispatchAttempt, "dispatch-pg")
        assert attempt.state == "FAILED"
        assert attempt.provider_code == "INTERRUPTED_BEFORE_SEND"
        assert attempt.fencing_token == 2
        assert db.get(WhatsAppCampaignRecipient, "rec-pg").status == "PENDING"
    finally:
        db.close()


def test_pg_concurrent_usage_event_insert_is_idempotent_and_account_scoped(pg_sessions):
    sessions, _ = pg_sessions
    seed(sessions)
    barrier = threading.Barrier(2)
    def insert_event():
        db = sessions()
        try:
            barrier.wait(timeout=5)
            inserted = record_dispatch_event(db, "dispatch-pg", "ATTEMPTED", occurred_at=NOW)
            db.commit()
            return inserted
        finally:
            db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _n: insert_event(), range(2)))
    assert sorted(results) == [False, True]
    db = sessions()
    try:
        rows = db.query(WhatsAppUsageEvent).all()
        assert len(rows) == 1
        assert rows[0].account_id == "acct-pg"
        assert rows[0].dispatch_id == "dispatch-pg"
        assert rows[0].usage_type == "ATTEMPTED"
    finally:
        db.close()


@pytest.mark.parametrize("stages,expected", [
    (("delivered", "delivered"), "DELIVERED"),
    (("delivered", "read"), "READ"),
    (("read", "delivered"), "READ"),
])
def test_pg_concurrent_uncertain_reconciliation_is_monotonic(pg_sessions, stages, expected):
    sessions, _ = pg_sessions
    seed(sessions, owned=True)
    db = sessions()
    try:
        attempt = db.get(WhatsAppDispatchAttempt, "dispatch-pg")
        attempt.state = "DELIVERY_UNCERTAIN"
        attempt.lease_expires_at = None
        recipient = db.get(WhatsAppCampaignRecipient, "rec-pg")
        recipient.status = "FAILED"
        recipient.failure_code = "DELIVERY_UNCERTAIN"
        recipient.reason = "Reconciliation required"
        db.commit()
    finally:
        db.close()

    barrier = threading.Barrier(2)
    def reconcile(stage):
        db = sessions()
        try:
            barrier.wait(timeout=5)
            status = {"id": "wamid.pg-reconciled", "status": stage,
                      "recipient_id": "+919888888888"}
            result = reconcile_provider_status(db, status, "phone-id-pg", occurred_at=NOW)
            db.commit()
            return result
        finally:
            db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(reconcile, stages))
    db = sessions()
    try:
        attempt = db.get(WhatsAppDispatchAttempt, "dispatch-pg")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-pg")
        assert attempt.state == "ACCEPTED"
        assert attempt.provider_message_id == "wamid.pg-reconciled"
        assert recipient.status == expected
        assert db.query(WhatsAppUsageEvent).count() == (2 if expected == "READ" else 1)
        assert all(row.account_id == "acct-pg" for row in db.query(WhatsAppUsageEvent).all())
        assert not reconcile_provider_status(
            db, {"id": "wamid.pg-reconciled", "status": "read",
                 "recipient_id": "+919000000000"}, "phone-id-pg", occurred_at=NOW)
    finally:
        db.close()



def seed_resume_campaign(sessions, *, status="FAILED", recipient_status="PENDING", attempt_state=None,
                        lease_expired=False, account_id="acct-resume"):
    """Minimal relational graph used by the real resume route and worker."""
    db = sessions()
    try:
        db.add(WhatsAppAccount(account_id=account_id, phone_number="+919977000001",
                               phone_number_id="phone-resume-1", status="Connected"))
        db.add(WhatsAppTemplate(template_id="temp-resume", name="synthetic", meta_template_name="synthetic",
                                language_code="en_US", body="Hi {{name}}", status="Active"))
        db.flush()
        db.add(WhatsAppCampaign(campaign_id="camp-resume", name="resume race", template_id="temp-resume",
                                account_id=account_id, data_source_type="upload", status=status,
                                total_contacts=1,
                                pending_count=0 if attempt_state == "DELIVERY_UNCERTAIN" else 1,
                                successful_count=0,
                                failed_count=1 if attempt_state == "DELIVERY_UNCERTAIN" else 0))
        db.flush()
        db.add(WhatsAppCampaignRecipient(recipient_id="rec-resume", campaign_id="camp-resume",
                                         phone="+919977000002", name="Synthetic", status=recipient_status))
        if attempt_state:
            db.add(WhatsAppDispatchAttempt(
                dispatch_id="dispatch-resume", idempotency_key="rec-resume:1", campaign_id="camp-resume",
                recipient_id="rec-resume", account_id=account_id, attempt_number=1, state=attempt_state,
                worker_owner_id="old-worker" if attempt_state == "PREPARED" else None,
                lease_expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1) if lease_expired else
                                  datetime.now(timezone.utc) + timedelta(minutes=1)) if attempt_state == "PREPARED" else None,
                fencing_token=1 if attempt_state == "PREPARED" else None,
                sending_at=NOW if attempt_state == "SENDING" else None,
            ))
        db.commit()
    finally:
        db.close()


@pytest.fixture
def pg_resume_api(pg_sessions, monkeypatch):
    """Route-level test client using the disposable schema for request and worker sessions."""
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from src.database import get_db
    from src.main import app
    from src.services import auth_service, campaign_insights, whatsapp_service
    from src.services.whatsapp_service import WhatsAppCampaignService

    sessions, _engine = pg_sessions
    previous = dict(app.dependency_overrides)

    def override_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(auth_service, "user_from_token",
                        lambda _db, _token: SimpleNamespace(email="admin@test.invalid", role="admin"))
    provider = Mock()
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                     "available": ["synthetic (en_US)"]}
    provider.send_template_message.return_value = (True, "wamid.resume", "200", None, None)
    monkeypatch.setattr(whatsapp_service, "MetaWhatsAppService", lambda: provider)
    monkeypatch.setattr(WhatsAppCampaignService, "execute_campaign",
                        WhatsAppCampaignService.execute_campaign)
    monkeypatch.setattr(campaign_insights, "on_campaign_finished", lambda _campaign_id: None)
    monkeypatch.setattr("src.database.SessionLocal", sessions)
    monkeypatch.setattr(whatsapp_service.time, "sleep", lambda _seconds: None)
    monkeypatch.delenv("DISHA_INSTALL_PROFILE", raising=False)
    client = TestClient(app)
    try:
        yield client, provider
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_pg_concurrent_campaign_resume_route_dispatches_once(pg_sessions, pg_resume_api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from src.services import whatsapp_dispatch_ownership

    sessions, _engine = pg_sessions
    seed_resume_campaign(sessions, recipient_status="PROCESSING", attempt_state="PREPARED",
                         lease_expired=True)
    db = sessions()
    try:
        db.add(WhatsAppAccount(account_id="acct-other", phone_number="+919977000101",
                               phone_number_id="phone-resume-other", status="Connected"))
        db.add(WhatsAppCampaign(campaign_id="camp-other", name="other account", template_id="temp-resume",
                                account_id="acct-other", data_source_type="upload", status="FAILED",
                                total_contacts=1, pending_count=1, successful_count=0, failed_count=0))
        db.flush()
        db.add(WhatsAppCampaignRecipient(recipient_id="rec-other", campaign_id="camp-other",
                                         phone="+919977000102", name="Other", status="PENDING"))
        db.commit()
    finally:
        db.close()
    client, provider = pg_resume_api
    rendezvous = threading.Barrier(2)
    original_recover = whatsapp_dispatch_ownership.recover_expired_prepared_attempts

    def aligned_recovery(*args, **kwargs):
        rendezvous.wait(timeout=10)
        return original_recover(*args, **kwargs)

    monkeypatch.setattr(whatsapp_dispatch_ownership, "recover_expired_prepared_attempts", aligned_recovery)

    def resume():
        return TestClient(client.app).post("/api/v1/whatsapp/campaigns/camp-resume/resume")

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _n: resume(), range(2)))
    assert all(response.status_code in {200, 400} for response in responses), [r.text for r in responses]
    assert provider.send_template_message.call_count == 1
    db = sessions()
    try:
        campaign = db.get(WhatsAppCampaign, "camp-resume")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-resume")
        attempts = db.query(WhatsAppDispatchAttempt).filter_by(recipient_id="rec-resume").order_by(
            WhatsAppDispatchAttempt.attempt_number).all()
        facts = db.query(WhatsAppUsageEvent).filter_by(account_id="acct-resume").all()
        old_attempt = db.get(WhatsAppDispatchAttempt, "dispatch-resume")
        assert campaign.status == "COMPLETED"
        assert (campaign.total_contacts, campaign.successful_count, campaign.failed_count,
                campaign.pending_count) == (1, 1, 0, 0)
        assert recipient.status == "SENT" and len(attempts) == 2
        assert old_attempt.state == "FAILED" and old_attempt.fencing_token == 2
        assert len({attempt.idempotency_key for attempt in attempts}) == 2
        assert {row.usage_type for row in facts} == {"ATTEMPTED", "ACCEPTED"}
        assert all(row.account_id == "acct-resume" for row in facts)
        other_campaign = db.get(WhatsAppCampaign, "camp-other")
        other_recipient = db.get(WhatsAppCampaignRecipient, "rec-other")
        assert other_campaign.status == "FAILED"
        assert (other_campaign.pending_count, other_campaign.successful_count,
                other_campaign.failed_count) == (1, 0, 0)
        assert other_recipient.status == "PENDING"
        assert db.query(WhatsAppDispatchAttempt).filter_by(account_id="acct-other").count() == 0
        assert db.query(WhatsAppUsageEvent).filter_by(account_id="acct-other").count() == 0
    finally:
        db.close()


@pytest.mark.parametrize("attempt_state,lease_expired,recipient_status,want_calls,want_state", [
    ("PREPARED", False, "PROCESSING", 0, "PREPARED"),
    ("PREPARED", True, "PROCESSING", 1, "FAILED"),
    ("SENDING", False, "PROCESSING", 0, "DELIVERY_UNCERTAIN"),
    ("DELIVERY_UNCERTAIN", False, "FAILED", 0, "DELIVERY_UNCERTAIN"),
])
def test_pg_campaign_resume_honors_leases_and_uncertain_states(
        pg_sessions, pg_resume_api, attempt_state, lease_expired, recipient_status, want_calls, want_state):
    from fastapi import HTTPException
    from src.models.whatsapp import WhatsAppUsageEvent
    sessions, _engine = pg_sessions
    seed_resume_campaign(sessions, recipient_status=recipient_status, attempt_state=attempt_state,
                        lease_expired=lease_expired)
    client, provider = pg_resume_api
    response = client.post("/api/v1/whatsapp/campaigns/camp-resume/resume")
    if want_calls:
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 400, response.text
    assert provider.send_template_message.call_count == want_calls
    db = sessions()
    try:
        campaign = db.get(WhatsAppCampaign, "camp-resume")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-resume")
        attempt = db.query(WhatsAppDispatchAttempt).filter_by(recipient_id="rec-resume").order_by(
            WhatsAppDispatchAttempt.attempt_number).first()
        assert attempt.state == want_state or (want_calls and attempt.state == "FAILED")
        if attempt_state == "PREPARED" and not lease_expired:
            assert attempt.worker_owner_id == "old-worker" and attempt.fencing_token == 1
            assert campaign.failed_count == 0 and recipient.status == "PROCESSING"
        elif attempt_state == "SENDING":
            assert recipient.failure_code == "DELIVERY_UNCERTAIN"
            assert (campaign.failed_count, campaign.pending_count) == (1, 0)
            uncertain = db.query(WhatsAppUsageEvent).filter_by(usage_type="UNCERTAIN").all()
            assert len(uncertain) == 1 and uncertain[0].account_id == "acct-resume"
        elif attempt_state == "DELIVERY_UNCERTAIN":
            assert recipient.status == "FAILED" and campaign.failed_count == 1
    finally:
        db.close()


def seed_inbound(sessions, phone, count=1, status="PENDING"):
    db = sessions()
    try:
        db.add(WhatsAppConversation(phone=phone, profile_name="Synthetic", bot_paused=False))
        db.flush()
        out = []
        for _ in range(count):
            provider_id, message_id = "wamid.synthetic." + uuid.uuid4().hex, uuid.uuid4().hex
            db.add(WhatsAppMessage(message_id=message_id, phone=phone, direction="IN", kind="text",
                                   body="synthetic inbound", provider_message_id=provider_id))
            db.flush()
            task = WhatsAppInboundTask(message_id=message_id, provider_message_id=provider_id,
                                       phone=phone, provider_account_id="pg-phone-id", status=status)
            db.add(task)
            db.flush()
            out.append((task.sequence_id, message_id))
        db.commit()
        return out
    finally:
        db.close()


def test_pg_inbound_duplicate_provider_id_race_is_atomic(pg_sessions):
    sessions, _ = pg_sessions
    phone = "+919311111111"
    db = sessions()
    db.add(WhatsAppConversation(phone=phone, profile_name="Synthetic"))
    db.commit()
    db.close()
    barrier = threading.Barrier(2)
    provider_id = "wamid.synthetic.concurrent-duplicate"

    def deliver(_):
        session = sessions()
        try:
            barrier.wait(timeout=10)
            message = inbox.record_inbound(session, {
                "from": phone[1:], "id": provider_id, "timestamp": str(int(NOW.timestamp())),
                "type": "text", "text": {"body": "synthetic"},
            }, "Synthetic")
            session.commit()
            return message.message_id if message else None
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(deliver, range(2)))
    check = sessions()
    try:
        assert sum(result is not None for result in results) == 1
        assert check.query(WhatsAppMessage).filter_by(provider_message_id=provider_id).count() == 1
        assert check.query(WhatsAppInboundTask).filter_by(provider_message_id=provider_id).count() == 1
    finally:
        check.close()


def test_pg_competing_claims_preserve_same_phone_order_and_allow_independent_phones(pg_sessions):
    sessions, _ = pg_sessions
    same_phone = seed_inbound(sessions, "+919322222222", count=2)
    barrier = threading.Barrier(2)

    def claim_same(owner):
        db = sessions()
        try:
            barrier.wait(timeout=10)
            return inbound_tasks.claim_next(db, "+919322222222", owner, now=NOW)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        same_results = list(pool.map(claim_same, ["same-a", "same-b"]))
    winners = [lease for lease in same_results if lease]
    assert len(winners) == 1 and winners[0].message_id == same_phone[0][1]
    first = winners[0]
    db = sessions()
    try:
        assert inbound_tasks._finish(db, first, "COMPLETED", now=NOW + timedelta(seconds=1))
        next_lease = inbound_tasks.claim_next(db, "+919322222222", "next", now=NOW + timedelta(seconds=2))
        assert next_lease and next_lease.message_id == same_phone[1][1]
    finally:
        db.close()

    phone_a, phone_b = "+919333333331", "+919333333332"
    task_a = seed_inbound(sessions, phone_a)[0]
    task_b = seed_inbound(sessions, phone_b)[0]
    barrier = threading.Barrier(2)

    def claim_independent(phone, owner):
        db = sessions()
        try:
            barrier.wait(timeout=10)
            return inbound_tasks.claim_next(db, phone, owner, now=NOW)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        independent = list(pool.map(lambda item: claim_independent(*item),
                                    [(phone_a, "ind-a"), (phone_b, "ind-b")]))
    assert {lease.message_id for lease in independent if lease} == {task_a[1], task_b[1]}


def test_pg_expired_inbound_lease_is_fenced_quarantined_and_blocks_phone(pg_sessions):
    sessions, _ = pg_sessions
    first, later = seed_inbound(sessions, "+919344444444", count=2)
    owner_session = sessions()
    try:
        lease = inbound_tasks.claim_next(owner_session, "+919344444444", "lease-owner", now=NOW)
        assert lease and lease.message_id == first[1]
    finally:
        owner_session.close()
    # A fresh session models a worker process starting after the old owner died.
    recovery = sessions()
    try:
        expired_at = NOW + timedelta(seconds=inbound_tasks.LEASE_SECONDS + 1)
        assert inbound_tasks.recover_expired(recovery, now=expired_at) == 1
        assert not inbound_tasks._finish(recovery, lease, "COMPLETED", now=expired_at + timedelta(seconds=1))
        task = recovery.query(WhatsAppInboundTask).filter_by(message_id=first[1]).one()
        assert task.status == "UNCERTAIN" and task.fencing_token > lease.fencing_token
        assert inbound_tasks.claim_next(recovery, task.phone, "later-worker", now=expired_at) is None
        assert recovery.query(WhatsAppInboundTask).filter_by(message_id=later[1]).one().status == "PENDING"
    finally:
        recovery.close()


def test_pg_concurrent_operator_reviews_use_version_cas_and_rollback_failed_audit(pg_sessions):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from src.routers.inbox import InboundTaskReviewRequest, review_uncertain_inbound_task

    sessions, _ = pg_sessions
    (task_id, message_id), = seed_inbound(sessions, "+919355555555", status="UNCERTAIN")
    operator = SimpleNamespace(user_id="operator-test", email="operator@example.test",
                               role="operator", allowed_tabs=None)
    barrier = threading.Barrier(2)

    def review(_):
        db = sessions()
        try:
            barrier.wait(timeout=10)
            try:
                return review_uncertain_inbound_task(
                    "919355555555", task_id,
                    InboundTaskReviewRequest(expected_version=0, reason="Outcome remains uncorrelated"), db, operator)
            except HTTPException as exc:
                return exc.status_code
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(review, range(2)))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert results.count(409) == 1
    check = sessions()
    try:
        task = check.query(WhatsAppInboundTask).filter_by(sequence_id=task_id).one()
        assert task.status == "UNCERTAIN" and task.reconciliation_version == 1
        assert check.query(WhatsAppInboundTaskReview).filter_by(task_message_id=message_id).count() == 1
        assert inbound_tasks.claim_next(check, task.phone, "still-blocked", now=NOW) is None

        check.execute(text("CREATE FUNCTION reject_review_test() RETURNS trigger LANGUAGE plpgsql "
                           "AS $$ BEGIN RAISE EXCEPTION 'synthetic audit failure'; END; $$"))
        check.execute(text("CREATE TRIGGER reject_review_test BEFORE INSERT ON whatsapp_inbound_task_reviews "
                           "FOR EACH ROW EXECUTE FUNCTION reject_review_test()"))
        check.commit()
        (failed_id, _), = seed_inbound(sessions, "+919366666666", status="UNCERTAIN")
        with pytest.raises(Exception):
            review_uncertain_inbound_task(
                "919366666666", failed_id,
                InboundTaskReviewRequest(expected_version=0, reason="Audit failure must roll back version"),
                check, operator)
        check.expire_all()
        failed = check.query(WhatsAppInboundTask).filter_by(sequence_id=failed_id).one()
        assert failed.reconciliation_version == 0 and failed.status == "UNCERTAIN"
        assert check.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=failed_id).count() == 0
    finally:
        check.close()


def test_pg_inbound_migration_constraints_and_webhook_rollback(pg_sessions):
    sessions, engine = pg_sessions
    inspector = __import__("sqlalchemy").inspect(engine)
    task_uniques = {item["name"] for item in inspector.get_unique_constraints("whatsapp_inbound_tasks")}
    review_uniques = {item["name"] for item in inspector.get_unique_constraints("whatsapp_inbound_task_reviews")}
    indexes = {item["name"] for item in inspector.get_indexes("whatsapp_inbound_tasks")}
    review_indexes = {item["name"] for item in inspector.get_indexes("whatsapp_inbound_task_reviews")}
    task_fks = {tuple(item["constrained_columns"]): item for item in inspector.get_foreign_keys("whatsapp_inbound_tasks")}
    review_checks = {item["name"] for item in inspector.get_check_constraints("whatsapp_inbound_task_reviews")}
    assert {"uq_whatsapp_inbound_task_message", "uq_whatsapp_inbound_task_provider"} <= task_uniques
    assert "uq_inbound_task_review_version" in review_uniques
    assert "ck_inbound_review_action" in review_checks
    assert {"ix_inbound_task_review_task_version", "ix_whatsapp_inbound_task_reviews_task_sequence_id",
            "ix_whatsapp_inbound_task_reviews_task_message_id", "ix_whatsapp_inbound_task_reviews_phone"} <= review_indexes
    assert ("message_id",) in task_fks and ("phone",) in task_fks
    assert task_fks[("message_id",)]["options"].get("ondelete") == "CASCADE"
    assert task_fks[("phone",)]["options"].get("ondelete") == "CASCADE"
    assert {"ix_whatsapp_inbound_task_phone_status_sequence", "ix_whatsapp_inbound_task_status_lease"} <= indexes

    phone = "+919377777777"
    db = sessions()
    try:
        db.add(WhatsAppConversation(phone=phone, profile_name="Synthetic"))
        db.commit()
        provider_id = "wamid.synthetic.rollback"
        message = inbox.record_inbound(db, {
            "from": phone[1:], "id": provider_id, "timestamp": str(int(NOW.timestamp())),
            "type": "text", "text": {"body": "synthetic rollback"},
        }, "Synthetic")
        assert message is not None
        assert db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).count() == 1
        db.rollback()
        assert db.query(WhatsAppMessage).filter_by(provider_message_id=provider_id).count() == 0
        assert db.query(WhatsAppInboundTask).filter_by(provider_message_id=provider_id).count() == 0
    finally:
        db.close()


def test_pg_inbound_review_migration_downgrade_and_upgrade(pg_sessions):
    _, engine = pg_sessions
    migration_path = Path(__file__).parents[1] / "alembic" / "versions" / \
        "e7c4a1d9b302_inbound_task_operator_reviews.py"
    spec = importlib.util.spec_from_file_location("pg_inbound_review_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.downgrade()
        inspector = __import__("sqlalchemy").inspect(connection)
        assert "whatsapp_inbound_task_reviews" not in inspector.get_table_names()
        assert "reconciliation_version" not in {
            col["name"] for col in inspector.get_columns("whatsapp_inbound_tasks")}
        with Operations.context(context):
            migration.upgrade()
        inspector = __import__("sqlalchemy").inspect(connection)
        assert "whatsapp_inbound_task_reviews" in inspector.get_table_names()
        assert "reconciliation_version" in {
            col["name"] for col in inspector.get_columns("whatsapp_inbound_tasks")}


def test_pg_release_constraints_survive_review_migration_downgrade_and_upgrade(pg_sessions):
    sessions, engine = pg_sessions
    migration_path = Path(__file__).parents[1] / "alembic" / "versions" / \
        "e7c4a1d9b302_inbound_task_operator_reviews.py"
    spec = importlib.util.spec_from_file_location("pg_inbound_review_release_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.downgrade()
            migration.upgrade()
    checks = {item["name"]: item["sqltext"] for item in
              __import__("sqlalchemy").inspect(engine).get_check_constraints("whatsapp_inbound_task_reviews")}
    assert "RELEASE" in checks["ck_inbound_review_action"] and "KEEP_UNCERTAIN" in checks["ck_inbound_review_action"]
    task_checks = {item["name"]: item["sqltext"] for item in
                   __import__("sqlalchemy").inspect(engine).get_check_constraints("whatsapp_inbound_tasks")}
    assert "RELEASED" in task_checks["ck_whatsapp_inbound_task_status"]

    phone = "+919388888888"
    first, second = seed_inbound(sessions, phone, count=2)
    db = sessions()
    try:
        db.query(WhatsAppInboundTask).filter_by(sequence_id=first[0]).update({"status": "UNCERTAIN"})
        db.commit()
        assert inbound_tasks.claim_next(db, phone, "blocked", now=NOW) is None
        result = inbound_tasks.review_uncertain(
            db, phone=phone, task_id=first[0], expected_version=0, action="RELEASE",
            reason="Checked by hand on Postgres", evidence_refs=[], operator_id=None,
            operator_email="ops@example.test", operator_role="operator", now=NOW)
        assert result["status"] == "RELEASED" and result["phone_unblocked"] is True
        with pytest.raises(inbound_tasks.ReviewNotFound):
            inbound_tasks.review_uncertain(
                db, phone=phone, task_id=first[0], expected_version=0, action="RELEASE",
                reason="A second, stale release", evidence_refs=[], operator_id=None,
                operator_email="ops@example.test", operator_role="operator", now=NOW)
        lease = inbound_tasks.claim_next(db, phone, "after-release", now=NOW)
        assert lease is not None and lease.sequence_id == second[0]
        review = db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=first[0]).one()
        assert review.action == "RELEASE"

        with pytest.raises(Exception):
            db.execute(text("UPDATE whatsapp_inbound_task_reviews SET action = 'REPLAY' "
                            "WHERE task_sequence_id = :id"), {"id": first[0]})
        db.rollback()
        with pytest.raises(Exception):
            db.execute(text("UPDATE whatsapp_inbound_tasks SET status = 'REPLAYED' WHERE sequence_id = :id"),
                       {"id": first[0]})
        db.rollback()
    finally:
        db.close()


def test_pg_outbox_constraints_atomicity_and_key_reuse(pg_sessions, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    sessions, engine = pg_sessions
    inspector = __import__("sqlalchemy").inspect(engine)
    unique_names = {item["name"] for item in inspector.get_unique_constraints("whatsapp_outbound_intents")}
    indexes = {item["name"] for item in inspector.get_indexes("whatsapp_outbound_intents")}
    foreign_keys = {tuple(item["constrained_columns"]): item
                    for item in inspector.get_foreign_keys("whatsapp_outbound_intents")}
    checks = {item["name"] for item in inspector.get_check_constraints("whatsapp_outbound_intents")}
    assert {"uq_whatsapp_outbound_intent_id", "uq_outbound_intent_task_effect",
            "uq_outbound_intent_message"} <= unique_names
    assert {"ix_outbound_intent_phone_state_sequence", "ix_outbound_intent_state_lease"} <= indexes
    assert {("task_sequence_id",), ("task_message_id",), ("phone",), ("message_id",)} <= set(foreign_keys)
    assert "ck_whatsapp_outbound_intent_state" in checks

    phone = "+919411111111"
    (task_id, message_id), = seed_inbound(sessions, phone)
    db = sessions()
    try:
        lease = inbound_tasks.claim_next(db, phone, "outbox-pg-owner", now=NOW)
        assert lease and lease.message_id == message_id
        barrier = threading.Barrier(2)
        def prepare_same(_index):
            session = sessions()
            try:
                barrier.wait(timeout=10)
                out_message, out_intent = outbound_outbox.prepare(
                    session, task_sequence_id=lease.sequence_id, task_message_id=lease.message_id,
                    task_owner_id=lease.owner_id, task_fencing_token=lease.fencing_token,
                    phone=lease.phone, provider_account_id=lease.provider_account_id,
                    effect_key="onboarding-initial-pin", body="Synthetic PIN prompt", sent_by="bot", now=NOW)
                session.commit()
                return out_message.message_id, out_intent.intent_id
            finally:
                session.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            duplicates = list(pool.map(prepare_same, range(2)))
        assert duplicates[0] == duplicates[1]
        intent_message = db.query(WhatsAppMessage).filter_by(message_id=duplicates[0][0]).one()
        intent = db.query(WhatsAppOutboundIntent).filter_by(intent_id=duplicates[0][1]).one()
        assert db.query(WhatsAppOutboundIntent).filter_by(
            task_sequence_id=lease.sequence_id, effect_key="onboarding-initial-pin").count() == 1
        with pytest.raises(ValueError, match="reused with different content"):
            outbound_outbox.prepare(
                db, task_sequence_id=lease.sequence_id, task_message_id=lease.message_id,
                task_owner_id=lease.owner_id, task_fencing_token=lease.fencing_token,
                phone=lease.phone, provider_account_id=lease.provider_account_id,
                effect_key="onboarding-initial-pin", body="Changed prompt", sent_by="bot", now=NOW)

        conversation = db.query(WhatsAppConversation).filter_by(phone=phone).one()
        conversation.disposition = "synthetic-uncommitted"
        second, second_intent = outbound_outbox.prepare(
            db, task_sequence_id=lease.sequence_id, task_message_id=lease.message_id,
            task_owner_id=lease.owner_id, task_fencing_token=lease.fencing_token,
            phone=lease.phone, provider_account_id=lease.provider_account_id,
            effect_key="rollback-test", body="Synthetic rollback", sent_by="bot", now=NOW)
        db.rollback()
        db.expire_all()
        assert db.query(WhatsAppOutboundIntent).filter_by(intent_id=second_intent.intent_id).count() == 0
        assert db.query(WhatsAppMessage).filter_by(message_id=second.message_id).count() == 0
        assert db.query(WhatsAppConversation).filter_by(phone=phone).one().disposition is None
        assert db.query(WhatsAppOutboundIntent).filter_by(intent_id=intent.intent_id).count() == 1
        assert db.query(WhatsAppMessage).filter_by(message_id=message_id).count() == 1
    finally:
        db.close()


def test_pg_outbox_competing_claims_ordering_and_unknown_recovery(pg_sessions, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    sessions, _ = pg_sessions
    phone = "+919422222222"
    (first_task, first_message), (later_task, later_message) = seed_inbound(sessions, phone, count=2)
    db = sessions()
    try:
        first_inbound = inbound_tasks.claim_next(db, phone, "inbound-owner", now=NOW)
        assert first_inbound and first_inbound.message_id == first_message
        _, first = outbound_outbox.prepare(
            db, task_sequence_id=first_inbound.sequence_id, task_message_id=first_message,
            task_owner_id=first_inbound.owner_id, task_fencing_token=first_inbound.fencing_token,
            phone=phone, provider_account_id=first_inbound.provider_account_id,
            effect_key="first", body="First synthetic", sent_by="bot", now=NOW)
        _, later_outbox = outbound_outbox.prepare(
            db, task_sequence_id=first_inbound.sequence_id, task_message_id=first_message,
            task_owner_id=first_inbound.owner_id, task_fencing_token=first_inbound.fencing_token,
            phone=phone, provider_account_id=first_inbound.provider_account_id,
            effect_key="second", body="Second synthetic", sent_by="bot", now=NOW)
        db.commit()

        barrier = threading.Barrier(2)
        def claim(owner):
            session = sessions()
            try:
                barrier.wait(timeout=10)
                return outbound_outbox.claim_next(session, owner, now=NOW)
            finally:
                session.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ["outbox-a", "outbox-b"]))
        winners = [result for result in results if result]
        assert len(winners) == 1 and winners[0].intent_id == first.intent_id
        old_lease = winners[0]
        db.expire_all()
        later_intent = db.query(WhatsAppOutboundIntent).filter_by(intent_id=first.intent_id).one()
        assert later_intent.state == "CLAIMED"
        released, uncertain = outbound_outbox.recover_expired(
            db, now=NOW + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 1))
        db.expire_all()
        assert (released, uncertain) == (1, 0)
        assert later_intent.state == "READY"
        new_lease = outbound_outbox.claim_next(
            db, "outbox-restarted", now=NOW + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 2))
        assert new_lease and new_lease.fencing_token > old_lease.fencing_token
        assert outbound_outbox.start_sending(
            db, new_lease, now=NOW + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 3))
        expired_sending_at = NOW + timedelta(seconds=2 * outbound_outbox.LEASE_SECONDS + 4)
        released, uncertain = outbound_outbox.recover_expired(db, now=expired_sending_at)
        db.expire_all()
        assert (released, uncertain) == (0, 1)
        assert later_intent.state == "UNCERTAIN"
        db.refresh(later_outbox)
        assert later_outbox.state == "READY"
        assert outbound_outbox.claim_next(db, "outbox-after-uncertain", now=expired_sending_at) is None
        assert not outbound_outbox.finish(
            db, new_lease, success=True, provider_id="wamid.stale", provider_status="200",
            now=expired_sending_at + timedelta(seconds=1))

        # A same-phone later inbound task remains blocked by the uncertain outbox predecessor.
        assert inbound_tasks._finish(db, first_inbound, "COMPLETED", now=expired_sending_at)
        assert inbound_tasks.claim_next(db, phone, "inbound-next", now=expired_sending_at) is None
        later_task = db.query(WhatsAppInboundTask).filter_by(message_id=later_message).one()
        assert later_task.status == "PENDING"
    finally:
        db.close()


def test_pg_outbox_migration_downgrade_and_reupgrade(pg_sessions):
    _, engine = pg_sessions
    path = Path(__file__).parents[1] / "alembic" / "versions" / \
        "f4b9d2e7a103_inbound_whatsapp_outbox.py"
    spec = importlib.util.spec_from_file_location("pg_outbox_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.downgrade()
        assert "whatsapp_outbound_intents" not in __import__("sqlalchemy").inspect(connection).get_table_names()
        with Operations.context(context):
            migration.upgrade()
        inspector = __import__("sqlalchemy").inspect(connection)
        assert "whatsapp_outbound_intents" in inspector.get_table_names()
        assert {"uq_whatsapp_outbound_intent_id", "uq_outbound_intent_task_effect",
                "uq_outbound_intent_message"} <= {
            item["name"] for item in inspector.get_unique_constraints("whatsapp_outbound_intents")}


def test_pg_outbox_independent_phone_claims_and_ack_persistence(pg_sessions, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    sessions, _ = pg_sessions
    phones = ["+919433333331", "+919433333332"]
    db = sessions()
    try:
        for index, phone in enumerate(phones):
            (_, message_id), = seed_inbound(sessions, phone)
            lease = inbound_tasks.claim_next(db, phone, f"inbound-{index}")
            assert lease and lease.message_id == message_id
            _, intent = outbound_outbox.prepare(
                db, task_sequence_id=lease.sequence_id, task_message_id=lease.message_id,
                task_owner_id=lease.owner_id, task_fencing_token=lease.fencing_token,
                phone=lease.phone, provider_account_id=lease.provider_account_id,
                effect_key="reply", body=f"Synthetic {index}", sent_by="bot")
            db.commit()

        barrier = threading.Barrier(2)
        def claim_phone(item):
            phone, owner = item
            session = sessions()
            try:
                barrier.wait(timeout=10)
                return outbound_outbox.claim_next(session, owner, phone=phone)
            finally:
                session.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim_phone, [(phones[0], "out-a"), (phones[1], "out-b")]))
        assert all(claims)
        assert {claim.phone for claim in claims} == set(phones)

        first_claim = claims[0]
        dispatch_db = sessions()
        try:
            # The already-claimed intent cannot be claimed again by the executor.
            assert outbound_outbox.start_sending(dispatch_db, first_claim)
            assert outbound_outbox.finish(dispatch_db, first_claim, success=True,
                                          provider_id="wamid.pg-outbox-ack", provider_status="200")
        finally:
            dispatch_db.close()
        check = sessions()
        try:
            acknowledged = check.query(WhatsAppOutboundIntent).filter_by(intent_id=claims[0].intent_id).one()
            outbound_message = check.query(WhatsAppMessage).filter_by(message_id=claims[0].message_id).one()
            assert acknowledged.state == "ACKNOWLEDGED"
            assert acknowledged.provider_ack_id == "wamid.pg-outbox-ack"
            assert outbound_message.status == "SENT"
        finally:
            check.close()
    finally:
        db.close()


def test_pg_chat_erasure_handles_ready_claimed_and_sending_outbox_states(pg_sessions, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    sessions, _ = pg_sessions
    db = sessions()
    try:
        intents = []
        for index, phone in enumerate(("+919444444441", "+919444444442", "+919444444443")):
            (_, message_id), = seed_inbound(sessions, phone)
            inbound_lease = inbound_tasks.claim_next(db, phone, f"erase-inbound-{index}")
            assert inbound_lease and inbound_lease.message_id == message_id
            outbound_message, intent = outbound_outbox.prepare(
                db, task_sequence_id=inbound_lease.sequence_id, task_message_id=message_id,
                task_owner_id=inbound_lease.owner_id, task_fencing_token=inbound_lease.fencing_token,
                phone=phone, provider_account_id=inbound_lease.provider_account_id,
                effect_key="erase-test", body=f"Synthetic message {index}", sent_by="bot")
            db.commit()
            intents.append((phone, inbound_lease, outbound_message, intent))

        from src.services import retention
        # READY cancellation is atomic with message redaction.
        phone, _, ready_message, ready_intent = intents[0]
        retention.erase(db, phone, "operator@example.test", "synthetic erase", scope=retention.CHAT)
        db.commit()
        db.refresh(ready_intent)
        db.refresh(ready_message)
        assert ready_intent.state == "CANCELLED" and ready_message.body == retention.ERASED

        # CLAIMED work is invalidated and cannot enter SENDING.
        phone, _, claimed_message, claimed_intent = intents[1]
        claimed = outbound_outbox.claim_next(db, "erase-claimed-worker", phone=phone)
        assert claimed and claimed.intent_id == claimed_intent.intent_id
        retention.erase(db, phone, "operator@example.test", "synthetic erase", scope=retention.CHAT)
        db.commit()
        assert not outbound_outbox.start_sending(db, claimed)
        db.refresh(claimed_intent)
        db.refresh(claimed_message)
        assert claimed_intent.state == "CANCELLED" and claimed_message.body == retention.ERASED

        # SENDING cannot be recalled; erasure redacts stored content and expiry quarantines outcome.
        phone, _, sending_message, sending_intent = intents[2]
        sending = outbound_outbox.claim_next(db, "erase-sending-worker", phone=phone)
        assert sending and sending.intent_id == sending_intent.intent_id
        assert outbound_outbox.start_sending(db, sending)
        retention.erase(db, phone, "operator@example.test", "synthetic erase", scope=retention.CHAT)
        db.commit()
        db.refresh(sending_intent)
        db.refresh(sending_message)
        assert sending_intent.state == "SENDING" and sending_message.body == retention.ERASED
        now = datetime.now(timezone.utc) + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 1)
        assert outbound_outbox.recover_expired(db, now=now) == (0, 1)
        db.refresh(sending_intent)
        assert sending_intent.state == "UNCERTAIN"
    finally:
        db.close()
