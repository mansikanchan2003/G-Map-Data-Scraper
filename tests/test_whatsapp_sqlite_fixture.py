"""Isolated SQLite foundation for WhatsApp campaign dispatch tests."""
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base
from src.models.app_setting import AppSetting
from src.models.whatsapp import (
    WhatsAppAccount,
    WhatsAppCampaign,
    WhatsAppCampaignRecipient,
    WhatsAppDispatchAttempt,
    WhatsAppTemplate,
)
from src.services.whatsapp_service import WhatsAppCampaignService


@pytest.fixture
def whatsapp_campaign_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    seed = sessions()
    seed.add_all([
        WhatsAppAccount(account_id="acct-test", phone_number="+919999999999", status="Connected"),
        WhatsAppTemplate(template_id="temp-test", name="hello_world", body="hello {{name}}",
                         meta_template_name="hello_world", language_code="en_US", status="Active"),
        AppSetting(key="whatsapp_account_id", value="acct-test"),
        WhatsAppCampaign(campaign_id="camp-test", name="SQLite fixture", template_id="temp-test",
                         account_id="acct-test", data_source_type="upload", status="PENDING",
                         total_contacts=1, pending_count=1),
        WhatsAppCampaignRecipient(recipient_id="rec-test", campaign_id="camp-test",
                                  phone="+919888888888", name="Synthetic", status="PENDING"),
    ])
    seed.commit()
    try:
        yield engine, sessions
    finally:
        seed.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_sqlite_campaign_fixture_persists_dispatch_without_network(whatsapp_campaign_db):
    engine, sessions = whatsapp_campaign_db
    assert engine.dialect.name == "sqlite"
    db = sessions()
    try:
        assert db.get(WhatsAppCampaign, "camp-test") is not None
        assert db.get(WhatsAppCampaignRecipient, "rec-test") is not None
    finally:
        db.close()

    def isolated_session():
        return sessions()

    from src.services.meta_whatsapp_service import MetaWhatsAppService as provider
    from unittest.mock import Mock
    mocked_provider = Mock(spec=provider)
    mocked_provider.find_approved_template.return_value = {
        "ok": True, "error": None, "available": ["hello_world (en_US)"]
    }
    mocked_provider.send_template_message.return_value = (
        True, "synthetic-message", "200", None, None
    )
    with patch("src.database.SessionLocal", side_effect=isolated_session) as session_factory, \
         patch("src.services.whatsapp_service.MetaWhatsAppService", return_value=mocked_provider):
        WhatsAppCampaignService(None).execute_campaign("camp-test")

    assert session_factory.call_count >= 1
    mocked_provider.send_template_message.assert_called_once()
    check = sessions()
    try:
        dispatch = check.query(WhatsAppDispatchAttempt).one()
        assert dispatch.campaign_id == "camp-test"
        assert dispatch.recipient_id == "rec-test"
        assert dispatch.account_id == "acct-test"
        assert check.get(WhatsAppCampaignRecipient, "rec-test").status == "SENT"
    finally:
        check.close()
