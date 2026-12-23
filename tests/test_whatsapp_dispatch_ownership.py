from datetime import datetime, timedelta, timezone

from src.models.whatsapp import WhatsAppDispatchAttempt
from src.services.whatsapp_dispatch_ownership import (
    claim_attempt, release_claim, renew_lease, transition_to_sending, validate_owner,
    recover_expired_prepared_attempts,
)


NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _prepared(sessions, **ownership):
    db = sessions()
    try:
        values = {"state": "PREPARED", **ownership}
        attempt = WhatsAppDispatchAttempt(
            dispatch_id="dispatch-test", idempotency_key="rec-test:1",
            campaign_id="camp-test", recipient_id="rec-test", account_id="acct-test",
            attempt_number=1, **values,
        )
        db.add(attempt)
        db.commit()
    finally:
        db.close()


def test_claim_lease_reclaim_fencing_and_release(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions)
    first = sessions()
    second = sessions()
    try:
        token1 = claim_attempt(first, "dispatch-test", "worker-a", now=NOW,
                               lease_for=timedelta(seconds=10))
        assert token1 == 1
        assert claim_attempt(second, "dispatch-test", "worker-b", now=NOW) is None
        assert validate_owner(first, "dispatch-test", "worker-a", token1, now=NOW)
        assert renew_lease(first, "dispatch-test", "worker-a", token1, now=NOW,
                           lease_for=timedelta(seconds=20))
        assert not validate_owner(second, "dispatch-test", "worker-a", token1,
                                  now=NOW + timedelta(seconds=21))

        token2 = claim_attempt(second, "dispatch-test", "worker-b",
                               now=NOW + timedelta(seconds=21))
        assert token2 == 2
        assert not renew_lease(first, "dispatch-test", "worker-a", token1,
                               now=NOW + timedelta(seconds=22))
        assert not release_claim(first, "dispatch-test", "worker-a", token1,
                                 now=NOW + timedelta(seconds=22))
        assert validate_owner(second, "dispatch-test", "worker-b", token2,
                              now=NOW + timedelta(seconds=22))
        assert release_claim(second, "dispatch-test", "worker-b", token2,
                             now=NOW + timedelta(seconds=22))
        assert claim_attempt(first, "dispatch-test", "worker-a",
                             now=NOW + timedelta(seconds=23)) == 3
    finally:
        first.close()
        second.close()


def test_historical_null_ownership_can_be_claimed_but_is_not_preowned(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions)
    db = sessions()
    try:
        assert not validate_owner(db, "dispatch-test", "worker-a", 1, now=NOW)
        token = claim_attempt(db, "dispatch-test", "worker-a", now=NOW)
        assert token == 1
        assert validate_owner(db, "dispatch-test", "worker-a", token, now=NOW)
    finally:
        db.close()


def test_claim_rejects_non_prepared_attempt(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions, state="SENDING")
    db = sessions()
    try:
        assert claim_attempt(db, "dispatch-test", "worker-a", now=NOW) is None
    finally:
        db.close()


def test_fenced_transition_to_sending_is_atomic_and_requires_live_owner(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions)
    db = sessions()
    try:
        token = claim_attempt(db, "dispatch-test", "worker-a", now=NOW,
                             lease_for=timedelta(seconds=10))
        assert token == 1
        assert not transition_to_sending(db, "dispatch-test", "worker-a", token + 1, now=NOW)
        assert not transition_to_sending(db, "dispatch-test", "worker-a", token,
                                         now=NOW + timedelta(seconds=10))
        assert transition_to_sending(db, "dispatch-test", "worker-a", token, now=NOW)
        assert not transition_to_sending(db, "dispatch-test", "worker-a", token, now=NOW)
    finally:
        db.close()


def test_recovery_retains_active_and_reclaims_expired_prepared_idempotently(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions)
    db = sessions()
    try:
        old_token = claim_attempt(db, "dispatch-test", "worker-old", now=NOW,
                                  lease_for=timedelta(seconds=10))
        recipient = db.get(__import__("src.models.whatsapp", fromlist=["WhatsAppCampaignRecipient"])
                           .WhatsAppCampaignRecipient, "rec-test")
        recipient.status = "PROCESSING"
        db.commit()
        assert recover_expired_prepared_attempts(db, "camp-test", now=NOW + timedelta(seconds=5)) == 0
        assert recover_expired_prepared_attempts(db, "camp-test", now=NOW + timedelta(seconds=11)) == 1
        recovered = db.get(WhatsAppDispatchAttempt, "dispatch-test")
        assert recovered.state == "FAILED"
        assert recovered.provider_code == "INTERRUPTED_BEFORE_SEND"
        assert recovered.fencing_token == old_token + 1
        assert recovered.worker_owner_id is None and recovered.lease_expires_at is None
        assert recipient.status == "PENDING"
        assert recover_expired_prepared_attempts(db, "camp-test", now=NOW + timedelta(seconds=12)) == 0
    finally:
        db.close()


def test_recovery_leaves_null_lease_history_and_sending_untouched(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    _prepared(sessions)
    db = sessions()
    try:
        assert recover_expired_prepared_attempts(db, "camp-test", now=NOW) == 0
        attempt = db.get(WhatsAppDispatchAttempt, "dispatch-test")
        attempt.state = "SENDING"
        attempt.worker_owner_id = "old-worker"
        attempt.lease_expires_at = NOW - timedelta(seconds=1)
        db.commit()
        assert recover_expired_prepared_attempts(db, "camp-test", now=NOW) == 0
        assert attempt.state == "SENDING"
    finally:
        db.close()
