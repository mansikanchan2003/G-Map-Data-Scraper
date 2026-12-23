"""Add nullable ownership and lease metadata to WhatsApp dispatch attempts."""
from alembic import op
import sqlalchemy as sa


revision = "b1e4c7d9a2f6"
down_revision = "a7d4c9e2f601"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_dispatch_attempts",
        sa.Column("worker_owner_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "whatsapp_dispatch_attempts",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "whatsapp_dispatch_attempts",
        sa.Column("fencing_token", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("whatsapp_dispatch_attempts", "fencing_token")
    op.drop_column("whatsapp_dispatch_attempts", "lease_expires_at")
    op.drop_column("whatsapp_dispatch_attempts", "worker_owner_id")
