"""Add minimal task-correlated evidence for outbound WhatsApp effects."""
from alembic import op
import sqlalchemy as sa


revision = "f3a8c1d6e902"
down_revision = "e7c4a1d9b302"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_inbound_effects",
        sa.Column("effect_id", sa.String(32), primary_key=True),
        sa.Column("task_sequence_id", sa.Integer(), nullable=False),
        sa.Column("task_message_id", sa.String(32), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("provider_account_id", sa.String(100), nullable=True),
        sa.Column("effect_type", sa.String(40), nullable=False),
        sa.Column("affected_record_id", sa.String(32), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("provider_ack_id", sa.String(100), nullable=True),
        sa.Column("provider_status", sa.String(12), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "state IN ('DATABASE_COMMITTED', 'PROVIDER_ACKNOWLEDGED', 'PROVIDER_REJECTED', 'OUTCOME_UNKNOWN')",
            name="ck_whatsapp_inbound_effect_state",
        ),
        sa.ForeignKeyConstraint(["task_sequence_id"], ["whatsapp_inbound_tasks.sequence_id"],
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_message_id"], ["whatsapp_messages.message_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["phone"], ["whatsapp_conversations.phone"], ondelete="CASCADE"),
    )
    op.create_index("ix_whatsapp_inbound_effects_task_sequence_id", "whatsapp_inbound_effects",
                    ["task_sequence_id"])
    op.create_index("ix_whatsapp_inbound_effects_task_message_id", "whatsapp_inbound_effects",
                    ["task_message_id"])
    op.create_index("ix_whatsapp_inbound_effects_phone", "whatsapp_inbound_effects", ["phone"])
    op.create_index("ix_whatsapp_inbound_effect_task_created", "whatsapp_inbound_effects",
                    ["task_sequence_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_whatsapp_inbound_effect_task_created", table_name="whatsapp_inbound_effects")
    op.drop_index("ix_whatsapp_inbound_effects_phone", table_name="whatsapp_inbound_effects")
    op.drop_index("ix_whatsapp_inbound_effects_task_message_id", table_name="whatsapp_inbound_effects")
    op.drop_index("ix_whatsapp_inbound_effects_task_sequence_id", table_name="whatsapp_inbound_effects")
    op.drop_table("whatsapp_inbound_effects")
