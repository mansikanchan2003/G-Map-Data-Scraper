"""Add account-scoped idempotent WhatsApp usage facts."""
from alembic import op
import sqlalchemy as sa

revision = "c2f5a8d1e4b7"
down_revision = "b1e4c7d9a2f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_usage_events",
        sa.Column("event_id", sa.String(32), primary_key=True),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("account_id", sa.String(32), sa.ForeignKey("whatsapp_accounts.account_id"), nullable=False),
        sa.Column("dispatch_id", sa.String(32), sa.ForeignKey("whatsapp_dispatch_attempts.dispatch_id"), nullable=True),
        sa.Column("provider_message_id", sa.String(100), nullable=True),
        sa.Column("usage_type", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("provider_metadata", sa.JSON(), nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_whatsapp_usage_idempotency"),
    )
    op.create_index("ix_whatsapp_usage_events_account_id", "whatsapp_usage_events", ["account_id"])
    op.create_index("ix_whatsapp_usage_events_dispatch_id", "whatsapp_usage_events", ["dispatch_id"])
    op.create_index("ix_whatsapp_usage_events_provider_message_id", "whatsapp_usage_events", ["provider_message_id"])


def downgrade() -> None:
    op.drop_table("whatsapp_usage_events")
