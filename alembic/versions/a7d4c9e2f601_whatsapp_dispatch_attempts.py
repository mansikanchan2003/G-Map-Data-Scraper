"""Persist outbound WhatsApp dispatch attempts.

Additive only. account_id is nullable: campaigns created before accounts were
required keep sending with no backfill.
"""
from alembic import op
import sqlalchemy as sa

revision = "a7d4c9e2f601"
down_revision = "b4d6f8a0c2e5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "whatsapp_dispatch_attempts",
        sa.Column("dispatch_id", sa.String(32), primary_key=True),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("campaign_id", sa.String(32), sa.ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False),
        sa.Column("recipient_id", sa.String(32), sa.ForeignKey("whatsapp_campaign_recipients.recipient_id"), nullable=False),
        sa.Column("account_id", sa.String(32), sa.ForeignKey("whatsapp_accounts.account_id"), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("provider_message_id", sa.String(100), nullable=True),
        sa.Column("provider_status", sa.String(20), nullable=True),
        sa.Column("provider_code", sa.String(50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sending_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("recipient_id", "attempt_number", name="uq_dispatch_recipient_attempt"),
        sa.UniqueConstraint("idempotency_key", name="uq_dispatch_idempotency_key"),
        sa.UniqueConstraint("provider_message_id", name="uq_dispatch_provider_message"),
    )
    op.create_index("ix_whatsapp_dispatch_attempts_campaign_id", "whatsapp_dispatch_attempts", ["campaign_id"])
    op.create_index("ix_whatsapp_dispatch_attempts_recipient_id", "whatsapp_dispatch_attempts", ["recipient_id"])
    op.create_index("ix_whatsapp_dispatch_attempts_account_id", "whatsapp_dispatch_attempts", ["account_id"])
    op.create_index("ix_whatsapp_dispatch_attempts_state", "whatsapp_dispatch_attempts", ["state"])


def downgrade():
    op.drop_table("whatsapp_dispatch_attempts")
