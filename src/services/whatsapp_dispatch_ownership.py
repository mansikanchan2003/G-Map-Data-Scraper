"""Atomic ownership primitives for PREPARED WhatsApp dispatch attempts.

Each operation is one conditional UPDATE inside a database transaction. Row count
is the ownership decision; callers must not infer ownership from a prior read.
The monotonically increasing fencing token invalidates work from reclaimed owners.
"""
from datetime import datetime, timedelta, timezone
import uuid

from sqlalchemy import and_, func, or_, update
from sqlalchemy.orm import Session

from src.models.whatsapp import WhatsAppDispatchAttempt


def _utc(value: datetime | None) -> datetime:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("Ownership timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def claim_attempt(db: Session, dispatch_id: str, owner_id: str, *, now: datetime | None = None,
                  lease_for: timedelta = timedelta(seconds=30)) -> int | None:
    """Claim an unowned/expired PREPARED attempt; return its new fencing token.

    Null ownership fields are accepted only as the complete historical/unclaimed
    shape. Partial legacy ownership is rejected. Commit makes the reservation durable.
    """
    if not owner_id or len(owner_id) > 64:
        raise ValueError("owner_id must contain 1..64 characters")
    now = _utc(now)
    if lease_for.total_seconds() <= 0:
        raise ValueError("lease_for must be positive")
    row = WhatsAppDispatchAttempt
    fully_unowned = and_(row.worker_owner_id.is_(None), row.lease_expires_at.is_(None))
    expired_owned = and_(row.worker_owner_id.is_not(None), row.lease_expires_at <= now)
    result = db.execute(
        update(row).where(
            row.dispatch_id == dispatch_id,
            row.state == "PREPARED",
            or_(fully_unowned, expired_owned),
        ).values(
            worker_owner_id=owner_id,
            lease_expires_at=now + lease_for,
            fencing_token=func.coalesce(row.fencing_token, 0) + 1,
        )
    )
    db.commit()
    if result.rowcount != 1:
        return None
    return db.query(row.fencing_token).filter(row.dispatch_id == dispatch_id).scalar()


def renew_lease(db: Session, dispatch_id: str, owner_id: str, fencing_token: int, *,
                now: datetime | None = None,
                lease_for: timedelta = timedelta(seconds=30)) -> bool:
    now = _utc(now)
    if lease_for.total_seconds() <= 0:
        raise ValueError("lease_for must be positive")
    row = WhatsAppDispatchAttempt
    result = db.execute(update(row).where(
        row.dispatch_id == dispatch_id, row.state == "PREPARED",
        row.worker_owner_id == owner_id, row.fencing_token == fencing_token,
        row.lease_expires_at > now,
    ).values(lease_expires_at=now + lease_for))
    db.commit()
    return result.rowcount == 1


def release_claim(db: Session, dispatch_id: str, owner_id: str, fencing_token: int, *,
                  now: datetime | None = None) -> bool:
    _utc(now)
    row = WhatsAppDispatchAttempt
    result = db.execute(update(row).where(
        row.dispatch_id == dispatch_id, row.state == "PREPARED",
        row.worker_owner_id == owner_id, row.fencing_token == fencing_token,
    ).values(worker_owner_id=None, lease_expires_at=None))
    db.commit()
    return result.rowcount == 1


def validate_owner(db: Session, dispatch_id: str, owner_id: str, fencing_token: int, *,
                   now: datetime | None = None) -> bool:
    now = _utc(now)
    row = WhatsAppDispatchAttempt
    valid = db.query(row.dispatch_id).filter(
        row.dispatch_id == dispatch_id, row.state == "PREPARED",
        row.worker_owner_id == owner_id, row.fencing_token == fencing_token,
        row.lease_expires_at > now,
    ).first() is not None
    return valid


def transition_to_sending(db: Session, dispatch_id: str, owner_id: str, fencing_token: int, *,
                          now: datetime | None = None) -> bool:
    """Atomically fence and durably transition PREPARED to SENDING before I/O."""
    now = _utc(now)
    row = WhatsAppDispatchAttempt
    result = db.execute(update(row).where(
        row.dispatch_id == dispatch_id, row.state == "PREPARED",
        row.worker_owner_id == owner_id, row.fencing_token == fencing_token,
        row.lease_expires_at > now,
    ).values(state="SENDING", sending_at=now))
    db.commit()
    return result.rowcount == 1


def recover_expired_prepared_attempts(db: Session, campaign_id: str, *,
                                     now: datetime | None = None) -> int:
    """Mark expired, provably owned PREPARED attempts safely retryable.

    A PREPARED attempt is before provider I/O by the dispatch invariant. Recovery
    first wins the expired lease atomically (advancing its fence), then conditionally
    closes that exact generation as FAILED. Null-lease historical rows are left
    untouched because their activity cannot be established safely.
    """
    now = _utc(now)
    row = WhatsAppDispatchAttempt
    ids = [value for (value,) in db.query(row.dispatch_id).filter(
        row.campaign_id == campaign_id, row.state == "PREPARED",
        row.worker_owner_id.is_not(None), row.lease_expires_at.is_not(None),
        row.lease_expires_at <= now,
    ).all()]
    recovered = 0
    from src.models.whatsapp import WhatsAppCampaignRecipient
    for dispatch_id in ids:
        owner = "recovery-" + uuid.uuid4().hex
        token = claim_attempt(db, dispatch_id, owner, now=now)
        if token is None:
            continue
        result = db.execute(update(row).where(
            row.dispatch_id == dispatch_id, row.campaign_id == campaign_id,
            row.state == "PREPARED", row.worker_owner_id == owner,
            row.fencing_token == token, row.lease_expires_at > now,
        ).values(state="FAILED", provider_code="INTERRUPTED_BEFORE_SEND",
                 completed_at=now, worker_owner_id=None, lease_expires_at=None))
        if result.rowcount != 1:
            db.rollback()
            continue
        recipient_id = db.query(row.recipient_id).filter(row.dispatch_id == dispatch_id).scalar()
        db.execute(update(WhatsAppCampaignRecipient).where(
            WhatsAppCampaignRecipient.recipient_id == recipient_id,
            WhatsAppCampaignRecipient.status.in_(("PROCESSING", "PENDING")),
        ).values(status="PENDING", failure_code=None, reason=None, failed_at=None))
        db.commit()
        recovered += 1
    return recovered
