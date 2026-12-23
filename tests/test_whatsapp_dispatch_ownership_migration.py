import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import BigInteger, DateTime, String, create_engine, inspect, text

from src.models.whatsapp import WhatsAppDispatchAttempt


def test_dispatch_ownership_model_and_migration_round_trip_preserves_rows():
    columns = WhatsAppDispatchAttempt.__table__.c
    assert isinstance(columns.worker_owner_id.type, String)
    assert columns.worker_owner_id.nullable
    assert isinstance(columns.lease_expires_at.type, DateTime)
    assert columns.lease_expires_at.type.timezone
    assert columns.lease_expires_at.nullable
    assert isinstance(columns.fencing_token.type, BigInteger)
    assert columns.fencing_token.nullable

    path = Path(__file__).parents[1] / "alembic/versions/b1e4c7d9a2f6_dispatch_attempt_ownership.py"
    spec = importlib.util.spec_from_file_location("dispatch_ownership_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE whatsapp_dispatch_attempts (
                    dispatch_id VARCHAR(32) PRIMARY KEY,
                    idempotency_key VARCHAR(64) NOT NULL,
                    campaign_id VARCHAR(32) NOT NULL,
                    recipient_id VARCHAR(32) NOT NULL,
                    account_id VARCHAR(32) NOT NULL,
                    attempt_number INTEGER NOT NULL,
                    state VARCHAR(24) NOT NULL,
                    provider_message_id VARCHAR(100),
                    provider_status VARCHAR(20),
                    provider_code VARCHAR(50),
                    created_at DATETIME NOT NULL,
                    sending_at DATETIME,
                    completed_at DATETIME
                )
            """))
            conn.execute(text("""INSERT INTO whatsapp_dispatch_attempts
                (dispatch_id,idempotency_key,campaign_id,recipient_id,account_id,attempt_number,state,created_at)
                VALUES ('old','rec:1','camp','rec','acct',1,'FAILED',CURRENT_TIMESTAMP)"""))
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            assert {c["name"] for c in inspect(conn).get_columns("whatsapp_dispatch_attempts")} >= {
                "worker_owner_id", "lease_expires_at", "fencing_token"
            }
            row = conn.execute(text("SELECT dispatch_id, worker_owner_id, lease_expires_at, fencing_token "
                                    "FROM whatsapp_dispatch_attempts WHERE dispatch_id='old'")).one()
            assert row == ("old", None, None, None)
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
            names = {c["name"] for c in inspect(conn).get_columns("whatsapp_dispatch_attempts")}
            assert not {"worker_owner_id", "lease_expires_at", "fencing_token"} & names
            assert conn.execute(text("SELECT dispatch_id FROM whatsapp_dispatch_attempts")).scalar_one() == "old"
    finally:
        engine.dispose()
