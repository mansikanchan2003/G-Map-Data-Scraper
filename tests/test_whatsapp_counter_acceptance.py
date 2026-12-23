"""Campaign counter/source-of-truth acceptance on isolated SQL databases."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from starlette.requests import Request

from src.models.whatsapp import (
    WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppDispatchAttempt,
    WhatsAppUsageEvent,
)
from src.services.whatsapp_dispatch_ownership import recover_expired_prepared_attempts
from src.services.whatsapp_service import WhatsAppCampaignService
from src.services.whatsapp_usage import record_dispatch_event, reconcile_provider_status


@pytest.mark.parametrize(
    "responses,expected_calls,expected_success,expected_failed,expected_attempts,expected_usage",
    [
        ([(True, "wamid.ok", "200", None, None)], 1, 1, 0, 1,
         {"ATTEMPTED": 1, "ACCEPTED": 1}),
        ([(False, None, "400", "Bad Request", None)], 1, 0, 1, 1,
         {"ATTEMPTED": 1, "REJECTED": 1}),
        ([(False, None, "401", "Unauthorized", None)], 1, 0, 1, 1,
         {"ATTEMPTED": 1, "REJECTED": 1}),
        ([(False, None, "500", "Server Error", None),
          (True, "wamid.retry", "200", None, None)], 2, 1, 0, 2,
         {"ATTEMPTED": 2, "REJECTED": 1, "ACCEPTED": 1}),
        ([(False, None, code, "Transient", None) for code in ("503", "429", "503", "502")],
         4, 0, 1, 4, {"ATTEMPTED": 4, "REJECTED": 4}),
        ([(False, None, None, "timeout", None)], 1, 0, 1, 1,
         {"ATTEMPTED": 1, "UNCERTAIN": 1}),
    ],
)
def test_dispatch_counter_matrix_counts_recipients_once(
        whatsapp_campaign_db, responses, expected_calls, expected_success, expected_failed,
        expected_attempts, expected_usage):
    _, sessions = whatsapp_campaign_db
    provider = Mock()
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.side_effect = responses
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider), \
         patch("src.services.whatsapp_service.time.sleep"):
        WhatsAppCampaignService(None).execute_campaign("camp-test")

    assert provider.send_template_message.call_count == expected_calls
    db = sessions()
    try:
        campaign = db.get(WhatsAppCampaign, "camp-test")
        recipients = db.query(WhatsAppCampaignRecipient).filter_by(campaign_id="camp-test").all()
        attempts = db.query(WhatsAppDispatchAttempt).filter_by(campaign_id="camp-test").all()
        events = db.query(WhatsAppUsageEvent).filter_by(account_id="acct-test").all()
        event_counts = {kind: sum(row.usage_type == kind for row in events)
                        for kind in {row.usage_type for row in events}}

        assert campaign.total_contacts == len(recipients) == 1
        assert campaign.successful_count == expected_success == sum(r.status in {"SENT", "DELIVERED", "READ"} for r in recipients)
        assert campaign.failed_count == expected_failed == sum(r.status == "FAILED" for r in recipients)
        assert campaign.pending_count == sum(r.status in {"PENDING", "PROCESSING"} for r in recipients) == 0
        assert len(attempts) == expected_attempts
        assert len({a.recipient_id for a in attempts}) <= campaign.total_contacts
        assert event_counts == expected_usage
        assert all(row.account_id == "acct-test" for row in events)
        if expected_success == 0:
            assert not any(row.usage_type in {"DELIVERED", "READ"} for row in events)
        if expected_usage.get("UNCERTAIN"):
            assert recipients[0].failure_code == "DELIVERY_UNCERTAIN"
    finally:
        db.close()


def test_expired_prepared_recovery_does_not_count_an_unsent_attempt(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    now = datetime.now(timezone.utc)
    db = sessions()
    try:
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        recipient.status = "PROCESSING"
        db.add(WhatsAppDispatchAttempt(
            dispatch_id="prepared-crash", idempotency_key="rec-test:1", campaign_id="camp-test",
            recipient_id="rec-test", account_id="acct-test", attempt_number=1, state="PREPARED",
            worker_owner_id="crashed-worker", lease_expires_at=now - timedelta(seconds=1),
            fencing_token=1,
        ))
        db.commit()
        assert recover_expired_prepared_attempts(db, "camp-test", now=now) == 1
        assert recover_expired_prepared_attempts(db, "camp-test", now=now + timedelta(seconds=1)) == 0
        db.expire_all()
        campaign = db.get(WhatsAppCampaign, "camp-test")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        assert (campaign.successful_count, campaign.failed_count, campaign.pending_count) == (0, 0, 1)
        assert recipient.status == "PENDING"
        assert db.query(WhatsAppUsageEvent).count() == 0
    finally:
        db.close()


def _request(campaign_id):
    return Request({"type": "http", "method": "POST", "path": f"/api/v1/whatsapp/campaigns/{campaign_id}/resume",
                    "headers": [], "state": {"demo": False}})


def test_interrupted_sending_resume_quarantines_and_counts_once(whatsapp_campaign_db, monkeypatch):
    from src.routers.whatsapp import resume_campaign
    _, sessions = whatsapp_campaign_db
    now = datetime.now(timezone.utc)
    db = sessions()
    try:
        campaign = db.get(WhatsAppCampaign, "camp-test")
        campaign.status = "FAILED"
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        recipient.status = "PROCESSING"
        dispatch = WhatsAppDispatchAttempt(
            dispatch_id="sending-crash", idempotency_key="rec-test:1", campaign_id="camp-test",
            recipient_id="rec-test", account_id="acct-test", attempt_number=1, state="SENDING",
            worker_owner_id="interrupted-worker", fencing_token=1, sending_at=now,
        )
        db.add(dispatch)
        db.commit()
        monkeypatch.setattr(WhatsAppCampaignService, "execute_campaign", lambda *_args: None)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                resume_campaign("camp-test", BackgroundTasks(), _request("camp-test"), db)
            assert exc.value.status_code == 400
            db.expire_all()

        campaign = db.get(WhatsAppCampaign, "camp-test")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        dispatch = db.get(WhatsAppDispatchAttempt, "sending-crash")
        events = db.query(WhatsAppUsageEvent).all()
        assert dispatch.state == "DELIVERY_UNCERTAIN"
        assert recipient.status == "FAILED" and recipient.failure_code == "DELIVERY_UNCERTAIN"
        assert (campaign.successful_count, campaign.failed_count, campaign.pending_count) == (0, 1, 0)
        assert [row.usage_type for row in events] == ["UNCERTAIN"]
        assert events[0].account_id == "acct-test" and events[0].dispatch_id == dispatch.dispatch_id
    finally:
        db.close()


def test_reconciliation_repairs_uncertain_counter_once_and_keeps_status_monotonic(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    now = datetime.now(timezone.utc)
    db = sessions()
    try:
        campaign = db.get(WhatsAppCampaign, "camp-test")
        campaign.status = "FAILED"
        campaign.pending_count = 0
        campaign.failed_count = 1
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        recipient.status = "FAILED"
        recipient.failure_code = "DELIVERY_UNCERTAIN"
        recipient.reason = "Reconciliation required"
        dispatch = WhatsAppDispatchAttempt(
            dispatch_id="uncertain-reconcile", idempotency_key="rec-test:reconcile",
            campaign_id="camp-test", recipient_id="rec-test", account_id="acct-test",
            attempt_number=1, state="DELIVERY_UNCERTAIN",
        )
        db.add(dispatch)
        db.flush()
        record_dispatch_event(db, dispatch.dispatch_id, "UNCERTAIN", occurred_at=now)
        db.commit()

        evidence = {"id": "wamid.reconciled", "status": "read", "recipient_id": recipient.phone}
        assert reconcile_provider_status(db, evidence, "phone-id-test", occurred_at=now)
        db.commit()
        for stage in ("delivered", "sent", "read"):
            assert reconcile_provider_status(db, {**evidence, "status": stage},
                                             "phone-id-test", occurred_at=now)
            db.commit()
        assert not reconcile_provider_status(db, evidence, "wrong-account", occurred_at=now)

        db.expire_all()
        campaign = db.get(WhatsAppCampaign, "camp-test")
        recipient = db.get(WhatsAppCampaignRecipient, "rec-test")
        dispatch = db.get(WhatsAppDispatchAttempt, "uncertain-reconcile")
        events = db.query(WhatsAppUsageEvent).filter_by(dispatch_id=dispatch.dispatch_id).all()
        assert (campaign.successful_count, campaign.failed_count, campaign.pending_count) == (1, 0, 0)
        assert recipient.status == "READ" and recipient.failure_code is None
        assert dispatch.state == "ACCEPTED" and dispatch.provider_status == "READ"
        assert {event.usage_type for event in events} == {"UNCERTAIN", "ACCEPTED", "DELIVERED", "READ"}
        assert len(events) == 4 and all(event.account_id == "acct-test" for event in events)
    finally:
        db.close()
