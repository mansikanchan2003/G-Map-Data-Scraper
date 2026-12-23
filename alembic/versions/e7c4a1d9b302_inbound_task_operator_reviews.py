"""Add audited operator review records for quarantined inbound tasks."""
from alembic import op
import sqlalchemy as sa


revision = "e7c4a1d9b302"
down_revision = "d4b1e8c2a670"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_inbound_tasks",
        sa.Column("reconciliation_version", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_table(
        "whatsapp_inbound_task_reviews",
        sa.Column("review_id", sa.String(32), primary_key=True),
        sa.Column("task_sequence_id", sa.Integer(), nullable=False),
        sa.Column("task_message_id", sa.String(32), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("operator_id", sa.String(32), nullable=True),
        sa.Column("operator_email", sa.String(200), nullable=False),
        sa.Column("operator_role", sa.String(20), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("action IN ('KEEP_UNCERTAIN', 'RELEASE')", name="ck_inbound_review_action"),
        sa.UniqueConstraint("task_sequence_id", "version", name="uq_inbound_task_review_version"),
    )
    op.create_index("ix_whatsapp_inbound_task_reviews_task_sequence_id",
                    "whatsapp_inbound_task_reviews", ["task_sequence_id"])
    op.create_index("ix_whatsapp_inbound_task_reviews_task_message_id",
                    "whatsapp_inbound_task_reviews", ["task_message_id"])
    op.create_index("ix_whatsapp_inbound_task_reviews_phone",
                    "whatsapp_inbound_task_reviews", ["phone"])
    op.create_index("ix_inbound_task_review_task_version",
                    "whatsapp_inbound_task_reviews", ["task_sequence_id", "version"])


def downgrade() -> None:
    op.drop_index("ix_inbound_task_review_task_version", table_name="whatsapp_inbound_task_reviews")
    op.drop_index("ix_whatsapp_inbound_task_reviews_phone", table_name="whatsapp_inbound_task_reviews")
    op.drop_index("ix_whatsapp_inbound_task_reviews_task_message_id", table_name="whatsapp_inbound_task_reviews")
    op.drop_index("ix_whatsapp_inbound_task_reviews_task_sequence_id", table_name="whatsapp_inbound_task_reviews")
    op.drop_table("whatsapp_inbound_task_reviews")
    op.drop_column("whatsapp_inbound_tasks", "reconciliation_version")
