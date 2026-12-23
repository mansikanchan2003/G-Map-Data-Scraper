from datetime import datetime, timezone

from src.models.whatsapp import WhatsAppDispatchAttempt, WhatsAppUsageEvent
from src.services.whatsapp_usage import (record_dispatch_event, record_dispatch_status,
                                         reconcile_provider_status)


def _attempt(db, state="PREPARED", provider_message_id=None):
    row = WhatsAppDispatchAttempt(
        dispatch_id="usage-dispatch", idempotency_key="rec-test:usage",
        campaign_id="camp-test", recipient_id="rec-test", account_id="acct-test",
        attempt_number=1, state=state, provider_message_id=provider_message_id,
    )
    db.add(row)
    db.commit()
    return row


def test_usage_facts_are_account_scoped_and_idempotent(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        _attempt(db)
        at = datetime(2026, 12, 19, tzinfo=timezone.utc)
        assert record_dispatch_event(db, "usage-dispatch", "ATTEMPTED", occurred_at=at)
        db.commit()
        assert not record_dispatch_event(db, "usage-dispatch", "ATTEMPTED", occurred_at=at)
        assert record_dispatch_event(db, "usage-dispatch", "UNCERTAIN", occurred_at=at)
        db.commit()
        events = db.query(WhatsAppUsageEvent).order_by(WhatsAppUsageEvent.usage_type).all()
        assert len(events) == 2
        assert all(event.account_id == "acct-test" and event.quantity == 1 for event in events)
        assert {event.usage_type for event in events} == {"ATTEMPTED", "UNCERTAIN"}
    finally:
        db.close()


def test_provider_status_replay_adds_single_delivery_fact(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        _attempt(db, state="ACCEPTED", provider_message_id="wamid.synthetic")
        event = {"id": "wamid.synthetic", "status": "delivered"}
        assert record_dispatch_status(db, event)
        db.commit()
        assert not record_dispatch_status(db, event)
        db.commit()
        rows = db.query(WhatsAppUsageEvent).all()
        assert len(rows) == 1
        assert rows[0].usage_type == "DELIVERED"
        assert rows[0].dispatch_id == "usage-dispatch"
        assert rows[0].provider_message_id == "wamid.synthetic"
        assert rows[0].account_id == "acct-test"
    finally:
        db.close()


def test_failed_attempt_and_unknown_delivery_are_not_delivery_success(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        _attempt(db, state="FAILED")
        assert record_dispatch_event(db, "usage-dispatch", "REJECTED")
        db.commit()
        rows = db.query(WhatsAppUsageEvent).all()
        assert [row.usage_type for row in rows] == ["REJECTED"]
        assert not any(row.usage_type in {"DELIVERED", "READ"} for row in rows)
    finally:
        db.close()


def test_signed_account_evidence_resolves_uncertain_attempt_and_delayed_events_do_not_regress(
        whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        _attempt(db, state="DELIVERY_UNCERTAIN")
        rec = db.get(__import__("src.models.whatsapp", fromlist=["WhatsAppCampaignRecipient"])
                     .WhatsAppCampaignRecipient, "rec-test")
        rec.status = "FAILED"
        rec.failure_code = "DELIVERY_UNCERTAIN"
        rec.reason = "Reconciliation required"
        db.commit()
        evidence = {"id": "wamid.recovered", "status": "read", "recipient_id": "+919888888888"}
        assert not reconcile_provider_status(db, evidence, "wrong-account")
        assert reconcile_provider_status(db, evidence, "phone-id-test")
        db.commit()
        attempt = db.get(WhatsAppDispatchAttempt, "usage-dispatch")
        assert attempt.state == "ACCEPTED"
        assert attempt.provider_message_id == "wamid.recovered"
        assert rec.status == "READ"
        assert rec.read_at and rec.delivered_at and rec.sent_at
        assert reconcile_provider_status(db, evidence, "phone-id-test")  # Replay is accepted but idempotent.
        delayed = {**evidence, "status": "sent"}
        assert reconcile_provider_status(db, delayed, "phone-id-test")
        db.commit()
        assert rec.status == "READ"
        events = db.query(WhatsAppUsageEvent).all()
        assert {row.usage_type for row in events} == {"READ", "ACCEPTED"}
        assert len(events) == 2
    finally:
        db.close()
