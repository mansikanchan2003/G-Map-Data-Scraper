"""Persist and fence onboarding work for inbound WhatsApp messages.

PROCESSING work that loses its lease is quarantined as UNCERTAIN by the
consumer; it is not replayed automatically because it may have sent a reply.
"""
from alembic import op
import sqlalchemy as sa


revision = "d4b1e8c2a670"
down_revision = "c2f5a8d1e4b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_inbound_tasks",
        sa.Column("sequence_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("message_id", sa.String(32), nullable=False),
        sa.Column("provider_message_id", sa.String(100), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("provider_account_id", sa.String(100), nullable=True),
        sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=True),
        sa.Column("fencing_token", sa.Integer(), server_default="0", nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uncertain_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'UNCERTAIN', 'RELEASED')",
            name="ck_whatsapp_inbound_task_status",
        ),
        sa.ForeignKeyConstraint(["message_id"], ["whatsapp_messages.message_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["phone"], ["whatsapp_conversations.phone"], ondelete="CASCADE"),
        sa.UniqueConstraint("message_id", name="uq_whatsapp_inbound_task_message"),
        sa.UniqueConstraint("provider_message_id", name="uq_whatsapp_inbound_task_provider"),
    )
    op.create_index(
        "ix_whatsapp_inbound_task_phone_status_sequence",
        "whatsapp_inbound_tasks", ["phone", "status", "sequence_id"],
    )
    op.create_index(
        "ix_whatsapp_inbound_task_status_lease",
        "whatsapp_inbound_tasks", ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_whatsapp_inbound_task_status_lease", table_name="whatsapp_inbound_tasks")
    op.drop_index("ix_whatsapp_inbound_task_phone_status_sequence", table_name="whatsapp_inbound_tasks")
    op.drop_table("whatsapp_inbound_tasks")
