"""Partner API for Pranjal's Google Ads dashboard: notes on Kiosk form leads, reply idempotency keys (additive)."""
from alembic import op
import sqlalchemy as sa


revision = "b9e1c3d5f7a2"
down_revision = "a9d3c7e1f205"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kiosk_lead_comments",
        sa.Column("comment_id", sa.String(32), primary_key=True),
        sa.Column("lead_id", sa.String(64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_kiosk_lead_comments_lead_id", "kiosk_lead_comments", ["lead_id"])
    op.create_table(
        "partner_reply_keys",
        sa.Column("caller", sa.String(40), primary_key=True),
        sa.Column("idempotency_key", sa.String(100), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("message_id", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("partner_reply_keys")
    op.drop_index("ix_kiosk_lead_comments_lead_id", table_name="kiosk_lead_comments")
    op.drop_table("kiosk_lead_comments")
