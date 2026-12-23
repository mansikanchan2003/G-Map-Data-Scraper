"""Chat with DISHA: the queue of questions waiting for Claude CLI (additive)."""
from alembic import op
import sqlalchemy as sa


revision = "a9d3c7e1f205"
down_revision = "f4b9d2e7a103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "disha_chat_questions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="waiting"),
        sa.Column("lang", sa.String(12), nullable=False, server_default="en"),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column("cache_key", sa.String(64), nullable=False),
        sa.Column("context_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("answer", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_disha_chat_questions_user_id", "disha_chat_questions", ["user_id"])
    op.create_index("ix_disha_chat_questions_status", "disha_chat_questions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_disha_chat_questions_status", table_name="disha_chat_questions")
    op.drop_index("ix_disha_chat_questions_user_id", table_name="disha_chat_questions")
    op.drop_table("disha_chat_questions")
