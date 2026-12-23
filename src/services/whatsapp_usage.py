"""Idempotent operational usage facts; commercial billing is deliberately separate."""
from datetime import datetime, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.models.whatsapp import (WhatsAppAccount, WhatsAppCampaign, WhatsAppCampaignRecipient,
                                 WhatsAppDispatchAttempt, WhatsAppUsageEvent)


def record_dispatch_event(db, dispatch_id: str, usage_type: str, *, occurred_at=None,
                          provider_message_id=None, provider_metadata=None) -> bool:
    """Insert one account-validated dispatch fact; duplicate keys are a no-op.

    Caller owns the transaction. Unique idempotency key resolves concurrent retries.
    """
    dispatch = db.execute(select(WhatsAppDispatchAttempt).where(
        WhatsAppDispatchAttempt.dispatch_id == dispatch_id
    )).scalar_one_or_none()
    if dispatch is None:
        raise ValueError("Usage event requires a persisted dispatch")
    if not dispatch.account_id:
        # A campaign from before accounts were required: it still sends, with no usage fact.
        return False
    if (provider_message_id and dispatch.provider_message_id and
            provider_message_id != dispatch.provider_message_id):
        raise ValueError("Provider message does not match dispatch")
    key = f"dispatch:{dispatch_id}:{usage_type}"
    values = dict(
        event_id=uuid.uuid4().hex, idempotency_key=key, account_id=dispatch.account_id,
        dispatch_id=dispatch_id, provider_message_id=provider_message_id or dispatch.provider_message_id,
        usage_type=usage_type, occurred_at=occurred_at or datetime.now(timezone.utc),
        quantity=1, provider_metadata=provider_metadata,
    )
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        statement = pg_insert(WhatsAppUsageEvent).values(**values).on_conflict_do_nothing(
            index_elements=["idempotency_key"])
    elif dialect == "sqlite":
        statement = sqlite_insert(WhatsAppUsageEvent).values(**values).on_conflict_do_nothing(
            index_elements=["idempotency_key"])
    else:
        raise RuntimeError(f"Unsupported usage-event dialect: {dialect}")
    inserted = db.execute(statement.returning(WhatsAppUsageEvent.event_id)).scalar_one_or_none()
    return inserted is not None


def record_dispatch_status(db, status: dict, *, occurred_at=None) -> bool:
    """Record a provider lifecycle status against its owning account/dispatch."""
    provider_id = status.get("id")
    if not provider_id:
        return False
    dispatch = db.query(WhatsAppDispatchAttempt).filter(
        WhatsAppDispatchAttempt.provider_message_id == provider_id
    ).one_or_none()
    if dispatch is None:
        return False
    stage = (status.get("status") or "").upper()
    usage_type = {"SENT": "ACCEPTED", "DELIVERED": "DELIVERED", "READ": "READ",
                  "FAILED": "PROVIDER_FAILED"}.get(stage)
    if usage_type is None:
        return False
    return record_dispatch_event(
        db, dispatch.dispatch_id, usage_type, occurred_at=occurred_at,
        provider_message_id=provider_id,
        provider_metadata={"provider_status": stage},
    )


def _known_other_message(db, provider_id: str) -> bool:
    # Read by table, not by import: Inbox messages belong to the conversation module.
    from sqlalchemy import text
    if db.execute(text("SELECT 1 FROM whatsapp_messages WHERE provider_message_id = :p"),
                  {"p": provider_id}).first() is not None:
        return True
    return db.query(WhatsAppCampaignRecipient.recipient_id).filter(
        WhatsAppCampaignRecipient.provider_message_id == provider_id).first() is not None


def reconcile_provider_status(db, status: dict, phone_number_id: str | None, *, occurred_at=None) -> bool:
    """Resolve an uncertain send only from a signed, account-bound provider status.

    A message ID already attached to a dispatch is authoritative. Otherwise a
    status can resolve exactly one uncertain dispatch matching the verified
    account's recipient phone. Ambiguous or missing matches remain quarantined.
    """
    provider_id = status.get("id")
    stage = (status.get("status") or "").upper()
    if not provider_id or stage not in {"SENT", "DELIVERED", "READ", "FAILED"}:
        return False
    account = db.query(WhatsAppAccount).filter(
        WhatsAppAccount.phone_number_id == phone_number_id
    ).one_or_none()
    if account is None:
        return False
    dispatch = db.query(WhatsAppDispatchAttempt).filter(
        WhatsAppDispatchAttempt.provider_message_id == provider_id,
        WhatsAppDispatchAttempt.account_id == account.account_id,
    ).with_for_update().one_or_none()
    if dispatch is None and _known_other_message(db, provider_id):
        # The status is for a message we already know (an Inbox/bot message, or
        # another campaign send to the same person): it says nothing about the
        # uncertain campaign send, so the phone fallback below must not use it.
        return False
    if dispatch is None:
        phone = str(status.get("recipient_id") or "")
        candidates = (db.query(WhatsAppDispatchAttempt)
                     .join(WhatsAppCampaignRecipient,
                           WhatsAppCampaignRecipient.recipient_id == WhatsAppDispatchAttempt.recipient_id)
                     .filter(WhatsAppDispatchAttempt.account_id == account.account_id,
                             WhatsAppDispatchAttempt.state == "DELIVERY_UNCERTAIN",
                             WhatsAppCampaignRecipient.phone == phone)
                     .with_for_update(of=WhatsAppDispatchAttempt).limit(2).all())
        if len(candidates) != 1:
            # A concurrent reconciler may have won while this transaction waited
            # on the row lock. Re-read by the authoritative provider ID.
            dispatch = db.query(WhatsAppDispatchAttempt).filter(
                WhatsAppDispatchAttempt.provider_message_id == provider_id,
                WhatsAppDispatchAttempt.account_id == account.account_id,
            ).with_for_update().one_or_none()
            if dispatch is None:
                return False
        else:
            dispatch = candidates[0]
            dispatch.provider_message_id = provider_id
            dispatch.provider_status = stage
            dispatch.provider_code = None
            dispatch.state = "ACCEPTED" if stage in {"SENT", "DELIVERED", "READ"} else "FAILED"
            dispatch.completed_at = occurred_at or datetime.now(timezone.utc)
    if dispatch.account_id != account.account_id:
        return False
    recipient = db.query(WhatsAppCampaignRecipient).filter(
        WhatsAppCampaignRecipient.recipient_id == dispatch.recipient_id
    ).with_for_update().one_or_none()
    if recipient is None:
        return False
    event_recipient = "".join(ch for ch in str(status.get("recipient_id") or "") if ch.isdigit())
    expected_recipient = "".join(ch for ch in str(recipient.phone or "") if ch.isdigit())
    if event_recipient and expected_recipient and event_recipient[-10:] != expected_recipient[-10:]:
        return False
    at = occurred_at or datetime.now(timezone.utc)
    rank = {"SENT": 1, "DELIVERED": 2, "READ": 3}
    if stage == "FAILED":
        if recipient.status not in {"DELIVERED", "READ"}:
            recipient.status = "FAILED"
            recipient.failure_code = "PROVIDER_DELIVERY_FAILED"
            recipient.reason = "Provider reported message delivery failure"
            recipient.failed_at = recipient.failed_at or at
    elif (recipient.status != "FAILED" or recipient.failure_code == "DELIVERY_UNCERTAIN") and \
            rank.get(stage, 0) > rank.get(recipient.status, 0):
        was_uncertain_failure = recipient.failure_code == "DELIVERY_UNCERTAIN"
        recipient.status = stage
        recipient.failure_code = None
        recipient.reason = None
        recipient.failed_at = None
        if was_uncertain_failure:
            campaign = db.get(WhatsAppCampaign, recipient.campaign_id)
            if campaign is not None:
                campaign.failed_count = max(0, (campaign.failed_count or 0) - 1)
                campaign.successful_count = (campaign.successful_count or 0) + 1
        if stage == "SENT":
            recipient.sent_at = recipient.sent_at or at
        elif stage == "DELIVERED":
            recipient.sent_at = recipient.sent_at or at
            recipient.delivered_at = recipient.delivered_at or at
        elif stage == "READ":
            recipient.sent_at = recipient.sent_at or at
            recipient.delivered_at = recipient.delivered_at or at
            recipient.read_at = recipient.read_at or at
    usage_type = {"SENT": "ACCEPTED", "DELIVERED": "DELIVERED", "READ": "READ",
                  "FAILED": "PROVIDER_FAILED"}[stage]
    record_dispatch_event(db, dispatch.dispatch_id, usage_type, occurred_at=at,
                          provider_message_id=provider_id,
                          provider_metadata={"provider_status": stage})
    return True
