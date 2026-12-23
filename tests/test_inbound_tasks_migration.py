import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_inbound_task_migration_up_and_down_on_isolated_sqlite():
    migration_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / \
        "d4b1e8c2a670_durable_whatsapp_inbound_tasks.py"
    spec = importlib.util.spec_from_file_location("inbound_tasks_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            metadata = sa.MetaData()
            sa.Table("whatsapp_conversations", metadata,
                     sa.Column("phone", sa.String(20), primary_key=True))
            sa.Table("whatsapp_messages", metadata,
                     sa.Column("message_id", sa.String(32), primary_key=True),
                     sa.Column("phone", sa.String(20),
                               sa.ForeignKey("whatsapp_conversations.phone"), nullable=False))
            metadata.create_all(connection)
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                migration.upgrade()

            inspector = sa.inspect(connection)
            assert "whatsapp_inbound_tasks" in inspector.get_table_names()
            indexes = {index["name"] for index in inspector.get_indexes("whatsapp_inbound_tasks")}
            assert indexes == {
                "ix_whatsapp_inbound_task_phone_status_sequence",
                "ix_whatsapp_inbound_task_status_lease",
            }
            uniques = {item["name"] for item in inspector.get_unique_constraints("whatsapp_inbound_tasks")}
            assert uniques == {
                "uq_whatsapp_inbound_task_message",
                "uq_whatsapp_inbound_task_provider",
            }
            with Operations.context(context):
                migration.downgrade()
            assert "whatsapp_inbound_tasks" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_inbound_review_migration_up_and_down_on_isolated_sqlite():
    root = Path(__file__).resolve().parents[1] / "alembic" / "versions"

    def load(name, module_name):
        spec = importlib.util.spec_from_file_location(module_name, root / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    task_migration = load("d4b1e8c2a670_durable_whatsapp_inbound_tasks.py", "inbound_tasks_for_review_migration")
    review_migration = load("e7c4a1d9b302_inbound_task_operator_reviews.py", "inbound_review_migration")
    engine = sa.create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE whatsapp_messages (message_id VARCHAR(32) PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE whatsapp_conversations (phone VARCHAR(20) PRIMARY KEY)")
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                task_migration.upgrade()
                review_migration.upgrade()
                inspector = sa.inspect(connection)
                assert "whatsapp_inbound_task_reviews" in inspector.get_table_names()
                columns = {c["name"] for c in inspector.get_columns("whatsapp_inbound_tasks")}
                assert "reconciliation_version" in columns
                review_migration.downgrade()
                assert "whatsapp_inbound_task_reviews" not in sa.inspect(connection).get_table_names()
                assert "reconciliation_version" not in {
                    c["name"] for c in sa.inspect(connection).get_columns("whatsapp_inbound_tasks")}
                task_migration.downgrade()
    finally:
        engine.dispose()


def test_inbound_effect_evidence_migration_up_and_down_on_isolated_sqlite():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / \
        "f3a8c1d6e902_inbound_effect_evidence.py"
    spec = importlib.util.spec_from_file_location("inbound_effect_evidence_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE whatsapp_conversations (phone VARCHAR(20) PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE whatsapp_messages (message_id VARCHAR(32) PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE whatsapp_inbound_tasks (sequence_id INTEGER PRIMARY KEY)")
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                migration.upgrade()
            inspector = sa.inspect(connection)
            assert "whatsapp_inbound_effects" in inspector.get_table_names()
            assert {index["name"] for index in inspector.get_indexes("whatsapp_inbound_effects")} == {
                "ix_whatsapp_inbound_effects_task_sequence_id",
                "ix_whatsapp_inbound_effects_task_message_id",
                "ix_whatsapp_inbound_effects_phone",
                "ix_whatsapp_inbound_effect_task_created",
            }
            assert {tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys(
                "whatsapp_inbound_effects")} == {("task_sequence_id",), ("task_message_id",), ("phone",)}
            with Operations.context(context):
                migration.downgrade()
            assert "whatsapp_inbound_effects" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_inbound_outbox_migration_up_and_down_on_isolated_sqlite():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / \
        "f4b9d2e7a103_inbound_whatsapp_outbox.py"
    spec = importlib.util.spec_from_file_location("inbound_whatsapp_outbox_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE whatsapp_conversations (phone VARCHAR(20) PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE whatsapp_messages (message_id VARCHAR(32) PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE whatsapp_inbound_tasks (sequence_id INTEGER PRIMARY KEY)")
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                migration.upgrade()
            inspector = sa.inspect(connection)
            assert "whatsapp_outbound_intents" in inspector.get_table_names()
            assert {item["name"] for item in inspector.get_unique_constraints("whatsapp_outbound_intents")} == {
                "uq_whatsapp_outbound_intent_id", "uq_outbound_intent_task_effect", "uq_outbound_intent_message",
            }
            assert {item["name"] for item in inspector.get_check_constraints("whatsapp_outbound_intents")} == {
                "ck_whatsapp_outbound_intent_state",
            }
            assert {index["name"] for index in inspector.get_indexes("whatsapp_outbound_intents")} == {
                "ix_whatsapp_outbound_intents_task_sequence_id",
                "ix_whatsapp_outbound_intents_task_message_id",
                "ix_whatsapp_outbound_intents_phone",
                "ix_outbound_intent_phone_state_sequence",
                "ix_outbound_intent_state_lease",
            }
            assert len(inspector.get_foreign_keys("whatsapp_outbound_intents")) == 4
            with Operations.context(context):
                migration.downgrade()
            assert "whatsapp_outbound_intents" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()
