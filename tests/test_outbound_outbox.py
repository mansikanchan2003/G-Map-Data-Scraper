from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from src.models.inbox import WhatsAppInboundEffect, WhatsAppOutboundIntent, WhatsAppMessage
from src.services import inbox, inbound_tasks, outbound_outbox
from src.services import onboarding_bot


@pytest.fixture
def test_db(whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    db = sessions()
    try:
        yield db
    finally:
        db.close()


def _inbound(db, phone="+919111111111", provider_id="wamid.outbox-inbound"):
    message = inbox.record_inbound(
        db, {"id": provider_id, "from": phone.lstrip("+"), "type": "text", "text": {"body": "synthetic"}},
        provider_account_id="meta-phone-test",
    )
    db.commit()
    lease = inbound_tasks.claim_next(db, phone, "inbound-test-owner")
    assert message is not None and lease is not None
    return message, lease


def _prepare(db, lease, *, effect_key="reply:primary", body="Synthetic reply", now=None):
    return outbound_outbox.prepare(
        db, task_sequence_id=lease.sequence_id, task_message_id=lease.message_id,
        task_owner_id=lease.owner_id, task_fencing_token=lease.fencing_token,
        phone=lease.phone, provider_account_id=lease.provider_account_id,
        effect_key=effect_key, body=body, sent_by="bot", now=now,
    )


def test_outbox_is_disabled_by_default_and_prepare_is_atomic_with_caller_state(test_db, monkeypatch):
    from src.models.inbox import WhatsAppConversation

    monkeypatch.delenv(outbound_outbox.ENABLED_ENV, raising=False)
    db = test_db
    inbound, lease = _inbound(db)
    conv = db.get(WhatsAppConversation, inbound.phone)
    with pytest.raises(outbound_outbox.OutboxDisabled):
        _prepare(db, lease)

    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "true")
    original_commit = db.commit
    commits = []
    monkeypatch.setattr(db, "commit", lambda: commits.append(True))
    conv.disposition = "int_more_info"
    message, intent = _prepare(db, lease)
    assert intent.state == "READY" and message.status == "QUEUED"
    assert intent.message_id == message.message_id and intent.task_message_id == inbound.message_id
    assert intent.phone == inbound.phone and intent.provider_account_id == "meta-phone-test"
    assert commits == []
    db.flush()
    db.rollback()
    monkeypatch.setattr(db, "commit", original_commit)
    assert db.query(WhatsAppOutboundIntent).filter_by(intent_id=intent.intent_id).count() == 0
    assert db.query(WhatsAppMessage).filter_by(message_id=message.message_id).count() == 0
    db.refresh(conv)
    assert conv.disposition is None


def _start_onboarding(db, inbound, lease, monkeypatch):
    from src.models.inbox import WhatsAppConversation

    message = db.get(WhatsAppMessage, inbound.message_id)
    message.kind = "interactive"
    message.payload = {"id": onboarding_bot.START_INTERESTED}
    conv = db.get(WhatsAppConversation, inbound.phone)
    conv.bot_data = {"lang": "en", "lang_campaign": "en"}
    monkeypatch.setattr(onboarding_bot.inbox, "from_campaign", lambda *_: True)
    monkeypatch.setattr(onboarding_bot, "_campaign_lang", lambda *_: "en")
    monkeypatch.setattr(onboarding_bot, "_t", lambda *_args, **_kwargs: "Please send your PIN")
    context = outbound_outbox.InboundTaskContext(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    onboarding_bot._start(db, conv, message, onboarding_bot.ONBOARD, outbox_task_context=context)
    return conv


def test_one_onboarding_text_path_uses_gate_without_changing_disabled_send(test_db, monkeypatch):
    from src.models.inbox import WhatsAppConversation

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def __init__(self):
            self.calls = []

        def send_text_message(self, phone, body):
            self.calls.append((phone, body))
            return True, f"wamid.onboarding-ack-{len(self.calls)}", "200", None, None

    db = test_db
    inbound, lease = _inbound(db, provider_id="wamid.outbox-onboarding")
    provider = Provider()
    monkeypatch.setattr(inbox, "MetaWhatsAppService", lambda: provider)
    monkeypatch.delenv(outbound_outbox.ENABLED_ENV, raising=False)
    conv = _start_onboarding(db, inbound, lease, monkeypatch)
    db.commit()
    assert conv.bot_step == onboarding_bot.AWAIT_PIN
    assert provider.calls == [(inbound.phone, "Please send your PIN")]
    assert db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound.message_id).count() == 0

    inbound2, lease2 = _inbound(db, phone="+919222222222", provider_id="wamid.outbox-onboarding-gated")
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    conv2 = _start_onboarding(db, inbound2, lease2, monkeypatch)
    intents = db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound2.message_id).all()
    assert conv2.bot_step == onboarding_bot.AWAIT_PIN
    assert len(intents) == 1
    assert intents[0].effect_key == "onboarding-initial-pin"
    assert intents[0].provider_account_id == lease2.provider_account_id
    assert intents[0].state == "READY"
    assert provider.calls == [(inbound.phone, "Please send your PIN")]

    # A duplicate execution under the same live inbound lease reuses its intent.
    _start_onboarding(db, inbound2, lease2, monkeypatch)
    assert db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound2.message_id).count() == 1
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    assert outbound_outbox.dispatch_one(sessions, "onboarding-test-worker", lambda: provider)
    assert provider.calls == [
        (inbound.phone, "Please send your PIN"),
        (inbound2.phone, "Please send your PIN"),
    ]


def test_gated_onboarding_text_and_state_rollback_together(test_db, monkeypatch):
    from src.models.inbox import WhatsAppConversation

    db = test_db
    inbound, lease = _inbound(db, provider_id="wamid.outbox-onboarding-rollback")
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "true")
    message = db.get(WhatsAppMessage, inbound.message_id)
    message.kind = "button"
    message.payload = {"id": onboarding_bot.START_INTERESTED}
    conv = db.get(WhatsAppConversation, inbound.phone)
    conv.bot_data = {"lang": "en", "lang_campaign": "en"}
    monkeypatch.setattr(onboarding_bot.inbox, "from_campaign", lambda *_: True)
    monkeypatch.setattr(onboarding_bot, "_campaign_lang", lambda *_: "en")
    monkeypatch.setattr(onboarding_bot, "_t", lambda *_args, **_kwargs: "Please send your PIN")
    context = outbound_outbox.InboundTaskContext(
        sequence_id=lease.sequence_id, message_id=lease.message_id, phone=lease.phone,
        provider_account_id=lease.provider_account_id, owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    onboarding_bot._start(db, conv, message, onboarding_bot.ONBOARD, outbox_task_context=context)
    assert db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound.message_id).count() == 1
    db.rollback()
    assert db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound.message_id).count() == 0
    db.refresh(conv)
    assert conv.bot_step is None


def test_durable_inbound_runner_passes_lease_to_gated_onboarding_path(test_db, monkeypatch):
    from src.models.inbox import WhatsAppConversation

    db = test_db
    inbound, lease = _inbound(db, phone="+919333333333", provider_id="wamid.outbox-runner")
    message = db.get(WhatsAppMessage, inbound.message_id)
    message.kind = "interactive"
    message.payload = {"id": onboarding_bot.START_INTERESTED}
    conv = db.get(WhatsAppConversation, inbound.phone)
    conv.bot_data = {"lang": "en", "lang_campaign": "en"}
    db.commit()
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    monkeypatch.setattr(onboarding_bot.inbox, "from_campaign", lambda *_: True)
    monkeypatch.setattr(onboarding_bot, "_campaign_lang", lambda *_: "en")
    monkeypatch.setattr(onboarding_bot, "_t", lambda *_args, **_kwargs: "Please send your PIN")
    monkeypatch.setattr(onboarding_bot, "get_settings", lambda _db: {"enabled": True, "triggers": []})
    monkeypatch.setattr(onboarding_bot, "_flow_for", lambda *_: None, raising=False)  # DISHA-only flows
    monkeypatch.setattr(inbox, "fetch_media_in_background", lambda *_: None)
    from src.services import chat_documents
    monkeypatch.setattr(chat_documents, "process_in_background", lambda *_: None)

    assert inbound_tasks._process_lease(db, lease)
    intent = db.query(WhatsAppOutboundIntent).filter_by(task_message_id=inbound.message_id).one()
    db.refresh(conv)
    task = db.query(inbound_tasks.WhatsAppInboundTask).filter_by(message_id=inbound.message_id).one()
    assert task.status == "COMPLETED"
    assert conv.bot_step == onboarding_bot.AWAIT_PIN
    assert intent.phone == inbound.phone and intent.provider_account_id == lease.provider_account_id
    assert intent.state == "READY"
    assert db.query(WhatsAppMessage).filter_by(message_id=intent.message_id).one().status == "QUEUED"


def test_prepare_is_idempotent_for_same_task_effect_key(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-dedup")
    first_message, first_intent = _prepare(db, lease)
    db.commit()
    same_message, same_intent = _prepare(db, lease)
    assert same_message.message_id == first_message.message_id
    assert same_intent.intent_id == first_intent.intent_id
    with pytest.raises(ValueError, match="reused with different content"):
        _prepare(db, lease, body="Different content")
    assert db.query(WhatsAppOutboundIntent).filter_by(task_message_id=lease.message_id).count() == 1


def test_chat_erasure_cancels_committed_ready_intent_before_dispatch(test_db, monkeypatch):
    from src.services import retention

    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-erasure")
    message, intent = _prepare(db, lease)
    db.commit()

    retention.erase(db, lease.phone, "admin@example.test", "synthetic request", scope=retention.CHAT)
    db.commit()
    db.refresh(intent)
    db.refresh(message)
    assert intent.state == "CANCELLED" and message.status == "CANCELLED"
    assert message.body == retention.ERASED
    assert outbound_outbox.claim_next(db, "outbox-worker") is None


def test_chat_erasure_invalidates_claimed_intent_before_sending(test_db, monkeypatch):
    from src.services import retention

    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "true")
    db = test_db
    _, inbound_lease = _inbound(db, provider_id="wamid.outbox-erasure-claimed")
    _, intent = _prepare(db, inbound_lease)
    db.commit()
    outbox_lease = outbound_outbox.claim_next(db, "outbox-worker")
    db.refresh(intent)
    assert outbox_lease is not None and intent.state == "CLAIMED"

    retention.erase(db, inbound_lease.phone, "admin@example.test", "synthetic request", scope=retention.CHAT)
    db.commit()
    db.refresh(intent)
    assert intent.state == "CANCELLED"
    assert outbound_outbox.start_sending(db, outbox_lease) is False


def test_expired_claim_before_sending_returns_ready_but_sending_is_quarantined(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-recovery")
    at = datetime(2026, 12, 22, tzinfo=timezone.utc)
    _, intent = _prepare(db, lease, now=at)
    db.commit()

    claim = outbound_outbox.claim_next(db, "outbox-worker-a", now=at)
    assert claim and claim.intent_id == intent.intent_id
    released, uncertain = outbound_outbox.recover_expired(
        db, now=at + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 1))
    db.refresh(intent)
    assert (released, uncertain) == (1, 0) and intent.state == "READY"
    assert not outbound_outbox.start_sending(
        db, claim, now=at + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 2))

    claim2 = outbound_outbox.claim_next(db, "outbox-worker-b",
                                        now=at + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 3))
    assert claim2 and claim2.fencing_token > claim.fencing_token
    assert outbound_outbox.start_sending(db, claim2,
                                         now=at + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 4))
    released, uncertain = outbound_outbox.recover_expired(
        db, now=at + timedelta(seconds=2 * outbound_outbox.LEASE_SECONDS + 5))
    db.refresh(intent)
    assert (released, uncertain) == (0, 1) and intent.state == "UNCERTAIN"
    assert not outbound_outbox.finish(db, claim2, success=True, provider_id="wamid.stale",
                                      provider_status="200")
    db.refresh(intent)
    assert intent.state == "UNCERTAIN" and intent.provider_ack_id is None
    assert outbound_outbox.claim_next(db, "outbox-worker-c") is None


def test_explicit_dispatch_recovers_expired_pre_send_claim_and_fences_old_owner(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, inbound_lease = _inbound(db, provider_id="wamid.outbox-expired-claim-dispatch")
    _, intent = _prepare(db, inbound_lease)
    db.commit()
    stale = outbound_outbox.claim_next(db, "crashed-before-send")
    assert stale
    intent.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            calls.append((phone, body))
            return True, "wamid.recovered-pre-send", "200", None, None

    assert outbound_outbox.dispatch_one(sessions, "restarted-outbox-worker", lambda: Provider())
    assert not outbound_outbox.start_sending(db, stale)
    db.refresh(intent)
    assert intent.state == "ACKNOWLEDGED" and intent.attempt_count == 2
    assert calls == [(inbound_lease.phone, "Synthetic reply")]


def test_explicit_dispatch_quarantines_expired_sending_and_keeps_phone_blocked(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, inbound_lease = _inbound(db, provider_id="wamid.outbox-expired-sending-dispatch")
    _, intent = _prepare(db, inbound_lease)
    db.commit()
    sending = outbound_outbox.claim_next(db, "possibly-sent-worker")
    assert sending and outbound_outbox.start_sending(db, sending)
    intent.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    # This callable must not be reached: an expired SENDING intent is quarantined.
    called = []
    assert outbound_outbox.dispatch_one(
        sessions, "restarted-outbox-worker", lambda: called.append(True)) is False
    assert called == []
    db.refresh(intent)
    assert intent.state == "UNCERTAIN" and intent.error_code == "LEASE_EXPIRED_UNKNOWN_OUTCOME"
    assert inbound_tasks._finish(db, inbound_lease, "COMPLETED")
    later = inbox.record_inbound(
        db, {"id": "wamid.outbox-after-uncertain", "from": inbound_lease.phone.lstrip("+"),
             "type": "text", "text": {"body": "synthetic later"}},
        provider_account_id="meta-phone-test")
    db.commit()
    assert later is not None
    assert inbound_tasks.claim_next(db, inbound_lease.phone, "later-phone-worker") is None


def test_dispatch_uses_inbox_adapter_once_and_records_acknowledgement(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "true")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-send")
    message, intent = _prepare(db, lease, effect_key="reply:one")
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            calls.append((phone, body))
            return True, "wamid.outbox-ack", "200", None, None

    assert outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider())
    assert calls == [(lease.phone, "Synthetic reply")]
    db.refresh(intent)
    db.refresh(message)
    assert intent.state == "ACKNOWLEDGED" and intent.provider_ack_id == "wamid.outbox-ack"
    assert message.status == "SENT" and message.provider_message_id == "wamid.outbox-ack"
    evidence = db.query(WhatsAppInboundEffect).filter_by(effect_id=message.message_id).one()
    assert evidence.state == "PROVIDER_ACKNOWLEDGED" and evidence.task_message_id == lease.message_id
    assert outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider()) is False
    assert len(calls) == 1


def test_dispatch_rejects_provider_account_mismatch_before_provider_io(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    message, lease = _inbound(db, provider_id="wamid.outbox-route-check")
    outbound, intent = _prepare(db, lease)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class WrongAccountProvider:
        phone_number_id = "another-meta-phone-id"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            calls.append((phone, body))
            raise AssertionError("wrong-account provider must not be called")

    assert outbound_outbox.dispatch_one(
        sessions, "wrong-account-worker", lambda: WrongAccountProvider())
    db.refresh(intent)
    db.refresh(outbound)
    assert intent.state == "REJECTED" and intent.error_code == "ACCOUNT_ROUTE_MISMATCH"
    assert outbound.status == "FAILED" and calls == []


def test_dispatch_rejects_missing_account_credentials_before_provider_io(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-unconfigured")
    outbound, intent = _prepare(db, lease)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class UnconfiguredProvider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return False

        def send_text_message(self, phone, body):
            calls.append((phone, body))
            raise AssertionError("unconfigured provider must not be called")

    assert outbound_outbox.dispatch_one(
        sessions, "unconfigured-worker", lambda: UnconfiguredProvider())
    db.refresh(intent)
    db.refresh(outbound)
    assert intent.state == "REJECTED" and intent.error_code == "PROVIDER_NOT_CONFIGURED"
    assert outbound.status == "FAILED" and calls == []


@pytest.mark.parametrize(
    "result,expected_state,expected_message_status",
    [
        ((False, None, "400", "rejected", "131047"), "REJECTED", "FAILED"),
        ((False, None, None, "timeout", None), "UNCERTAIN", "DELIVERY_UNCERTAIN"),
    ],
)
def test_dispatch_rejection_and_timeout_are_not_replayed(
    test_db, monkeypatch, result, expected_state, expected_message_status
):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, lease = _inbound(db, provider_id=f"wamid.outbox-{expected_state.lower()}")
    message, intent = _prepare(db, lease)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            calls.append(1)
            return result

    assert outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider())
    db.refresh(intent)
    db.refresh(message)
    assert intent.state == expected_state and message.status == expected_message_status
    assert outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider()) is False
    assert calls == [1]


def test_provider_ack_followed_by_persistence_failure_is_quarantined(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "true")
    db = test_db
    _, lease = _inbound(db, provider_id="wamid.outbox-persist-failure")
    message, intent = _prepare(db, lease)
    db.commit()
    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    calls = []

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            calls.append(1)
            return True, "wamid.ack-before-db-failure", "200", None, None

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic result persistence failure")

    original_finish = outbound_outbox.finish
    monkeypatch.setattr(outbound_outbox, "finish", fail)
    with pytest.raises(RuntimeError, match="persistence failure"):
        outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider())
    monkeypatch.setattr(outbound_outbox, "finish", original_finish)
    released, uncertain = outbound_outbox.recover_expired(
        db, now=datetime.now(timezone.utc) + timedelta(seconds=outbound_outbox.LEASE_SECONDS + 1))
    db.refresh(intent)
    assert (released, uncertain) == (0, 1) and intent.state == "UNCERTAIN"
    assert intent.provider_ack_id is None and message.status == "QUEUED"
    assert outbound_outbox.dispatch_one(sessions, "outbox-worker", lambda: Provider()) is False
    assert calls == [1]


def test_later_same_phone_intent_waits_for_earlier_terminal_result(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    _, first_lease = _inbound(db, provider_id="wamid.outbox-order-1")
    first_message, first_intent = _prepare(db, first_lease, effect_key="reply:first")
    second_message, second_intent = _prepare(db, first_lease, effect_key="reply:second")
    db.commit()
    assert inbound_tasks._finish(db, first_lease, "COMPLETED")

    first_claim = outbound_outbox.claim_next(db, "outbox-order-worker")
    assert first_claim and first_claim.message_id == first_message.message_id
    assert outbound_outbox.claim_next(db, "outbox-order-worker") is None
    assert outbound_outbox.start_sending(db, first_claim)
    assert outbound_outbox.finish(db, first_claim, success=False, provider_id=None, provider_status=None)
    db.refresh(first_intent)
    db.refresh(second_intent)
    second_claim = outbound_outbox.claim_next(db, "outbox-order-worker")
    assert second_claim is None
    assert second_intent.state == "READY" and first_intent.state == "UNCERTAIN"


def test_later_same_phone_inbound_waits_until_earlier_outbox_is_terminal(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    first_inbound, first_lease = _inbound(
        db, phone="+919444444441", provider_id="wamid.outbox-phone-order-1")
    _, first_intent = _prepare(db, first_lease, effect_key="initial")
    db.commit()
    assert inbound_tasks._finish(db, first_lease, "COMPLETED")

    later = inbox.record_inbound(
        db, {"id": "wamid.outbox-phone-order-2", "from": "919444444441", "type": "text",
             "text": {"body": "later"}}, provider_account_id="meta-phone-test")
    db.commit()
    assert later is not None
    assert inbound_tasks.claim_next(db, first_inbound.phone, "later-inbound") is None

    sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    class Provider:
        phone_number_id = "meta-phone-test"

        def is_configured(self):
            return True

        def send_text_message(self, phone, body):
            return True, "wamid.outbox-order-ack", "200", None, None

    assert outbound_outbox.dispatch_one(sessions, "outbox-order-worker", lambda: Provider())
    next_lease = inbound_tasks.claim_next(db, first_inbound.phone, "later-inbound")
    assert next_lease and next_lease.message_id == later.message_id
    db.refresh(first_intent)
    assert first_intent.state == "ACKNOWLEDGED"


def test_pending_outbox_for_one_phone_does_not_block_another_phone(test_db, monkeypatch):
    monkeypatch.setenv(outbound_outbox.ENABLED_ENV, "1")
    db = test_db
    first, lease = _inbound(db, phone="+919555555551", provider_id="wamid.outbox-independent-a")
    _, intent = _prepare(db, lease, effect_key="initial")
    db.commit()
    assert inbound_tasks._finish(db, lease, "COMPLETED")

    other_phone = "+919555555552"
    later = inbox.record_inbound(
        db, {"id": "wamid.outbox-independent-b", "from": other_phone[1:], "type": "text",
             "text": {"body": "independent"}}, provider_account_id="meta-phone-test")
    db.commit()
    next_lease = inbound_tasks.claim_next(db, other_phone, "independent-inbound")
    assert later is not None and next_lease and next_lease.message_id == later.message_id
    assert intent.state == "READY" and first.phone != other_phone
