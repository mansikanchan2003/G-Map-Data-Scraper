"""Gated, conservative outbox foundation for authorized inbound WhatsApp replies.

The caller prepares an intent in its business transaction. Provider I/O is only
allowed after READY -> CLAIMED -> SENDING has been committed by this module.
Expired CLAIMED work is safe to release; expired SENDING work is uncertain and
is never automatically replayed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
import socket
import uuid
from typing import Callable, Optional

from sqlalchemy import exists
from sqlalchemy.orm import Session, aliased

from src.models.inbox import (
    WhatsAppConversation,
    WhatsAppInboundEffect,
    WhatsAppInboundTask,
    WhatsAppMessage,
    WhatsAppOutboundIntent,
)

LEASE_SECONDS = 120
ENABLED_ENV = "INBOUND_WHATSAPP_OUTBOX_ENABLED"
_DISPATCH_KINDS = {"text", "buttons", "list", "link"}


class OutboxDisabled(RuntimeError):
    pass


@dataclass(frozen=True)
class OutboundLease:
    sequence_id: int
    intent_id: str
    message_id: str
    phone: str
    owner_id: str
    fencing_token: int


@dataclass(frozen=True)
class InboundTaskContext:
    """Verified active inbound lease passed only by the durable task runner."""
    sequence_id: int
    message_id: str
    phone: str
    provider_account_id: Optional[str]
    owner_id: str
    fencing_token: int


def enabled() -> bool:
    """The new execution path is opt-in and remains off unless explicitly set."""
    return os.environ.get(ENABLED_ENV, "").strip().lower() in {"1", "true", "yes"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lease_is_live(lease_expires_at: Optional[datetime], at: datetime) -> bool:
    if lease_expires_at is None:
        return False
    expiry = lease_expires_at if lease_expires_at.tzinfo else lease_expires_at.replace(tzinfo=timezone.utc)
    comparison = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return expiry > comparison


def _validate_dispatch(dispatch_kind: str, body: str, payload, dispatch_options: Optional[dict]) -> None:
    if not isinstance(body, str) or not isinstance(dispatch_options, (dict, type(None))):
        raise ValueError("outbound dispatch data is invalid")
    if dispatch_kind == "text" and (payload is not None or dispatch_options is not None):
        raise ValueError("text dispatch cannot include payload options")
    if dispatch_kind == "buttons" and (
        not isinstance(payload, list) or not 1 <= len(payload) <= 3 or dispatch_options is not None or
        any(not isinstance(item, dict) or not isinstance(item.get("id"), str) or
            not isinstance(item.get("title"), str) for item in payload)
    ):
        raise ValueError("button dispatch payload is invalid")
    if dispatch_kind == "list" and (
        not isinstance(payload, list) or not 1 <= len(payload) <= 10 or
        set(dispatch_options or {}).difference({"button"}) or
        (dispatch_options and (not isinstance(dispatch_options.get("button"), str) or
                               len(dispatch_options["button"]) > 20)) or
        any(not isinstance(item, dict) or not isinstance(item.get("id"), str) or
            not isinstance(item.get("title"), str) for item in payload)
    ):
        raise ValueError("list dispatch payload is invalid")
    if dispatch_kind == "link" and (
        not isinstance(payload, dict) or not isinstance(payload.get("text"), str) or
        not isinstance(payload.get("url"), str) or not payload.get("text") or not payload.get("url") or
        dispatch_options is not None
    ):
        raise ValueError("link dispatch payload is invalid")


def prepare(
    db: Session,
    *,
    task_sequence_id: int,
    task_message_id: str,
    task_owner_id: str,
    task_fencing_token: int,
    phone: str,
    provider_account_id: Optional[str],
    effect_key: str,
    body: str,
    sent_by: str,
    dispatch_kind: str = "text",
    payload: Optional[dict | list] = None,
    dispatch_options: Optional[dict] = None,
    now: Optional[datetime] = None,
) -> tuple[WhatsAppMessage, WhatsAppOutboundIntent]:
    """Add queued message+intent to the caller's transaction; never commits."""
    if not enabled():
        raise OutboxDisabled(f"{ENABLED_ENV} is disabled")
    if dispatch_kind not in _DISPATCH_KINDS:
        raise ValueError("unsupported outbox dispatch kind")
    _validate_dispatch(dispatch_kind, body, payload, dispatch_options)
    if not effect_key or len(effect_key) > 120:
        raise ValueError("effect_key must contain 1 to 120 characters")
    if not provider_account_id:
        raise ValueError("outbound intent requires an inbound provider account association")
    at = now or _now()
    task = (db.query(WhatsAppInboundTask)
            .filter(WhatsAppInboundTask.sequence_id == task_sequence_id,
                    WhatsAppInboundTask.message_id == task_message_id,
                    WhatsAppInboundTask.phone == phone,
                    WhatsAppInboundTask.provider_account_id == provider_account_id,
                    WhatsAppInboundTask.status == "PROCESSING",
                    WhatsAppInboundTask.owner_id == task_owner_id,
                    WhatsAppInboundTask.fencing_token == task_fencing_token,
                    WhatsAppInboundTask.lease_expires_at > at)
            .with_for_update().one_or_none())
    if task is None or not _lease_is_live(task.lease_expires_at, now or _now()):
        raise ValueError("outbound intent does not match an active inbound lease")
    if db.query(WhatsAppConversation.phone).filter_by(phone=phone).first() is None:
        raise ValueError("outbound intent conversation is missing")

    existing = (db.query(WhatsAppOutboundIntent)
                .filter_by(task_message_id=task_message_id, effect_key=effect_key).one_or_none())
    if existing is not None:
        existing_message = db.get(WhatsAppMessage, existing.message_id)
        message_kind = "buttons" if dispatch_kind == "list" else dispatch_kind
        if (existing_message is None or existing.phone != phone or
                existing.provider_account_id != provider_account_id or
                existing.task_sequence_id != task_sequence_id or existing.dispatch_kind != dispatch_kind or
                existing_message.kind != message_kind or existing_message.sent_by != sent_by or
                existing_message.body != body or existing_message.payload != payload or
                existing.dispatch_options != dispatch_options):
            raise ValueError("outbound effect key was reused with different content")
        return existing_message, existing

    message = WhatsAppMessage(
        message_id=uuid.uuid4().hex, phone=phone, direction="OUT",
        kind="buttons" if dispatch_kind == "list" else dispatch_kind,
        body=body, payload=payload, status="QUEUED", sent_by=sent_by, created_at=at,
    )
    intent = WhatsAppOutboundIntent(
        intent_id=uuid.uuid4().hex, task_sequence_id=task_sequence_id,
        task_message_id=task_message_id, phone=phone, provider_account_id=provider_account_id,
        effect_key=effect_key, message_id=message.message_id, dispatch_kind=dispatch_kind,
        dispatch_options=dispatch_options, state="READY", created_at=at,
    )
    db.add_all([message, intent])
    conversation = db.query(WhatsAppConversation).filter_by(phone=phone).one()
    conversation.last_message_at = at
    db.flush()
    return message, intent


def claim_next(db: Session, owner_id: str, *, phone: Optional[str] = None,
               now: Optional[datetime] = None) -> Optional[OutboundLease]:
    """Claim the oldest unblocked READY intent with a DB compare-and-swap."""
    if not enabled():
        raise OutboxDisabled(f"{ENABLED_ENV} is disabled")
    at = now or _now()
    earlier = aliased(WhatsAppOutboundIntent)
    released = aliased(WhatsAppInboundTask)
    unfinished_prior = exists().where(
        earlier.phone == WhatsAppOutboundIntent.phone,
        earlier.sequence_id < WhatsAppOutboundIntent.sequence_id,
        earlier.state.notin_(["ACKNOWLEDGED", "REJECTED", "CANCELLED"]),
        # Replies of a task an operator released no longer hold later ones.
        ~exists().where(
            released.sequence_id == earlier.task_sequence_id,
            released.status == "RELEASED",
        ),
    )
    query = db.query(WhatsAppOutboundIntent).filter(
        WhatsAppOutboundIntent.state == "READY", ~unfinished_prior)
    if phone is not None:
        query = query.filter(WhatsAppOutboundIntent.phone == phone)
    candidate = query.order_by(WhatsAppOutboundIntent.sequence_id).first()
    if candidate is None:
        return None
    fence = candidate.fencing_token + 1
    changed = (db.query(WhatsAppOutboundIntent)
               .filter(WhatsAppOutboundIntent.sequence_id == candidate.sequence_id,
                       WhatsAppOutboundIntent.state == "READY",
                       WhatsAppOutboundIntent.fencing_token == candidate.fencing_token)
               .update({WhatsAppOutboundIntent.state: "CLAIMED",
                        WhatsAppOutboundIntent.owner_id: owner_id,
                        WhatsAppOutboundIntent.fencing_token: fence,
                        WhatsAppOutboundIntent.attempt_count: WhatsAppOutboundIntent.attempt_count + 1,
                        WhatsAppOutboundIntent.lease_expires_at: at + timedelta(seconds=LEASE_SECONDS)},
                       synchronize_session=False))
    db.commit()
    if changed != 1:
        return None
    return OutboundLease(candidate.sequence_id, candidate.intent_id, candidate.message_id,
                         candidate.phone, owner_id, fence)


def start_sending(db: Session, lease: OutboundLease, *, now: Optional[datetime] = None) -> bool:
    """Commit SENDING before provider I/O. Once set, expiry is never replayable."""
    intent = (db.query(WhatsAppOutboundIntent)
              .filter(WhatsAppOutboundIntent.sequence_id == lease.sequence_id,
                      WhatsAppOutboundIntent.intent_id == lease.intent_id)
              .populate_existing().with_for_update().one_or_none())
    at = now or _now()
    if (intent is None or intent.state != "CLAIMED" or intent.owner_id != lease.owner_id or
            intent.fencing_token != lease.fencing_token or not _lease_is_live(intent.lease_expires_at, at)):
        db.rollback()
        return False
    intent.state = "SENDING"
    intent.sending_at = at
    db.commit()
    return True


def recover_expired(db: Session, *, now: Optional[datetime] = None) -> tuple[int, int]:
    """Release expired pre-I/O claims; quarantine every expired possibly-sent intent."""
    at = now or _now()
    released = (db.query(WhatsAppOutboundIntent)
                .filter(WhatsAppOutboundIntent.state == "CLAIMED",
                        WhatsAppOutboundIntent.lease_expires_at <= at)
                .update({WhatsAppOutboundIntent.state: "READY", WhatsAppOutboundIntent.owner_id: None,
                         WhatsAppOutboundIntent.fencing_token: WhatsAppOutboundIntent.fencing_token + 1,
                         WhatsAppOutboundIntent.lease_expires_at: None}, synchronize_session=False))
    uncertain = (db.query(WhatsAppOutboundIntent)
                 .filter(WhatsAppOutboundIntent.state == "SENDING",
                         WhatsAppOutboundIntent.lease_expires_at <= at)
                 .update({WhatsAppOutboundIntent.state: "UNCERTAIN", WhatsAppOutboundIntent.owner_id: None,
                          WhatsAppOutboundIntent.fencing_token: WhatsAppOutboundIntent.fencing_token + 1,
                          WhatsAppOutboundIntent.lease_expires_at: None,
                          WhatsAppOutboundIntent.error_code: "LEASE_EXPIRED_UNKNOWN_OUTCOME"},
                         synchronize_session=False))
    db.commit()
    return released, uncertain


def finish(db: Session, lease: OutboundLease, *, success: bool, provider_id: Optional[str],
           provider_status: Optional[str], now: Optional[datetime] = None) -> bool:
    """Persist provider result only for the live SENDING owner and fence."""
    intent = (db.query(WhatsAppOutboundIntent)
              .filter(WhatsAppOutboundIntent.sequence_id == lease.sequence_id,
                      WhatsAppOutboundIntent.intent_id == lease.intent_id)
              .populate_existing().with_for_update().one_or_none())
    at = now or _now()
    state = "ACKNOWLEDGED" if success else "REJECTED" if provider_status is not None else "UNCERTAIN"
    error_code = None if success else "PROVIDER_REJECTED" if provider_status is not None else "OUTCOME_UNKNOWN"
    if (intent is None or intent.state != "SENDING" or intent.owner_id != lease.owner_id or
            intent.fencing_token != lease.fencing_token or not _lease_is_live(intent.lease_expires_at, at)):
        db.rollback()
        return False
    intent.state = state
    intent.owner_id = None
    intent.lease_expires_at = None
    intent.provider_ack_id = provider_id[:100] if provider_id else None
    intent.provider_status = str(provider_status)[:12] if provider_status else None
    intent.error_code = error_code
    intent.completed_at = at
    message = db.get(WhatsAppMessage, lease.message_id)
    if message is None or intent is None:
        db.rollback()
        return False
    message.status = "SENT" if success else "FAILED" if state == "REJECTED" else "DELIVERY_UNCERTAIN"
    message.provider_message_id = provider_id
    if not success:
        message.error_reason = error_code
    db.add(WhatsAppInboundEffect(
        effect_id=message.message_id, task_sequence_id=intent.task_sequence_id,
        task_message_id=intent.task_message_id, phone=intent.phone,
        provider_account_id=intent.provider_account_id, effect_type="OUTBOUND_WHATSAPP",
        affected_record_id=message.message_id, attempt_count=intent.attempt_count,
        fencing_token=lease.fencing_token,
        state=("PROVIDER_ACKNOWLEDGED" if success else
               "PROVIDER_REJECTED" if state == "REJECTED" else "OUTCOME_UNKNOWN"),
        provider_ack_id=provider_id[:100] if provider_id else None,
        provider_status=str(provider_status)[:12] if provider_status else None,
        error_code=error_code, created_at=at,
    ))
    db.commit()
    return True


def reject_claimed_route(db: Session, lease: OutboundLease, error_code: str,
                         *, now: Optional[datetime] = None) -> bool:
    """Close a claimed intent without provider I/O and retain the local reason."""
    if error_code not in {"ACCOUNT_ROUTE_MISMATCH", "PROVIDER_NOT_CONFIGURED",
                          "CREDENTIAL_UNAVAILABLE"}:
        raise ValueError("unsupported pre-dispatch rejection")
    intent = (db.query(WhatsAppOutboundIntent)
              .filter(WhatsAppOutboundIntent.sequence_id == lease.sequence_id,
                      WhatsAppOutboundIntent.intent_id == lease.intent_id)
              .populate_existing().with_for_update().one_or_none())
    at = now or _now()
    if (intent is None or intent.state != "CLAIMED" or intent.owner_id != lease.owner_id or
            intent.fencing_token != lease.fencing_token or not _lease_is_live(intent.lease_expires_at, at)):
        db.rollback()
        return False
    message = db.get(WhatsAppMessage, lease.message_id)
    if message is None:
        db.rollback()
        return False
    intent.state = "REJECTED"
    intent.owner_id = None
    intent.lease_expires_at = None
    intent.error_code = error_code
    intent.completed_at = at
    message.status = "FAILED"
    message.error_reason = error_code
    db.commit()
    return True


def dispatch_one(session_factory: Callable[[], Session], owner_id: Optional[str] = None,
                 provider_factory: Optional[Callable[[], object]] = None) -> bool:
    """Explicit, gated executor with conservative lease recovery; no scheduler is installed."""
    if not enabled():
        raise OutboxDisabled(f"{ENABLED_ENV} is disabled")
    from src.services import inbox
    owner = owner_id or f"outbox:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:10]}"
    db = session_factory()
    try:
        # A restarted/manual executor can release only pre-I/O CLAIMED work.
        # Expired SENDING work is quarantined by recover_expired(), never resent.
        recover_expired(db)
        lease = claim_next(db, owner)
    finally:
        db.close()
    if lease is None:
        return False

    db = session_factory()
    try:
        intent = db.get(WhatsAppOutboundIntent, lease.sequence_id)
        message = db.get(WhatsAppMessage, lease.message_id)
        if intent is None or message is None:
            return False
        if not intent.provider_account_id:
            return reject_claimed_route(db, lease, "ACCOUNT_ROUTE_MISMATCH")
        # Single-client install: the one WhatsApp number from the server's env
        # (META_ACCESS_TOKEN / META_PHONE_NUMBER_ID), exactly as the rest of the app sends.
        try:
            if provider_factory is None:
                from src.services.meta_whatsapp_service import MetaWhatsAppService
                provider = MetaWhatsAppService()
            else:
                provider = provider_factory()
        except Exception:
            return reject_claimed_route(db, lease, "PROVIDER_NOT_CONFIGURED")
        if getattr(provider, "phone_number_id", None) != intent.provider_account_id:
            return reject_claimed_route(db, lease, "ACCOUNT_ROUTE_MISMATCH")
        is_configured = getattr(provider, "is_configured", None)
        if not callable(is_configured) or not is_configured():
            return reject_claimed_route(db, lease, "PROVIDER_NOT_CONFIGURED")
        if not start_sending(db, lease):
            return False
        dispatch = (intent.dispatch_kind, message.phone, message.body, message.payload, intent.dispatch_options)
    finally:
        db.close()

    result = (False, None, None, None, None)
    try:
        result = inbox.invoke_outbound_provider(provider, dispatch[0], dispatch[1], dispatch[2],
                                                dispatch[3], dispatch[4])
    except Exception:
        # Invocation may already have reached the provider. Store no raw exception.
        pass

    db = session_factory()
    try:
        return finish(db, lease, success=bool(result[0]), provider_id=result[1],
                      provider_status=result[2])
    finally:
        db.close()
