import os
import json
import hmac
import hashlib
import time
import pytest
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.main import app
from src.database import get_db

# --- Setup App for Webhook Tests ---
# Mock DB for webhook so it doesn't try to connect to postgres
def override_get_db():
    yield MagicMock()

app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)

@pytest.fixture
def mock_env():
    with patch.dict(os.environ, {
        "META_APP_SECRET": "test_secret_123",
        "WHATSAPP_META_MAX_RETRIES": "3",
        "WHATSAPP_META_INITIAL_BACKOFF_SECONDS": "0.01" # fast for tests
    }):
        yield

@pytest.fixture(autouse=True)
def mock_preflight():
    """
    execute_campaign() validates the template against the Meta WABA before
    sending. Default it to "approved" so send-path tests are unaffected;
    the pre-flight behaviour itself is covered by its own tests.
    """
    with patch(
        "src.services.meta_whatsapp_service.MetaWhatsAppService.find_approved_template",
        return_value={"ok": True, "error": None, "available": ["hello_world (en_US)"]},
    ) as m:
        yield m


def generate_signature(payload: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode('utf-8'), payload, hashlib.sha256).hexdigest()

# --- Webhook Tests ---

def test_webhook_missing_signature(mock_env):
    response = client.post("/api/v1/whatsapp/webhook", json={"test": "payload"})
    assert response.status_code == 403
    assert "Missing or malformed signature" in response.json()["detail"]

def test_webhook_malformed_signature(mock_env):
    response = client.post("/api/v1/whatsapp/webhook", json={"test": "payload"}, headers={"X-Hub-Signature-256": "invalid_format"})
    assert response.status_code == 403
    assert "Missing or malformed signature" in response.json()["detail"]

def test_webhook_invalid_signature(mock_env):
    payload_bytes = json.dumps({"test": "payload"}).encode('utf-8')
    invalid_signature = generate_signature(payload_bytes, "wrong_secret")
    response = client.post(
        "/api/v1/whatsapp/webhook",
        content=payload_bytes,
        headers={"X-Hub-Signature-256": invalid_signature}
    )
    assert response.status_code == 403
    assert "Invalid signature" in response.json()["detail"]

def test_webhook_valid_signature(mock_env):
    payload_bytes = json.dumps({"test": "payload"}).encode('utf-8')
    valid_signature = generate_signature(payload_bytes, "test_secret_123")
    response = client.post(
        "/api/v1/whatsapp/webhook",
        content=payload_bytes,
        headers={"X-Hub-Signature-256": valid_signature}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


# --- Retry Tests ---
from src.services.whatsapp_service import WhatsAppCampaignService
from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate, WhatsAppCampaignLog
from src.models.app_setting import AppSetting


@pytest.fixture
def mock_db_session():
    mock_db = MagicMock()
    mock_campaign = MagicMock()
    mock_campaign.campaign_id = "camp1"
    mock_campaign.status = "PENDING"
    mock_campaign.template_id = "temp1"
    mock_campaign.locked_to_phone = None
    mock_campaign.failed_count = 0
    mock_campaign.successful_count = 0
    mock_campaign.pending_count = 1

    mock_template = MagicMock()
    mock_template.template_id = "temp1"
    mock_template.name = "hello_world"
    mock_template.meta_template_name = None
    mock_template.language_code = "en_US"
    mock_template.body = "hello {{name}}"

    mock_recipient = MagicMock()
    mock_recipient.recipient_id = "rec1"
    mock_recipient.campaign_id = "camp1"
    mock_recipient.status = "PENDING"
    mock_recipient.phone = "+919999999999"
    mock_recipient.name = "Test"

    q_rec = MagicMock()
    q_rec.filter.return_value.with_for_update.return_value.limit.return_value.all.side_effect = [[mock_recipient], []]
    q_rec.filter.return_value.all.return_value = [mock_recipient]

    # Setup the query chain for db
    dispatch_attempt_numbers = []
    class ExpressionQuery:
        def __init__(self, value=None):
            self.value = value
        @property
        def filter(self):
            return lambda *args, **kwargs: self
        @property
        def scalar(self):
            return lambda: self.value
        @property
        def exists(self):
            return lambda: False

    def query_side_effect(model):
        # Do not let MagicMock record SQLAlchemy expression objects: their
        # overloaded equality/hash hooks recurse while unittest.mock stores calls.
        if getattr(model, "name", None) == "max":
            return ExpressionQuery(lambda: max(dispatch_attempt_numbers, default=0))
        if not isinstance(model, type):
            return ExpressionQuery()
        q = MagicMock()
        if model is WhatsAppCampaign:
            q.filter.return_value.first.return_value = mock_campaign
            return q
        elif model is WhatsAppTemplate:
            q.filter.return_value.first.return_value = mock_template
            return q
        elif model is WhatsAppCampaignRecipient:
            return q_rec
        elif model is AppSetting:
            q.filter.return_value.first.return_value = None
            return q
        return q

    # Plain callable avoids MagicMock's call-history machinery on SQL clauses.
    mock_db.query = query_side_effect
    original_add = mock_db.add
    def track_dispatch(row):
        if type(row).__name__ == "WhatsAppDispatchAttempt":
            dispatch_attempt_numbers.append(row.attempt_number)
        return original_add(row)
    mock_db.add = track_dispatch
    return mock_db, mock_campaign, mock_recipient

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_immediate_success(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    from src.services import template_workers
    observed_tasks, execute_worker = [], template_workers.execute

    def capture(task, handler):
        observed_tasks.append(task)
        return execute_worker(task, handler)

    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider), \
         patch.object(template_workers, "execute", side_effect=capture):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    assert len(observed_tasks) == 1
    assert observed_tasks[0].parent_agent == "campaign_sender"
    assert observed_tasks[0].worker_type is template_workers.WorkerType.CAMPAIGN_EXECUTION
    assert observed_tasks[0].status is template_workers.TaskStatus.SUCCEEDED
    assert provider.send_template_message.call_count == 1
    db = sessions()
    try:
        assert db.get(WhatsAppCampaignRecipient, "rec-test").status == "SENT"
        assert db.query(WhatsAppDispatchAttempt).count() == 1
    finally:
        db.close()


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_campaign_runs_through_one_typed_campaign_worker(mock_sleep, mock_env, whatsapp_campaign_db):
    from src.services import template_workers
    from src.services.meta_whatsapp_service import MetaWhatsAppService
    from unittest.mock import Mock
    _, sessions = whatsapp_campaign_db
    provider = Mock(spec=MetaWhatsAppService)
    provider.find_approved_template.return_value = {"ok": True, "error": None, "available": []}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    observed_tasks, execute_worker = [], template_workers.execute

    def capture(task, handler):
        observed_tasks.append(task)
        return execute_worker(task, handler)

    with patch("src.database.SessionLocal", side_effect=sessions), \
            patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider), \
            patch.object(template_workers, "execute", side_effect=capture):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    assert len(observed_tasks) == 1
    assert observed_tasks[0].parent_agent == "campaign_sender"
    assert observed_tasks[0].worker_type is template_workers.WorkerType.CAMPAIGN_EXECUTION
    assert observed_tasks[0].task_id == "campaign:camp-test"
    assert observed_tasks[0].status is template_workers.TaskStatus.SUCCEEDED
    assert provider.send_template_message.call_count == 1, "the existing sender still sends exactly once"
    db = sessions()
    try:
        assert db.get(WhatsAppCampaignRecipient, "rec-test").status == "SENT"
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_transient_500_then_success(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock

    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.side_effect = [
        (False, None, "500", "Server Error", None),
        (True, "msg2", "200", None, None)
    ]

    def isolated_session():
        return sessions()

    with patch("src.database.SessionLocal", side_effect=isolated_session) as session_factory, \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")

    assert session_factory.call_count >= 1
    assert provider.send_template_message.call_count == 2
    check = sessions()
    try:
        assert check.get(WhatsAppCampaignRecipient, "rec-test").status == "SENT"
        attempts = check.query(WhatsAppDispatchAttempt).order_by(
            WhatsAppDispatchAttempt.attempt_number).all()
        assert len(attempts) == 2
        assert [attempt.attempt_number for attempt in attempts] == [1, 2]
        assert [attempt.state for attempt in attempts] == ["FAILED", "ACCEPTED"]
        assert attempts[1].provider_message_id == "msg2"
        assert len({attempt.idempotency_key for attempt in attempts}) == 2
    finally:
        check.close()


def test_campaign_commits_fenced_sending_state_before_provider_call(mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }

    def observe_committed_state(**_kwargs):
        observer = sessions()
        try:
            attempt = observer.query(WhatsAppDispatchAttempt).one()
            assert attempt.state == "SENDING"
            assert attempt.worker_owner_id
            assert attempt.fencing_token == 1
            assert attempt.sending_at is not None
        finally:
            observer.close()
        return True, "synthetic-message", "200", None, None

    provider.send_template_message.side_effect = observe_committed_state
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_unknown_delivery_is_not_replayed_and_records_reconciliation_marker(
        mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import (WhatsAppCampaignRecipient, WhatsAppDispatchAttempt,
                                     WhatsAppCampaignLog)
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.side_effect = [
        (False, None, None, "Network timeout with synthetic-private-detail", None),
        (True, "duplicate-must-not-send", "200", None, None),
    ]
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        service = WhatsAppCampaignService(None)
        service.execute_campaign("camp-test")
        service.execute_campaign("camp-test")  # Resume must not bypass the quarantine marker.
    assert provider.send_template_message.call_count == 1
    check = sessions()
    try:
        rec = check.get(WhatsAppCampaignRecipient, "rec-test")
        assert rec.status == "FAILED"
        assert rec.failure_code == "DELIVERY_UNCERTAIN"
        assert rec.reason == "Delivery outcome unknown; reconciliation required before retry"
        attempts = check.query(WhatsAppDispatchAttempt).all()
        assert len(attempts) == 1
        assert attempts[0].state == "DELIVERY_UNCERTAIN"
        logs = check.query(WhatsAppCampaignLog).all()
        assert any(log.provider_code == "DELIVERY_UNCERTAIN" for log in logs)
        assert all("synthetic-private-detail" not in (log.error_reason or "") for log in logs)
    finally:
        check.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_repeated_transient_until_limit(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.side_effect = [
        (False, None, "503", "Service Unavailable", None),
        (False, None, "429", "Rate Limit", None),
        (False, None, "503", "Service Unavailable", None),
        (False, None, "502", "Bad Gateway", None),
        (True, "must-not-send", "200", None, None),
    ]
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    assert provider.send_template_message.call_count == 4
    assert mock_sleep.call_count >= 3
    check = sessions()
    try:
        assert check.get(WhatsAppCampaignRecipient, "rec-test").status == "FAILED"
        attempts = check.query(WhatsAppDispatchAttempt).order_by(
            WhatsAppDispatchAttempt.attempt_number).all()
        assert len(attempts) == 4
        assert [item.attempt_number for item in attempts] == [1, 2, 3, 4]
        assert all(item.state == "FAILED" for item in attempts)
        assert len({item.idempotency_key for item in attempts}) == 4
        assert all(item.campaign_id == "camp-test" and item.recipient_id == "rec-test"
                   and item.account_id == "acct-test" for item in attempts)
    finally:
        check.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_permanent_400_no_retry(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppDispatchAttempt, WhatsAppUsageEvent
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.return_value = (False, None, "400", "Bad Request", None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()
    db = sessions()
    try:
        assert db.get(WhatsAppCampaignRecipient, "rec-test").status == "FAILED"
        attempts = db.query(WhatsAppDispatchAttempt).all()
        assert len(attempts) == 1 and attempts[0].state == "FAILED"
        events = db.query(WhatsAppUsageEvent).all()
        assert {event.usage_type for event in events} == {"ATTEMPTED", "REJECTED"}
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_permanent_401_no_retry(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    provider.send_template_message.return_value = (False, None, "401", "Unauthorized", None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()
    db = sessions()
    try:
        assert db.get(WhatsAppCampaignRecipient, "rec-test").status == "FAILED"
        attempts = db.query(WhatsAppDispatchAttempt).all()
        assert len(attempts) == 1 and attempts[0].state == "FAILED"
    finally:
        db.close()

# --- Template Payload Tests ---
@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_template_payload_image_header(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppDispatchAttempt, WhatsAppTemplate
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions()
    template = db.get(WhatsAppTemplate, "temp-test")
    template.header_type, template.header_content = "IMAGE", "http://example.com/img.jpg"
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    components = provider.send_template_message.call_args.kwargs["components"]
    header = next(c for c in components if c["type"] == "header")
    assert header["parameters"][0]["type"] == "image"
    assert header["parameters"][0]["image"]["link"] == "http://example.com/img.jpg"
    db = sessions()
    try:
        assert db.query(WhatsAppDispatchAttempt).one().state == "ACCEPTED"
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_template_payload_missing_media(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppTemplate
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions(); db.get(WhatsAppTemplate, "temp-test").header_type = "VIDEO"
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_not_called()
    db = sessions()
    try:
        assert db.get(WhatsAppCampaign, "camp-test").status == "FAILED"
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_template_payload_buttons(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppTemplate, WhatsAppCampaignRecipient
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions(); template = db.get(WhatsAppTemplate, "temp-test")
    template.header_type = "NONE"
    # A URL carrying a placeholder is the dynamic case: Meta left a blank in
    # the approved template and expects it filled. A static URL is already in
    # the template and must not be sent again — see the test below.
    template.buttons = [
        {"type": "URL", "text": "Visit", "url": "https://kiosk.eko.in/{{1}}"},
        {"type": "QUICK_REPLY", "text": "ReplyMe"}
    ]

    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    components = provider.send_template_message.call_args.kwargs["components"]
    url_btn = next(c for c in components if c.get("sub_type") == "url")
    qr_btn = next(c for c in components if c.get("sub_type") == "quick_reply")
    db = sessions()
    try:
        rec = db.get(WhatsAppCampaignRecipient, "rec-test")
        assert url_btn["type"] == "button"
        assert url_btn["parameters"][0]["text"] == (rec.tracking_token or "")
        assert qr_btn["parameters"][0]["payload"] == "ReplyMe"
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_template_payload_unsupported_button(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppTemplate, WhatsAppCampaign
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions(); db.get(WhatsAppTemplate, "temp-test").buttons = [{"type": "INVALID_TYPE"}]
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_not_called()
    db = sessions()
    try:
        assert db.get(WhatsAppCampaign, "camp-test").status == "FAILED"
    finally:
        db.close()

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_campaign_concurrency_lock(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppDispatchAttempt
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()
    db = sessions()
    try:
        assert db.query(WhatsAppDispatchAttempt).count() == 1
    finally:
        db.close()


# --- Meta template pre-flight -------------------------------------------------
# A local template that was never approved in the Meta WABA used to be
# discovered one rejected send at a time (Meta error #132001). The campaign now
# validates once up front and sends nothing.

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
@patch("src.database.SessionLocal")
def test_unapproved_template_sends_nothing(mock_session_local, mock_sleep, mock_db_session, mock_env, mock_preflight):
    mock_db, camp, rec = mock_db_session
    mock_session_local.return_value = mock_db
    mock_preflight.return_value = {
        "ok": False,
        "error": "Template 'TestRun' with language 'en_US' is not an approved template in this WhatsApp Business Account.",
        "available": ["hello_world (en_US)"],
    }

    service = WhatsAppCampaignService(mock_db)
    with patch.object(service.meta_service, 'send_template_message') as mock_send:
        service.execute_campaign("camp1")

    assert mock_send.call_count == 0, "no message may be sent when the template is not approved"
    assert camp.status == "FAILED"


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_unapproved_template_persists_reason(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaignLog
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {
        "ok": False,
        "error": "Template 'TestRun' with language 'en_US' is not an approved template in this WhatsApp Business Account.",
        "available": ["hello_world (en_US)"],
    }
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_not_called()
    db = sessions()
    try:
        failure = db.query(WhatsAppCampaignLog).filter(WhatsAppCampaignLog.status == "ERROR").one()
        assert "not an approved template" in failure.error_reason
        assert failure.provider_code == "132001"
        assert failure.recipient_id is None
    finally:
        db.close()


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_send_uses_meta_template_name_and_language(mock_sleep, mock_env, whatsapp_campaign_db):
    """The name registered with Meta wins over the local display name."""
    _, sessions = whatsapp_campaign_db
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions()
    template = db.get(WhatsAppTemplate, "temp-test")
    template.meta_template_name, template.language_code = "provider_registered_name", "en_GB"
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["provider_registered_name (en_GB)"]}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    kwargs = provider.send_template_message.call_args.kwargs
    assert kwargs["template_name"] == "provider_registered_name"
    assert kwargs["language_code"] == "en_GB"


def test_meta_credentials_are_never_logged(caplog, mock_env):
    """A Meta rejection echoing the token back must be redacted before logging."""
    import logging
    from src.services.meta_whatsapp_service import MetaWhatsAppService

    with patch.dict(os.environ, {"META_ACCESS_TOKEN": "SECRET_TOKEN_VALUE",
                                 "META_PHONE_NUMBER_ID": "123",
                                 "MOCK_WHATSAPP_API": "false"}):
        service = MetaWhatsAppService()
        fake = MagicMock()
        fake.status_code = 401
        fake.json.return_value = {"error": {"message": "Bad token SECRET_TOKEN_VALUE", "code": 190}}

        with caplog.at_level(logging.ERROR):
            with patch("src.services.meta_whatsapp_service.requests.post", return_value=fake):
                ok, msg_id, status, reason, code = service.send_template_message(
                    to_phone="+919999999999", template_name="hello_world")

    assert ok is False
    assert code == "190"
    assert "SECRET_TOKEN_VALUE" not in reason
    assert "SECRET_TOKEN_VALUE" not in caplog.text


# --- Link click attribution -------------------------------------------------
# WhatsApp never reports clicks on a link inside a message body, and a URL that
# is identical for everyone cannot say who opened it. Each recipient therefore
# gets their own token, and only real requests to the redirect are counted.

def test_unique_and_repeated_visits_are_counted_per_recipient():
    from src.routers.whatsapp import _visit_counts

    class Row(tuple):
        pass

    # (campaign_id, recipient_id, clicks) -- r1 opened 3x, r2 once, r3 twice
    rows = [("c1", "r1", 3), ("c1", "r2", 1), ("c1", "r3", 2)]

    db = MagicMock()
    # First the human clicks per recipient, then the automated hits per campaign.
    db.query.return_value.filter.return_value.group_by.return_value.all.side_effect = [rows, [("c1", 4)]]

    counts = _visit_counts(db, ["c1"])
    assert counts["c1"]["automated"] == 4, "machine hits are reported apart"
    assert counts["c1"]["unique"] == 3, "three distinct recipients opened the link"
    assert counts["c1"]["repeated"] == 3, "3x + 1x + 2x leaves 2 + 0 + 1 repeats"
    assert counts["c1"]["total"] == 6


def test_campaign_with_no_clicks_reports_zero():
    from src.routers.whatsapp import _visit_counts

    db = MagicMock()
    db.query.return_value.filter.return_value.group_by.return_value.all.return_value = []

    counts = _visit_counts(db, ["c1"])
    assert counts["c1"] == {"unique": 0, "repeated": 0, "total": 0, "automated": 0}


def test_unknown_token_redirects_without_recording():
    """A stale or forged token must still land somewhere, and record nothing."""
    from src.routers.tracking import follow_campaign_link

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    request = MagicMock()
    request.headers = {}
    request.client = None

    response = follow_campaign_link("deadbeef", request, db)
    assert response.status_code == 302
    db.add.assert_not_called()


def test_click_is_recorded_for_a_known_token():
    from src.routers.tracking import follow_campaign_link

    recipient = MagicMock()
    recipient.campaign_id = "c1"
    recipient.recipient_id = "r1"

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = recipient
    request = MagicMock()
    request.headers = {"user-agent": "Mozilla/5.0", "x-forwarded-for": "203.0.113.9"}
    request.client = None

    with patch.dict(os.environ, {"CAMPAIGN_LINK_TARGET_URL": "https://kiosk.eko.in/?utm_source=WhatsApp+Campaign"}):
        response = follow_campaign_link("goodtoken", request, db)

    assert response.status_code == 302
    db.add.assert_called_once()
    recorded = db.add.call_args.args[0]
    assert recorded.campaign_id == "c1"
    assert recorded.recipient_id == "r1"
    # The raw address is never stored.
    assert recorded.ip_hash and "203.0.113.9" not in recorded.ip_hash


# --- Per-recipient tracking link in the body --------------------------------

def test_placeholders_are_ordered_by_appearance():
    """Meta matches parameters positionally, so order must follow the text."""
    from src.services.whatsapp_service import ordered_placeholders

    assert ordered_placeholders("Hi {{name}}, open {{link}}") == ["{{name}}", "{{link}}"]
    assert ordered_placeholders("Open {{link}} — {{name}}") == ["{{link}}", "{{name}}"]
    assert ordered_placeholders("no placeholders here") == []


def test_tracking_link_uses_the_public_base_url():
    from src.services.whatsapp_service import tracking_link_for

    with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://link.eko.in/"}):
        assert tracking_link_for("abc123") == "https://link.eko.in/r/abc123"


def test_tracking_link_falls_back_to_the_plain_destination():
    """
    Until the redirect is reachable from the internet, messages must still
    carry a link that works -- an unreachable tracking URL would be worse
    than no tracking at all.
    """
    from src.services.whatsapp_service import tracking_link_for

    with patch.dict(os.environ, {
        "PUBLIC_BASE_URL": "",
        "CAMPAIGN_LINK_TARGET_URL": "https://kiosk.eko.in/?utm_source=WhatsApp+Campaign",
    }):
        assert tracking_link_for("abc123") == "https://kiosk.eko.in/?utm_source=WhatsApp+Campaign"


def test_submission_numbers_every_placeholder():
    from src.services.whatsapp_service import build_meta_components

    template = MagicMock()
    template.header_type = None
    template.header_content = None
    template.body = "Namaste {{name}}, apply here: {{link}}"
    template.footer = None
    template.buttons = []

    body = [c for c in build_meta_components(template) if c["type"] == "BODY"][0]
    assert body["text"] == "Namaste {{1}}, apply here: {{2}}"
    assert len(body["example"]["body_text"][0]) == 2


# --- Template deletion ------------------------------------------------------
# Deleting a template that any campaign had used failed with a bare 500:
# campaigns referenced it with a plain foreign key. Campaign history has to
# outlive the template, so the reference is cleared instead of blocking.

def test_campaign_template_link_clears_on_delete():
    from src.models.whatsapp import WhatsAppCampaign

    fk = list(WhatsAppCampaign.__table__.c.template_id.foreign_keys)[0]
    assert fk.ondelete == "SET NULL", (
        "deleting a template must clear the campaign's link, not block the delete "
        "or remove the campaign"
    )


def test_delete_reports_a_reason_instead_of_a_bare_500():
    import inspect
    from src.routers import whatsapp as wa_router

    source = inspect.getsource(wa_router.delete_template)
    assert "rollback" in source, "a failed delete must not leave the session dirty"
    assert "409" in source, "a blocked delete should be a conflict with an explanation"
    assert "campaigns_unlinked" in source, "the caller should learn what the delete affected"


# --- Campaign audience selection --------------------------------------------

def _audience_db():
    """Businesses in two states, with a district name both states share."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from src.database import Base
    from src.models import Business

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    rows = [("Gujarat", "Rajkot", "Jasdan"), ("Gujarat", "Rajkot", "Vinchhiya"), ("Gujarat", "Amreli", "Babra"),
            ("Punjab", "Ludhiana", "Samrala"), ("Punjab", "Ludhiana", "Jagraon"), ("Punjab", "Mohali", "Mohali"),
            ("Haryana", "Sirsa", "Ellenabad"), ("Haryana", "Amreli", "Nowhere")]
    for i, (state, district, tehsil) in enumerate(rows):
        db.add(Business(business_id=f"B{i}", job_id="J1", name=f"{tehsil} shop", phone=f"+9198000000{i:02d}",
                        category="Copy shop", state=state, district=district, tehsil=tehsil,
                        source_query="q", dedup_key=f"k{i}"))
    db.commit()
    return db


def _tehsils(db, **filters):
    from src.models import Business
    from src.routers.audience import AudienceFilters, _geo_filtered
    return sorted(b.tehsil for b in _geo_filtered(db.query(Business), AudienceFilters(**filters)))


def test_audience_nothing_picked_is_everywhere():
    db = _audience_db()
    assert len(_tehsils(db)) == 8
    assert len(_tehsils(db, state="All", district="All", tehsil="All")) == 8


def test_audience_several_states_are_all_reached():
    db = _audience_db()
    assert _tehsils(db, states=["Gujarat", "Punjab"]) == ["Babra", "Jagraon", "Jasdan", "Mohali", "Samrala", "Vinchhiya"]


def test_audience_a_district_narrows_only_its_own_state():
    # Gujarat and Punjab with Rajkot picked: Rajkot, and the whole of Punjab.
    db = _audience_db()
    got = _tehsils(db, states=["Gujarat", "Punjab"], districts=[{"state": "Gujarat", "district": "Rajkot"}])
    assert got == ["Jagraon", "Jasdan", "Mohali", "Samrala", "Vinchhiya"]


def test_audience_a_tehsil_narrows_only_its_own_district():
    db = _audience_db()
    got = _tehsils(db, states=["Gujarat", "Punjab"],
                   districts=[{"state": "Gujarat", "district": "Rajkot"}, {"state": "Punjab", "district": "Ludhiana"}],
                   tehsils=[{"state": "Punjab", "district": "Ludhiana", "tehsil": "Samrala"}])
    assert got == ["Jasdan", "Samrala", "Vinchhiya"]


def test_audience_a_district_name_in_two_states_stays_apart():
    db = _audience_db()
    assert _tehsils(db, districts=[{"state": "Gujarat", "district": "Amreli"}]) == ["Babra"]


def test_audience_the_old_single_picks_still_work():
    db = _audience_db()
    assert _tehsils(db, state="Punjab", district="Ludhiana", tehsil="Jagraon") == ["Jagraon"]
    assert _tehsils(db, state="Gujarat") == ["Babra", "Jasdan", "Vinchhiya"]


def test_audience_options_follow_the_picked_states_and_districts():
    from src.routers.audience import audience_options
    db = _audience_db()
    opts = audience_options(states=["Gujarat", "Haryana"], districts=[], state="All", district="All", db=db)
    assert {(o.state, o.value) for o in opts.districts} == {
        ("Gujarat", "Rajkot"), ("Gujarat", "Amreli"), ("Haryana", "Sirsa"), ("Haryana", "Amreli")}
    opts = audience_options(states=["Gujarat"], districts=["Gujarat|Rajkot"], state="All", district="All", db=db)
    assert sorted(o.value for o in opts.tehsils) == ["Jasdan", "Vinchhiya"]
    assert {o.district for o in opts.tehsils} == {"Rajkot"}
    assert len(opts.states) == 3  # states are always all offered


def _branch_db():
    """Two branch PINs with businesses, and one ordinary PIN."""
    from src.models import Business, Job, Location, SbiBranch
    db = _audience_db()
    for loc_id, pin in (("L_JASDAN", "360050"), ("L_BABRA", "365421"), ("L_OTHER", "110001")):
        db.add(Location(location_id=loc_id, pincode=pin, latitude=22.0, longitude=71.0))
        db.add(Job(job_id=f"J_{pin}", location_id=loc_id, category_id="C1", search_query="q"))
    db.add(SbiBranch(branch_code="1234", branch_name="Jasdan", pincode="360050", state="Gujarat"))
    db.add(SbiBranch(branch_code="5678", branch_name="Babra", pincode="365421", state="Gujarat"))
    # B0 Jasdan and B1 Vinchhiya were scraped at Jasdan's PIN, B2 Babra at Babra's,
    # B3 Samrala at an ordinary PIN; the rest at none of these.
    for bid, job in (("B0", "J_360050"), ("B1", "J_360050"), ("B2", "J_365421"), ("B3", "J_110001")):
        db.query(Business).filter(Business.business_id == bid).update({"job_id": job})
    db.commit()
    return db


def _branch_tehsils(db, **filters):
    from src.models import Business
    from src.routers.audience import AudienceFilters, _branch_filtered, _geo_filtered
    f = AudienceFilters(**filters)
    return sorted(b.tehsil for b in _branch_filtered(_geo_filtered(db.query(Business), f), db, f))


def test_audience_a_branch_keeps_only_businesses_scraped_at_its_pin():
    db = _branch_db()
    assert _branch_tehsils(db, branches=["1234"]) == ["Jasdan", "Vinchhiya"]
    assert _branch_tehsils(db, branches=["1234", "5678"]) == ["Babra", "Jasdan", "Vinchhiya"]
    # Combined with a place, both must hold.
    assert _branch_tehsils(db, branches=["1234", "5678"],
                           tehsils=[{"state": "Gujarat", "district": "Rajkot", "tehsil": "Jasdan"}]) == ["Jasdan"]
    # No branch picked is no branch filter; an unknown one matches nobody.
    assert len(_branch_tehsils(db)) == 8
    assert _branch_tehsils(db, branches=["0000"]) == []


def test_audience_options_list_the_branches_with_their_businesses():
    from src.routers.audience import audience_options
    db = _branch_db()
    opts = audience_options(states=[], districts=[], state="All", district="All", db=db)
    assert [(b.value, b.businesses) for b in opts.branches] == [("1234", 2), ("5678", 1)]


def test_contacted_means_a_message_went_out():
    """
    Sent, delivered and read are all contact: the webhook moves a recipient
    on from SENT, and counting only SENT put people who had certainly
    received a message back into the next audience. Skipped and failed
    recipients received nothing, so counting them would shrink it instead.
    """
    import uuid as _uuid
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from src.database import Base
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    from src.routers import audience

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(WhatsAppCampaign(campaign_id="c1", name="c", data_source_type="scraped"))
        statuses = {
            "+919800000001": "SENT", "+919800000002": "DELIVERED",
            "+919800000003": "READ", "+919800000004": "FAILED",
            "+919800000005": "SKIPPED", "+919800000006": "PENDING",
        }
        for phone, status in statuses.items():
            db.add(WhatsAppCampaignRecipient(
                recipient_id=_uuid.uuid4().hex, campaign_id="c1",
                phone=phone, status=status,
            ))
        db.commit()

        assert audience._contacted_phones(db) == {
            "+919800000001", "+919800000002", "+919800000003",
        }
    finally:
        db.close()


class TestTemplateButtons:
    """
    A button Meta cannot act on is worse than no button: it rejects the whole
    template, with a message that does not say which button was at fault.
    """

    def _template(self, buttons):
        class T:
            header_type = None
            header_content = None
            footer = None
            body = "Hello {{name}}"
        T.buttons = buttons
        return T()

    def _buttons_component(self, components):
        return next((c for c in components if c["type"] == "BUTTONS"), None)

    def test_a_url_button_carries_its_url(self):
        from src.services.whatsapp_service import build_meta_components
        comps = build_meta_components(self._template(
            [{"type": "URL", "text": "Apply now", "url": "https://kiosk.eko.in/"}]))
        btn = self._buttons_component(comps)["buttons"][0]
        assert btn == {"type": "URL", "text": "Apply now",
                       "url": "https://kiosk.eko.in/"}

    def test_a_phone_button_reaches_meta(self):
        # It used to be dropped silently, so a Call button composed in the UI
        # never appeared in the approved template.
        from src.services.whatsapp_service import build_meta_components
        comps = build_meta_components(self._template(
            [{"type": "PHONE_NUMBER", "text": "Call us",
              "phone_number": "+919911844469"}]))
        btn = self._buttons_component(comps)["buttons"][0]
        assert btn["type"] == "PHONE_NUMBER"
        assert btn["phone_number"] == "+919911844469"

    def test_a_url_button_without_a_url_is_refused_by_name(self):
        import pytest
        from src.services.whatsapp_service import build_meta_components
        with pytest.raises(ValueError, match="Apply now"):
            build_meta_components(self._template(
                [{"type": "URL", "text": "Apply now"}]))

    def test_a_phone_button_without_a_number_is_refused_by_name(self):
        import pytest
        from src.services.whatsapp_service import build_meta_components
        with pytest.raises(ValueError, match="Call us"):
            build_meta_components(self._template(
                [{"type": "PHONE_NUMBER", "text": "Call us"}]))

    def test_quick_replies_need_nothing_extra(self):
        from src.services.whatsapp_service import build_meta_components
        comps = build_meta_components(self._template(
            [{"type": "QUICK_REPLY", "text": "Tell me more"}]))
        assert self._buttons_component(comps)["buttons"][0] == {
            "type": "QUICK_REPLY", "text": "Tell me more"}


class TestSendTimeButtonComponents:
    """
    Meta wants parameters only where the approved template left a blank.
    A static URL and a phone number are already in the template; sending
    values for them is a parameter-count mismatch, not extra detail.
    """

    def test_phone_buttons_are_allowed_by_validation(self):
        import inspect

        from src.services import whatsapp_service
        source = inspect.getsource(whatsapp_service)
        # The guard used to list only QUICK_REPLY and URL, which stopped any
        # campaign whose template had a Call button before a message was sent.
        assert '["QUICK_REPLY", "URL", "PHONE_NUMBER"]' in source

    def test_a_static_url_button_sends_no_parameters(self):
        import inspect

        from src.services import whatsapp_service
        source = inspect.getsource(whatsapp_service)
        # Only a URL carrying a placeholder gets a parameter.
        assert 'btn_type == "URL" and "{{" in (btn.get("url") or "")' in source

    def test_a_dynamic_url_button_receives_the_tracking_link(self):
        import inspect

        from src.services import whatsapp_service
        source = inspect.getsource(whatsapp_service)
        idx = source.index('sub_type": "url"')
        # The token, which Meta appends to the approved base URL.
        assert "rec.tracking_token" in source[idx:idx + 500]


class TestDynamicUrlButtonSubmission:
    """
    Meta reviews the address people will land on, not the template, so a URL
    with a placeholder has to arrive with a worked example. Without one it
    refuses the whole submission: "component of type BUTTONS is missing
    expected field(s) (example)".
    """

    def _components(self, buttons):
        from src.services.whatsapp_service import build_meta_components

        class T:
            header_type = None
            header_content = None
            footer = None
            body = "Hello"
        T.buttons = buttons
        comps = build_meta_components(T())
        return next(c for c in comps if c["type"] == "BUTTONS")["buttons"]

    def test_a_dynamic_url_carries_an_example(self):
        btn = self._components(
            [{"type": "URL", "text": "Apply",
              "url": "https://indev.eko.in/autogmap/r/{{1}}"}])[0]
        assert "example" in btn
        assert "{{1}}" not in btn["example"][0]
        assert btn["example"][0].startswith("https://indev.eko.in/autogmap/r/")

    def test_a_static_url_needs_no_example(self):
        # Sending one would describe a placeholder the template does not have.
        btn = self._components(
            [{"type": "URL", "text": "Apply", "url": "https://kiosk.eko.in/"}])[0]
        assert "example" not in btn


def test_an_audience_carries_where_each_business_is_and_what_it_does():
    """
    The template agent picks the audience's language from the businesses'
    state. Contacts with only a name and phone left it guessing, and a
    Rajasthan audience got English templates.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from src.database import Base
    from src.models import Business
    from src.routers import audience
    from src.services import business_agent

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        for i, (district, category) in enumerate([("Jaipur", "Kirana store"), ("Ajmer", "Mobile phone shop")]):
            db.add(Business(business_id=f"B{i}", job_id="J1", name=f"Shop {i}", phone=f"+91980000001{i}",
                            category=category, state="Rajasthan", district=district,
                            source_query="q", dedup_key=f"k{i}"))
        db.commit()
        _, contacts = audience._build(db, audience.AudienceFilters(state="Rajasthan"), with_contacts=True)
        assert {c["state"] for c in contacts} == {"Rajasthan"}
        assert {c["category"] for c in contacts} == {"Kirana store", "Mobile phone shop"}

        summary = business_agent.summarise(contacts)
        assert summary["main_state"] == "Rajasthan"
        assert business_agent.language_for(summary) == "hi"
        assert {"name", "category", "district", "state"} <= set(summary["usable_fields"])
    finally:
        db.close()


# --- A demo campaign reaches its one number only (services/demo_account) ---

@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_a_demo_campaign_never_messages_another_number(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions(); camp = db.get(WhatsAppCampaign, "camp-test")
    camp.locked_to_phone = "+918700000000"; camp.skipped_count = 0; camp.pending_count = 1
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_not_called()
    db = sessions()
    try:
        rec = db.get(WhatsAppCampaignRecipient, "rec-test")
        assert rec.status == "SKIPPED" and "demo number" in rec.reason
    finally:
        db.close()


@patch("src.services.whatsapp_service.time.sleep", return_value=None)
def test_a_demo_campaign_messages_its_own_number(mock_sleep, mock_env, whatsapp_campaign_db):
    _, sessions = whatsapp_campaign_db
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    from src.services.meta_whatsapp_service import MetaWhatsAppService as WhatsAppProvider
    from unittest.mock import Mock
    db = sessions(); camp = db.get(WhatsAppCampaign, "camp-test")
    camp.locked_to_phone = db.get(WhatsAppCampaignRecipient, "rec-test").phone
    db.commit(); db.close()
    provider = Mock(spec=WhatsAppProvider)
    provider.find_approved_template.return_value = {"ok": True, "error": None,
                                                    "available": ["hello_world (en_US)"]}
    provider.send_template_message.return_value = (True, "msg1", "200", None, None)
    with patch("src.database.SessionLocal", side_effect=sessions), \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")
    provider.send_template_message.assert_called_once()
