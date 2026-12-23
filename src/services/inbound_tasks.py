"""Durable, ordered onboarding work for persisted inbound WhatsApp messages.

Pending work is safe to claim. Work whose owner loses its bounded lease is
quarantined as UNCERTAIN and is never replayed automatically because the
existing onboarding handler may already have sent a WhatsApp reply.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
import socket
import threading
import uuid
from typing import Optional

from sqlalchemy import exists
from sqlalchemy.orm import aliased, Session

from src import database
from src.models.inbox import WhatsAppInboundTask, WhatsAppMessage, WhatsAppOutboundIntent
from src.services.template_workers import (
    InboundMessageInput,
    WorkerTask,
    WorkerType,
    execute,
)

logger = logging.getLogger("gmap_scraper.inbound_tasks")
LEASE_SECONDS = 15 * 60
POLL_SECONDS = 2
MAX_PHONES_PER_POLL = 50
MAX_MESSAGES_PER_DRAIN = 100
# RELEASED: an operator skipped an UNCERTAIN message; it is never re-run.
FINISHED_STATUSES = ("COMPLETED", "RELEASED")


@dataclass(frozen=True)
class InboundLease:
    sequence_id: int
    message_id: str
    phone: str
    provider_account_id: Optional[str]
    owner_id: str
    fencing_token: int
    attempt_count: int


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _owner_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:12]}"


def claim_next(db: Session, phone: str, owner_id: str, *, now: Optional[datetime] = None) -> Optional[InboundLease]:
    """Atomically claim the oldest unblocked task for a phone using a CAS update."""
    at = now or _utc_now()
    earlier = aliased(WhatsAppInboundTask)
    has_unfinished_predecessor = exists().where(
        earlier.phone == WhatsAppInboundTask.phone,
        earlier.sequence_id < WhatsAppInboundTask.sequence_id,
        earlier.status.notin_(FINISHED_STATUSES),
    )
    query = (
        db.query(WhatsAppInboundTask)
        .filter(
            WhatsAppInboundTask.phone == phone,
            WhatsAppInboundTask.status == "PENDING",
            ~has_unfinished_predecessor,
        )
    )
    # In gated outbox mode, do not let a later inbound message mutate this
    # conversation before its earlier queued reply reaches a terminal outcome.
    from src.services.outbound_outbox import enabled as outbox_enabled
    if outbox_enabled():
        earlier_outbox = aliased(WhatsAppOutboundIntent)
        released = aliased(WhatsAppInboundTask)
        has_unfinished_outbox = exists().where(
            earlier_outbox.phone == WhatsAppInboundTask.phone,
            earlier_outbox.task_sequence_id < WhatsAppInboundTask.sequence_id,
            earlier_outbox.state.notin_(["ACKNOWLEDGED", "REJECTED", "CANCELLED"]),
            # An operator released this reply's task: its uncertain send stays
            # as evidence but no longer holds the person's later messages.
            ~exists().where(
                released.sequence_id == earlier_outbox.task_sequence_id,
                released.status == "RELEASED",
            ),
        )
        query = query.filter(~has_unfinished_outbox)
    candidate = query.order_by(WhatsAppInboundTask.sequence_id).first()
    if candidate is None:
        return None

    old_fence = candidate.fencing_token
    new_fence = old_fence + 1
    updated = (
        db.query(WhatsAppInboundTask)
        .filter(
            WhatsAppInboundTask.sequence_id == candidate.sequence_id,
            WhatsAppInboundTask.status == "PENDING",
            WhatsAppInboundTask.fencing_token == old_fence,
        )
        .update(
            {
                WhatsAppInboundTask.status: "PROCESSING",
                WhatsAppInboundTask.owner_id: owner_id,
                WhatsAppInboundTask.fencing_token: new_fence,
                WhatsAppInboundTask.lease_expires_at: at + timedelta(seconds=LEASE_SECONDS),
                WhatsAppInboundTask.attempt_count: WhatsAppInboundTask.attempt_count + 1,
                WhatsAppInboundTask.started_at: at,
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if updated != 1:
        return None
    return InboundLease(
        candidate.sequence_id,
        candidate.message_id,
        candidate.phone,
        candidate.provider_account_id,
        owner_id,
        new_fence,
        candidate.attempt_count + 1,
    )


def recover_expired(db: Session, *, now: Optional[datetime] = None, limit: int = 100) -> int:
    """Fence expired owners into quarantine; never return them to PENDING."""
    at = now or _utc_now()
    ids = [row[0] for row in (
        db.query(WhatsAppInboundTask.sequence_id)
        .filter(
            WhatsAppInboundTask.status == "PROCESSING",
            WhatsAppInboundTask.lease_expires_at <= at,
        )
        .order_by(WhatsAppInboundTask.sequence_id)
        .limit(max(1, min(limit, 1000)))
        .all()
    )]
    if not ids:
        return 0
    count = (
        db.query(WhatsAppInboundTask)
        .filter(
            WhatsAppInboundTask.sequence_id.in_(ids),
            WhatsAppInboundTask.status == "PROCESSING",
            WhatsAppInboundTask.lease_expires_at <= at,
        )
        .update(
            {
                WhatsAppInboundTask.status: "UNCERTAIN",
                WhatsAppInboundTask.owner_id: None,
                WhatsAppInboundTask.fencing_token: WhatsAppInboundTask.fencing_token + 1,
                WhatsAppInboundTask.uncertain_at: at,
                WhatsAppInboundTask.error_code: "LEASE_EXPIRED_UNKNOWN_OUTCOME",
            },
            synchronize_session=False,
        )
    )
    db.commit()
    return count


def _finish(
    db: Session,
    lease: InboundLease,
    status: str,
    *,
    result: Optional[dict] = None,
    error_code: Optional[str] = None,
    now: Optional[datetime] = None,
) -> bool:
    at = now or _utc_now()
    changes = {
        WhatsAppInboundTask.status: status,
        WhatsAppInboundTask.owner_id: None,
        WhatsAppInboundTask.lease_expires_at: None,
        WhatsAppInboundTask.error_code: error_code,
        WhatsAppInboundTask.result: result,
    }
    if status == "COMPLETED":
        changes[WhatsAppInboundTask.completed_at] = at
    elif status == "UNCERTAIN":
        changes[WhatsAppInboundTask.uncertain_at] = at
    updated = (
        db.query(WhatsAppInboundTask)
        .filter(
            WhatsAppInboundTask.message_id == lease.message_id,
            WhatsAppInboundTask.status == "PROCESSING",
            WhatsAppInboundTask.owner_id == lease.owner_id,
            WhatsAppInboundTask.fencing_token == lease.fencing_token,
            WhatsAppInboundTask.lease_expires_at > at,
        )
        .update(changes, synchronize_session=False)
    )
    db.commit()
    return updated == 1


class ReviewNotFound(LookupError):
    """No UNCERTAIN task with that id for that phone."""


class ReviewStale(RuntimeError):
    """The task changed since the operator loaded it."""


REVIEW_ACTIONS = ("KEEP_UNCERTAIN", "RELEASE")


def review_uncertain(
    db: Session,
    *,
    phone: str,
    task_id: int,
    expected_version: int,
    action: str,
    reason: str,
    evidence_refs: list[str],
    operator_id: Optional[str],
    operator_email: str,
    operator_role: str,
    now: Optional[datetime] = None,
) -> dict:
    """Record an operator decision on a quarantined inbound task, in one transaction.

    KEEP_UNCERTAIN only appends the review. RELEASE also ends the task as
    RELEASED: the uncertain message is skipped for good (the bot is never run
    on it again and nothing is resent to Meta), and later messages from that
    phone are processed in order again. Its queued replies that never reached
    Meta (READY/CLAIMED) are cancelled; anything already handed to Meta stays
    as evidence.
    """
    from src.models.inbox import WhatsAppInboundTaskReview

    if action not in REVIEW_ACTIONS:
        raise ValueError("Unknown review action")
    at = now or _utc_now()
    task = (db.query(WhatsAppInboundTask)
            .filter(WhatsAppInboundTask.sequence_id == task_id,
                    WhatsAppInboundTask.phone == phone,
                    WhatsAppInboundTask.status == "UNCERTAIN").first())
    if task is None:
        raise ReviewNotFound(task_id)

    next_version = expected_version + 1
    values = {WhatsAppInboundTask.reconciliation_version: next_version}
    if action == "RELEASE":
        values.update({
            WhatsAppInboundTask.status: "RELEASED",
            WhatsAppInboundTask.owner_id: None,
            WhatsAppInboundTask.lease_expires_at: None,
            WhatsAppInboundTask.fencing_token: WhatsAppInboundTask.fencing_token + 1,
            WhatsAppInboundTask.completed_at: at,
        })
    changed = (db.query(WhatsAppInboundTask)
               .filter(WhatsAppInboundTask.sequence_id == task_id,
                       WhatsAppInboundTask.phone == phone,
                       WhatsAppInboundTask.status == "UNCERTAIN",
                       WhatsAppInboundTask.reconciliation_version == expected_version)
               .update(values, synchronize_session=False))
    if changed != 1:
        db.rollback()
        raise ReviewStale(task_id)

    if action == "RELEASE":
        queued = [message_id for (message_id,) in (
            db.query(WhatsAppOutboundIntent.message_id)
            .filter(WhatsAppOutboundIntent.task_sequence_id == task.sequence_id,
                    WhatsAppOutboundIntent.phone == phone,
                    WhatsAppOutboundIntent.state.in_(["READY", "CLAIMED"]))
            .all())]
        if queued:
            (db.query(WhatsAppOutboundIntent)
             .filter(WhatsAppOutboundIntent.message_id.in_(queued),
                     WhatsAppOutboundIntent.state.in_(["READY", "CLAIMED"]))
             .update({WhatsAppOutboundIntent.state: "CANCELLED",
                      WhatsAppOutboundIntent.owner_id: None,
                      WhatsAppOutboundIntent.lease_expires_at: None,
                      WhatsAppOutboundIntent.fencing_token: WhatsAppOutboundIntent.fencing_token + 1,
                      WhatsAppOutboundIntent.error_code: "CANCELLED_BY_OPERATOR_RELEASE"},
                     synchronize_session=False))
            (db.query(WhatsAppMessage)
             .filter(WhatsAppMessage.message_id.in_(queued))
             .update({WhatsAppMessage.status: "CANCELLED"}, synchronize_session=False))

    db.add(WhatsAppInboundTaskReview(
        review_id=uuid.uuid4().hex, task_sequence_id=task.sequence_id,
        task_message_id=task.message_id, phone=task.phone, version=next_version,
        operator_id=operator_id, operator_email=operator_email,
        operator_role=operator_role, action=action, reason=reason.strip(),
        evidence_refs=[ref.strip() for ref in evidence_refs],
    ))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    released = action == "RELEASE"
    logger.info("inbound_task event=REVIEWED action=%s task=%s version=%s",
                action, task_id, next_version)
    return {"task_id": task_id, "status": "RELEASED" if released else "UNCERTAIN",
            "reconciliation_version": next_version, "action": action,
            "phone_unblocked": released}


def _run_pipeline(db: Session, lease: InboundLease) -> dict:
    from src.services import chat_documents, inbox, onboarding_bot, outbound_outbox

    message = db.query(WhatsAppMessage).filter_by(message_id=lease.message_id).first()
    if message is None or message.phone != lease.phone:
        raise ValueError("inbound task message association is invalid")

    task = WorkerTask(
        parent_id=lease.message_id,
        parent_agent="reply_reader",
        worker_type=WorkerType.INBOUND_MESSAGE_EXECUTION,
        input=InboundMessageInput(
            message_id=lease.message_id,
            phone=lease.phone,
            provider_account_id=lease.provider_account_id,
            fencing_token=lease.fencing_token,
        ),
        task_id=lease.message_id,
        attempt=1,
        max_attempts=1,
    )

    def execute_existing_pipeline(worker_input: InboundMessageInput) -> dict:
        if (worker_input.message_id != lease.message_id or worker_input.phone != lease.phone or
                worker_input.fencing_token != lease.fencing_token):
            raise ValueError("inbound worker lease association is invalid")
        # Preserve the prior order and reuse the existing owning services.
        with inbox.correlate_inbound_effects(
            sequence_id=lease.sequence_id,
            message_id=lease.message_id,
            phone=lease.phone,
            provider_account_id=lease.provider_account_id,
            attempt_count=lease.attempt_count,
            fencing_token=lease.fencing_token,
        ):
            inbox.fetch_media_in_background([worker_input.message_id])
            onboarding_error = None
            try:
                onboarding_bot.process_inbound_message(
                    db, worker_input.message_id, expected_phone=worker_input.phone,
                    outbox_task_context=outbound_outbox.InboundTaskContext(
                        sequence_id=lease.sequence_id,
                        message_id=lease.message_id,
                        phone=lease.phone,
                        provider_account_id=lease.provider_account_id,
                        owner_id=lease.owner_id,
                        fencing_token=lease.fencing_token,
                    ),
                )
            except Exception as exc:
                onboarding_error = exc
            chat_documents.process_in_background([worker_input.message_id])
            if onboarding_error is not None:
                raise onboarding_error
        return {"message_id": worker_input.message_id, "phone": worker_input.phone, "outcome": "completed"}

    result = execute(task, execute_existing_pipeline)
    return result.output.model_dump()


def _process_lease(db: Session, lease: InboundLease) -> bool:
    try:
        output = _run_pipeline(db, lease)
        if output["message_id"] != lease.message_id or output["phone"] != lease.phone:
            return _finish(db, lease, "UNCERTAIN", error_code="RESULT_ASSOCIATION_INVALID")
        if not _finish(db, lease, "COMPLETED", result=output):
            recover_expired(db)
            logger.warning("inbound_task event=STALE_COMPLETION message_id=%s", lease.message_id)
            return False
        return True
    except Exception as exc:
        db.rollback()
        error_code = "TIMEOUT" if "timeout" in exc.__class__.__name__.lower() else "PROCESSING_ERROR"
        changed = _finish(db, lease, "UNCERTAIN", error_code=error_code)
        logger.error("inbound_task event=QUARANTINED message_id=%s error_code=%s error_type=%s fenced=%s",
                     lease.message_id, error_code, exc.__class__.__name__, changed)
        return False


MAX_OUTBOX_SENDS_PER_PASS = 20


def dispatch_outbox(max_sends: int = MAX_OUTBOX_SENDS_PER_PASS) -> int:
    """Send queued bot replies (only with INBOUND_WHATSAPP_OUTBOX_ENABLED on).

    The next message from a person waits until their earlier queued reply is
    settled, so the replies are sent here, right after each message is
    processed, and on every poll. Off (the default), there is nothing queued.
    """
    from src.services import outbound_outbox
    if not outbound_outbox.enabled():
        return 0
    sent = 0
    for _ in range(max(1, max_sends)):
        try:
            if not outbound_outbox.dispatch_one(database.SessionLocal):
                break
        except Exception as exc:
            logger.error("outbound_outbox event=DISPATCH_FAILED error_type=%s", exc.__class__.__name__)
            break
        sent += 1
    return sent


def drain_phone(phone: str, *, max_messages: int = MAX_MESSAGES_PER_DRAIN) -> int:
    """Drain one phone in enqueue order; UNCERTAIN predecessors block later work."""
    owner_id = _owner_id()
    completed = 0
    db = database.SessionLocal()
    try:
        for _ in range(max(1, min(max_messages, 1000))):
            lease = claim_next(db, phone, owner_id)
            if lease is None:
                break
            if not _process_lease(db, lease):
                break
            completed += 1
            dispatch_outbox()
        return completed
    finally:
        db.close()


def run(message_ids: list[str]) -> None:
    """Fast path called by the webhook after its inbound transaction commits."""
    if not message_ids:
        return
    db = database.SessionLocal()
    try:
        recover_expired(db)
        phones = [phone for (phone,) in (
            db.query(WhatsAppInboundTask.phone)
            .filter(WhatsAppInboundTask.message_id.in_(message_ids))
            .distinct()
            .all()
        )]
    finally:
        db.close()
    for phone in phones:
        drain_phone(phone)


def process_pending(limit: int = MAX_PHONES_PER_POLL) -> int:
    """Recover never-claimed pending work and quarantine expired owners."""
    dispatch_outbox()
    db = database.SessionLocal()
    try:
        recover_expired(db)
        phones = [phone for (phone,) in (
            db.query(WhatsAppInboundTask.phone)
            .filter(WhatsAppInboundTask.status == "PENDING")
            .distinct()
            .order_by(WhatsAppInboundTask.phone)
            .limit(max(1, min(limit, 500)))
            .all()
        )]
    finally:
        db.close()
    return sum(drain_phone(phone) for phone in phones)


_stop = threading.Event()
_thread: Optional[threading.Thread] = None


def _loop() -> None:
    while not _stop.is_set():
        try:
            process_pending()
        except Exception as exc:
            logger.error("inbound_task event=POLL_FAILED error_type=%s", exc.__class__.__name__)
        _stop.wait(POLL_SECONDS)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="whatsapp-inbound-tasks", daemon=True)
    _thread.start()


def stop() -> None:
    global _thread
    _stop.set()
    if _thread and _thread.is_alive():
        _thread.join(timeout=5)
    _thread = None
