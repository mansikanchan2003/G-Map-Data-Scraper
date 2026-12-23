from datetime import datetime, timedelta, timezone

import pytest

from src.models.inbox import WhatsAppInboundEffect, WhatsAppInboundTask, WhatsAppMessage
from src.services import inbox, inbound_tasks


@pytest.fixture
def test_db(whatsapp_campaign_db):
    engine, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        yield db
    finally:
        db.close()


def _record(db, phone, provider_id, *, account_id="meta-phone-1"):
    message = inbox.record_inbound(
        db,
        {"id": provider_id, "from": phone.lstrip("+"), "type": "text", "text": {"body": "Hi"}},
        provider_account_id=account_id,
    )
    db.commit()
    return message


def test_task_is_created_atomically_with_message_and_keeps_provider_scope(test_db):
    db = test_db
    message = _record(db, "+919111111111", "wamid.task-1")
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()

    assert task.status == "PENDING"
    assert task.provider_message_id == "wamid.task-1"
    assert task.provider_account_id == "meta-phone-1"
    assert task.phone == message.phone
    assert db.query(WhatsAppInboundTask).count() == 1


def test_task_rolls_back_with_its_inbound_message(test_db):
    db = test_db
    message = inbox.record_inbound(
        db,
        {"id": "wamid.atomic", "from": "+919111111111", "type": "text", "text": {"body": "Hi"}},
    )
    assert message is not None
    db.rollback()
    assert db.query(WhatsAppMessage).filter_by(provider_message_id="wamid.atomic").count() == 0
    assert db.query(WhatsAppInboundTask).filter_by(provider_message_id="wamid.atomic").count() == 0


@pytest.mark.parametrize(
    "response,expected_state,expected_error",
    [
        ((True, "wamid.reply-ack", "200", None, None), "PROVIDER_ACKNOWLEDGED", None),
        ((False, None, "429", "rejected", "131047"), "PROVIDER_REJECTED", "PROVIDER_REJECTED"),
        ((False, None, None, "timeout", None), "OUTCOME_UNKNOWN", "OUTCOME_UNKNOWN"),
    ],
)
def test_outbound_send_records_task_correlated_provider_evidence(
    test_db, monkeypatch, response, expected_state, expected_error
):
    db = test_db
    inbound = _record(db, "+919111111111", "wamid.evidence")
    lease = inbound_tasks.claim_next(db, inbound.phone, "evidence-owner")
    assert lease is not None

    class Provider:
        def send_text_message(self, phone, body):
            assert phone == inbound.phone
            return response

    monkeypatch.setattr(inbox, "MetaWhatsAppService", lambda: Provider())
    with inbox.correlate_inbound_effects(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, attempt_count=lease.attempt_count,
        fencing_token=lease.fencing_token,
    ):
        sent = inbox.send(db, inbound.phone, "synthetic reply", sent_by="bot")

    evidence = db.query(WhatsAppInboundEffect).filter_by(effect_id=sent.message_id).one()
    assert evidence.task_message_id == inbound.message_id
    assert evidence.task_sequence_id == lease.sequence_id
    assert evidence.phone == inbound.phone and evidence.provider_account_id == lease.provider_account_id
    assert evidence.attempt_count == lease.attempt_count and evidence.fencing_token == lease.fencing_token
    assert evidence.state == expected_state and evidence.error_code == expected_error
    assert evidence.affected_record_id == sent.message_id
    assert evidence.provider_ack_id == (response[1] if response[0] else None)
    assert evidence.provider_status == response[2]
    assert db.query(WhatsAppInboundEffect).count() == 1


def test_outbound_effect_evidence_rolls_back_with_outbound_message(test_db, monkeypatch):
    db = test_db
    inbound = _record(db, "+919111111111", "wamid.evidence-rollback")
    lease = inbound_tasks.claim_next(db, inbound.phone, "evidence-owner")
    assert lease is not None

    class Provider:
        def send_text_message(self, phone, body):
            return True, "wamid.reply-rollback", "200", None, None

    monkeypatch.setattr(inbox, "MetaWhatsAppService", lambda: Provider())
    with inbox.correlate_inbound_effects(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, attempt_count=lease.attempt_count,
        fencing_token=lease.fencing_token,
    ):
        sent = inbox.send(db, inbound.phone, "synthetic reply", sent_by="bot")
    sent_id = sent.message_id
    assert db.query(WhatsAppInboundEffect).filter_by(effect_id=sent_id).count() == 1

    db.rollback()
    assert db.query(WhatsAppMessage).filter_by(message_id=sent_id).count() == 0
    assert db.query(WhatsAppInboundEffect).filter_by(effect_id=sent_id).count() == 0


def test_handover_activity_evidence_shares_activity_transaction(test_db):
    from src.models.inbox import ChatActivity
    from src.services import handover

    db = test_db
    inbound = _record(db, "+919111111111", "wamid.activity-evidence")
    lease = inbound_tasks.claim_next(db, inbound.phone, "evidence-owner")
    assert lease is not None
    conv = inbox.conversation(db, inbound.phone)
    with inbox.correlate_inbound_effects(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, attempt_count=lease.attempt_count,
        fencing_token=lease.fencing_token,
    ):
        activity = handover._log(db, conv, "disposition", "bot", "int_more_info")
    activity_id = activity.activity_id
    evidence = db.query(WhatsAppInboundEffect).filter_by(
        affected_record_id=activity_id, task_message_id=inbound.message_id,
    ).one()
    assert evidence.effect_type == "CRM_ACTIVITY" and evidence.state == "DATABASE_COMMITTED"
    assert evidence.affected_record_id == activity_id and evidence.task_message_id == inbound.message_id

    db.rollback()
    assert db.query(ChatActivity).filter_by(activity_id=activity_id).count() == 0
    assert db.query(WhatsAppInboundEffect).filter_by(affected_record_id=activity_id).count() == 0


def test_followup_replacement_and_schedule_evidence_share_caller_transaction(test_db, monkeypatch):
    from datetime import datetime, timezone
    from src.models.inbox import FollowUp
    from src.services import dispositions as dz, followups

    db = test_db
    monkeypatch.setattr(inbox, "MetaWhatsAppService", lambda: pytest.fail("scheduling must not send"))
    inbound = _record(db, "+919111111111", "wamid.followup-evidence")
    old = FollowUp(
        followup_id="old-followup-evidence", phone=inbound.phone, disposition="rnr_no_answer",
        purpose="missed_you", owner=dz.BOT, wants=dz.NUDGE,
        due_at=datetime(2026, 12, 23, tzinfo=timezone.utc), status="scheduled", attempt=1,
        expects_reply=True, cancel_on_reply=True, created_by="bot",
        created_at=datetime(2026, 12, 22, tzinfo=timezone.utc),
    )
    db.add(old)
    db.commit()
    lease = inbound_tasks.claim_next(db, inbound.phone, "evidence-owner")
    assert lease is not None

    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    with inbox.correlate_inbound_effects(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, attempt_count=lease.attempt_count,
        fencing_token=lease.fencing_token,
    ):
        offer = followups.schedule_dc_visit_offer(db, inbox.conversation(db, inbound.phone), now)

    effects = db.query(WhatsAppInboundEffect).filter_by(task_message_id=inbound.message_id).all()
    correlated = {(effect.effect_type, effect.affected_record_id, effect.state) for effect in effects}
    assert ("FOLLOWUP_CANCELLED", old.followup_id, "DATABASE_COMMITTED") in correlated
    assert ("FOLLOWUP_SCHEDULED", offer.followup_id, "DATABASE_COMMITTED") in correlated
    assert old.status == "cancelled" and offer.status == "scheduled"

    db.rollback()
    db.refresh(old)
    assert old.status == "scheduled"
    assert db.query(FollowUp).filter_by(followup_id=offer.followup_id).count() == 0
    assert db.query(WhatsAppInboundEffect).filter_by(task_message_id=inbound.message_id).count() == 0


def test_unbound_manual_send_does_not_create_inbound_evidence(test_db, monkeypatch):
    class Provider:
        def send_text_message(self, phone, body):
            return True, "wamid.manual", "200", None, None

    monkeypatch.setattr(inbox, "MetaWhatsAppService", lambda: Provider())
    sent = inbox.send(test_db, "+919111111111", "synthetic manual reply", sent_by="operator")
    assert test_db.query(WhatsAppInboundEffect).filter_by(effect_id=sent.message_id).count() == 0


def test_claim_serializes_each_phone_and_allows_independent_phone(test_db):
    db = test_db
    first = _record(db, "+919111111111", "wamid.order-1")
    second = _record(db, "+919111111111", "wamid.order-2")
    independent = _record(db, "+919222222222", "wamid.order-other")
    now = datetime(2026, 12, 22, tzinfo=timezone.utc)

    lease_one = inbound_tasks.claim_next(db, first.phone, "owner-a", now=now)
    assert lease_one is not None and lease_one.message_id == first.message_id
    assert inbound_tasks.claim_next(db, first.phone, "owner-b", now=now) is None

    lease_other = inbound_tasks.claim_next(db, independent.phone, "owner-c", now=now)
    assert lease_other is not None and lease_other.message_id == independent.message_id

    assert inbound_tasks._finish(db, lease_one, "COMPLETED", now=now + timedelta(seconds=1))
    lease_two = inbound_tasks.claim_next(db, second.phone, "owner-b", now=now + timedelta(seconds=1))
    assert lease_two is not None and lease_two.message_id == second.message_id


def test_expired_lease_is_fenced_and_quarantined_without_reclaim(test_db):
    db = test_db
    message = _record(db, "+919333333333", "wamid.expired")
    start = datetime(2026, 12, 22, tzinfo=timezone.utc)
    lease = inbound_tasks.claim_next(db, message.phone, "owner-old", now=start)
    assert lease is not None

    count = inbound_tasks.recover_expired(
        db, now=start + timedelta(seconds=inbound_tasks.LEASE_SECONDS + 1)
    )
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    assert count == 1 and task.status == "UNCERTAIN"
    assert task.owner_id is None and task.fencing_token == lease.fencing_token + 1
    assert task.error_code == "LEASE_EXPIRED_UNKNOWN_OUTCOME"
    assert not inbound_tasks._finish(
        db,
        lease,
        "COMPLETED",
        now=start + timedelta(seconds=inbound_tasks.LEASE_SECONDS + 2),
    )
    assert inbound_tasks.claim_next(db, message.phone, "owner-new") is None


def test_pending_task_recovers_after_restart_and_uses_existing_pipeline(test_db, monkeypatch):
    db = test_db
    from src import database
    from src.services import chat_documents, onboarding_bot

    message = _record(db, "+919444444444", "wamid.restart")
    engine = db.get_bind()
    from sqlalchemy.orm import sessionmaker
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    order = []
    monkeypatch.setattr(inbox, "fetch_media_in_background", lambda ids: order.append(("media", ids[0])))
    monkeypatch.setattr(
        onboarding_bot,
        "process_inbound_message",
        lambda session, message_id, expected_phone=None, **kwargs: order.append(("bot", message_id)),
    )
    monkeypatch.setattr(chat_documents, "process_in_background", lambda ids: order.append(("docs", ids[0])))

    assert inbound_tasks.process_pending() == 1
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    assert task.status == "COMPLETED" and task.attempt_count == 1
    assert task.result == {"message_id": message.message_id, "phone": message.phone, "outcome": "completed"}
    assert [kind for kind, _ in order] == ["media", "bot", "docs"]
    assert {message_id for _, message_id in order} == {message.message_id}


def test_processing_timeout_is_quarantined_and_never_replayed(test_db, monkeypatch):
    from src import database
    from src.services import chat_documents, onboarding_bot
    from sqlalchemy.orm import sessionmaker

    message = _record(test_db, "+919466666666", "wamid.uncertain-timeout")
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_db.get_bind(), expire_on_commit=False))
    monkeypatch.setattr(inbox, "fetch_media_in_background", lambda ids: None)
    monkeypatch.setattr(chat_documents, "process_in_background", lambda ids: None)
    calls = []

    def timeout(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("synthetic provider outcome unknown")

    monkeypatch.setattr(onboarding_bot, "process_inbound_message", timeout)
    assert inbound_tasks.process_pending() == 0
    task = test_db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    assert task.status == "UNCERTAIN" and task.error_code == "TIMEOUT"
    assert inbound_tasks.process_pending() == 0
    assert calls == [1]


def test_uncertain_earlier_task_blocks_later_message_for_same_phone(test_db):
    db = test_db
    first = _record(db, "+919555555555", "wamid.block-first")
    second = _record(db, "+919555555555", "wamid.block-second")
    earlier = db.query(WhatsAppInboundTask).filter_by(message_id=first.message_id).one()
    earlier.status = "UNCERTAIN"
    db.commit()

    assert inbound_tasks.claim_next(db, second.phone, "new-owner") is None
    later = db.query(WhatsAppInboundTask).filter_by(message_id=second.message_id).one()
    assert later.status == "PENDING" and later.attempt_count == 0


def test_worker_contract_rejects_wrong_parent_and_mismatched_result():
    from src.services.template_workers import InboundMessageInput, WorkerTask, WorkerType, execute

    with pytest.raises(ValueError, match="reply_reader"):
        execute(
            WorkerTask(parent_id="m1", parent_agent="bot_coach",
                       worker_type=WorkerType.INBOUND_MESSAGE_EXECUTION,
                       input=InboundMessageInput(message_id="m1", phone="+919111111111", fencing_token=1)),
            lambda _: {"message_id": "m1", "phone": "+919111111111", "outcome": "completed"},
        )
    with pytest.raises(ValueError, match="does not match"):
        execute(
            WorkerTask(parent_id="m1", parent_agent="reply_reader",
                       worker_type=WorkerType.INBOUND_MESSAGE_EXECUTION,
                       input=InboundMessageInput(message_id="m1", phone="+919111111111", fencing_token=1)),
            lambda _: {"message_id": "m2", "phone": "+919111111111", "outcome": "completed"},
        )


def _pipeline_spy(test_db, monkeypatch):
    from src import database
    from src.services import chat_documents, onboarding_bot
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_db.get_bind(), expire_on_commit=False))
    monkeypatch.setattr(inbox, "fetch_media_in_background", lambda ids: None)
    monkeypatch.setattr(chat_documents, "process_in_background", lambda ids: None)
    bot_calls = []
    monkeypatch.setattr(
        onboarding_bot, "process_inbound_message",
        lambda session, message_id, expected_phone=None, **kwargs: bot_calls.append(message_id),
    )
    return bot_calls


def _release(db, task, *, version=0, action="RELEASE"):
    return inbound_tasks.review_uncertain(
        db, phone=task.phone, task_id=task.sequence_id, expected_version=version, action=action,
        reason="Checked the chat by hand; skip it", evidence_refs=["case-1"],
        operator_id="u1", operator_email="ops@example.test", operator_role="operator",
    )


def test_release_unblocks_phone_and_bot_answers_next_messages_in_order(test_db, monkeypatch):
    from src.models.inbox import WhatsAppInboundTaskReview

    db = test_db
    bot_calls = _pipeline_spy(db, monkeypatch)
    phone = "+919577777777"
    first = _record(db, phone, "wamid.release-first")
    second = _record(db, phone, "wamid.release-second")
    third = _record(db, phone, "wamid.release-third")
    stuck = db.query(WhatsAppInboundTask).filter_by(message_id=first.message_id).one()
    stuck.status, stuck.error_code, stuck.fencing_token = "UNCERTAIN", "TIMEOUT", 4
    db.commit()
    assert inbound_tasks.process_pending() == 0 and bot_calls == []

    result = _release(db, stuck)
    assert result == {"task_id": stuck.sequence_id, "status": "RELEASED", "reconciliation_version": 1,
                      "action": "RELEASE", "phone_unblocked": True}
    db.expire_all()
    stuck = db.query(WhatsAppInboundTask).filter_by(message_id=first.message_id).one()
    assert stuck.status == "RELEASED" and stuck.fencing_token == 5 and stuck.completed_at is not None
    assert stuck.error_code == "TIMEOUT"  # original reason kept for the audit
    review = db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=stuck.sequence_id).one()
    assert (review.action, review.version, review.operator_email) == ("RELEASE", 1, "ops@example.test")
    assert review.reviewed_at is not None

    assert inbound_tasks.drain_phone(phone) == 2
    # The bot answers the waiting messages in order and never the released one.
    assert bot_calls == [second.message_id, third.message_id]
    statuses = {t.message_id: t.status for t in db.query(WhatsAppInboundTask).filter_by(phone=phone)}
    assert statuses == {first.message_id: "RELEASED", second.message_id: "COMPLETED",
                        third.message_id: "COMPLETED"}


def test_release_never_reruns_the_uncertain_message(test_db, monkeypatch):
    db = test_db
    bot_calls = _pipeline_spy(db, monkeypatch)
    message = _record(db, "+919588888888", "wamid.release-only")
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    task.status = "UNCERTAIN"
    db.commit()
    _release(db, task)
    assert inbound_tasks.process_pending() == 0
    assert inbound_tasks.drain_phone(message.phone) == 0
    assert inbound_tasks.claim_next(db, message.phone, "late-owner") is None
    assert bot_calls == []
    # Released work is not quarantined work any more: a second review finds nothing.
    with pytest.raises(inbound_tasks.ReviewNotFound):
        _release(db, task, version=1)


def test_release_with_stale_version_is_rejected_and_changes_nothing(test_db):
    from src.models.inbox import WhatsAppInboundTaskReview

    db = test_db
    message = _record(db, "+919599999999", "wamid.release-stale")
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    task.status = "UNCERTAIN"
    db.commit()
    assert _release(db, task, action="KEEP_UNCERTAIN")["phone_unblocked"] is False
    with pytest.raises(inbound_tasks.ReviewStale):
        _release(db, task, version=0)
    db.expire_all()
    task = db.query(WhatsAppInboundTask).filter_by(message_id=message.message_id).one()
    assert task.status == "UNCERTAIN" and task.reconciliation_version == 1
    assert db.query(WhatsAppInboundTaskReview).filter_by(task_sequence_id=task.sequence_id).count() == 1
    with pytest.raises(ValueError):
        _release(db, task, version=1, action="REPLAY")


def test_release_cancels_unsent_replies_and_keeps_sent_evidence_without_blocking(test_db, monkeypatch):
    from src.models.inbox import WhatsAppOutboundIntent
    from src.services import outbound_outbox

    db = test_db
    monkeypatch.setenv("INBOUND_WHATSAPP_OUTBOX_ENABLED", "true")
    phone = "+919600000000"
    first = _record(db, phone, "wamid.release-outbox-1")
    second = _record(db, phone, "wamid.release-outbox-2")
    task = db.query(WhatsAppInboundTask).filter_by(message_id=first.message_id).one()
    task.status = "UNCERTAIN"
    out_sent = WhatsAppMessage(message_id="rel-out-sent", phone=task.phone, direction="OUT", kind="text",
                               body="x", status="DELIVERY_UNCERTAIN", sent_by="bot")
    out_queued = WhatsAppMessage(message_id="rel-out-queued", phone=task.phone, direction="OUT", kind="text",
                                 body="y", status="QUEUED", sent_by="bot")
    db.add_all([out_sent, out_queued])
    db.flush()
    for intent_id, message_id, state in (("rel-i-1", "rel-out-sent", "UNCERTAIN"),
                                         ("rel-i-2", "rel-out-queued", "READY")):
        db.add(WhatsAppOutboundIntent(
            intent_id=intent_id, task_sequence_id=task.sequence_id, task_message_id=task.message_id,
            phone=task.phone, effect_key=intent_id, message_id=message_id, dispatch_kind="text",
            state=state, attempt_count=1 if state == "UNCERTAIN" else 0, fencing_token=1))
    db.commit()
    assert inbound_tasks.claim_next(db, task.phone, "blocked") is None

    _release(db, task)
    db.expire_all()
    intents = {i.intent_id: i for i in db.query(WhatsAppOutboundIntent).filter_by(phone=task.phone)}
    assert intents["rel-i-1"].state == "UNCERTAIN"  # possibly sent: kept as evidence, never resent
    assert intents["rel-i-2"].state == "CANCELLED"
    assert intents["rel-i-2"].error_code == "CANCELLED_BY_OPERATOR_RELEASE"
    assert db.query(WhatsAppMessage).filter_by(message_id="rel-out-queued").one().status == "CANCELLED"
    assert outbound_outbox.claim_next(db, "dispatcher", phone=task.phone) is None
    lease = inbound_tasks.claim_next(db, task.phone, "after-release")
    assert lease is not None and lease.message_id == second.message_id
    later_task = db.query(WhatsAppInboundTask).filter_by(message_id=second.message_id).one()
    db.add(WhatsAppMessage(message_id="rel-out-later", phone=task.phone, direction="OUT", kind="text",
                           body="z", status="QUEUED", sent_by="bot"))
    db.flush()
    db.add(WhatsAppOutboundIntent(
        intent_id="rel-i-3", task_sequence_id=later_task.sequence_id, task_message_id=later_task.message_id,
        phone=task.phone, effect_key="rel-i-3", message_id="rel-out-later", dispatch_kind="text",
        state="READY", attempt_count=0, fencing_token=0))
    db.commit()
    # The released task's uncertain reply no longer holds the next reply back.
    claimed = outbound_outbox.claim_next(db, "dispatcher", phone=task.phone)
    assert claimed is not None and claimed.intent_id == "rel-i-3"
