"""Kiosk-website lead nudges: what each application has been sent (additive)."""
from alembic import op
import sqlalchemy as sa


revision = "c4e8a2f6b1d3"
down_revision = "b9e1c3d5f7a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "website_nudges",
        sa.Column("lead_id", sa.String(64), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("bank", sa.String(10), nullable=False),
        sa.Column("language", sa.String(10), nullable=False),
        sa.Column("step", sa.String(20), nullable=False),
        sa.Column("pending_item", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("sent_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("series_sent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("moved_after_nudge", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("moved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("history", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_website_nudges_phone", "website_nudges", ["phone"])
    op.create_index("ix_website_nudges_status", "website_nudges", ["status"])


def downgrade() -> None:
    op.drop_index("ix_website_nudges_status", table_name="website_nudges")
    op.drop_index("ix_website_nudges_phone", table_name="website_nudges")
    op.drop_table("website_nudges")
