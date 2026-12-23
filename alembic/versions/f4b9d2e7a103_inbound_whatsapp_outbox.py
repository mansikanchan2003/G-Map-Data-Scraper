"""Add disabled-by-default transactional Inbox outbound outbox."""
from alembic import op
import sqlalchemy as sa


revision = "f4b9d2e7a103"
down_revision = "f3a8c1d6e902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_outbound_intents",
        sa.Column("sequence_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("intent_id", sa.String(32), nullable=False),
        sa.Column("task_sequence_id", sa.Integer(), nullable=False),
        sa.Column("task_message_id", sa.String(32), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("provider_account_id", sa.String(100), nullable=True),
        sa.Column("effect_key", sa.String(120), nullable=False),
        sa.Column("message_id", sa.String(32), nullable=False),
        sa.Column("dispatch_kind", sa.String(20), nullable=False),
        sa.Column("dispatch_options", sa.JSON(), nullable=True),
        sa.Column("state", sa.String(24), server_default="READY", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=True),
        sa.Column("fencing_token", sa.Integer(), server_default="0", nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_ack_id", sa.String(100), nullable=True),
        sa.Column("provider_status", sa.String(12), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sending_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('READY', 'CLAIMED', 'SENDING', 'ACKNOWLEDGED', 'REJECTED', 'UNCERTAIN', 'CANCELLED')",
            name="ck_whatsapp_outbound_intent_state",
        ),
        sa.UniqueConstraint("intent_id", name="uq_whatsapp_outbound_intent_id"),
        sa.UniqueConstraint("task_sequence_id", "effect_key", name="uq_outbound_intent_task_effect"),
        sa.UniqueConstraint("message_id", name="uq_outbound_intent_message"),
        sa.ForeignKeyConstraint(["task_sequence_id"], ["whatsapp_inbound_tasks.sequence_id"],
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_message_id"], ["whatsapp_messages.message_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["phone"], ["whatsapp_conversations.phone"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["whatsapp_messages.message_id"], ondelete="CASCADE"),
    )
    op.create_index("ix_whatsapp_outbound_intents_task_sequence_id", "whatsapp_outbound_intents",
                    ["task_sequence_id"])
    op.create_index("ix_whatsapp_outbound_intents_task_message_id", "whatsapp_outbound_intents",
                    ["task_message_id"])
    op.create_index("ix_whatsapp_outbound_intents_phone", "whatsapp_outbound_intents", ["phone"])
    op.create_index("ix_outbound_intent_phone_state_sequence", "whatsapp_outbound_intents",
                    ["phone", "state", "sequence_id"])
    op.create_index("ix_outbound_intent_state_lease", "whatsapp_outbound_intents", ["state", "lease_expires_at"])


def downgrade() -> None:
    op.drop_index("ix_outbound_intent_state_lease", table_name="whatsapp_outbound_intents")
    op.drop_index("ix_outbound_intent_phone_state_sequence", table_name="whatsapp_outbound_intents")
    op.drop_index("ix_whatsapp_outbound_intents_phone", table_name="whatsapp_outbound_intents")
    op.drop_index("ix_whatsapp_outbound_intents_task_message_id", table_name="whatsapp_outbound_intents")
    op.drop_index("ix_whatsapp_outbound_intents_task_sequence_id", table_name="whatsapp_outbound_intents")
    op.drop_table("whatsapp_outbound_intents")
