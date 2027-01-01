"""Change it by chat (Chat with DISHA): the changes DISHA proposed and applied, and files read in the chat, 1 Jan 2027. Additive.

Revision ID: f2b4d6e8a0c3
Revises: f1a3c5e7b9d2
"""
from alembic import op
import sqlalchemy as sa

revision = "f2b4d6e8a0c3"
down_revision = "f1a3c5e7b9d2"
branch_labels = None
depends_on = None


def upgrade():
    have = sa.inspect(op.get_bind())
    # A start (init_db) may already have made them from the models.
    if not have.has_table("chat_uploads"):
        op.create_table(
            "chat_uploads",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("user_id", sa.String(32), nullable=False),
            sa.Column("file_name", sa.String(255), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("format", sa.String(12), nullable=False),
            sa.Column("kind", sa.String(30), nullable=True),
            sa.Column("parsed", sa.JSON(), nullable=True),
            sa.Column("mapping", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="read"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_chat_uploads_user_id", "chat_uploads", ["user_id"])
        op.create_index("ix_chat_uploads_status", "chat_uploads", ["status"])
        op.create_index("ix_chat_uploads_created_at", "chat_uploads", ["created_at"])
    if not have.has_table("chat_changes"):
        op.create_table(
            "chat_changes",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("user_id", sa.String(32), nullable=False),
            sa.Column("actor_email", sa.String(255), nullable=False),
            sa.Column("action_id", sa.String(80), nullable=False),
            sa.Column("args", sa.JSON(), nullable=True),
            sa.Column("preview", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
            sa.Column("result", sa.JSON(), nullable=True),
            sa.Column("undo", sa.JSON(), nullable=True),
            sa.Column("upload_id", sa.String(32), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_chat_changes_user_id", "chat_changes", ["user_id"])
        op.create_index("ix_chat_changes_action_id", "chat_changes", ["action_id"])
        op.create_index("ix_chat_changes_status", "chat_changes", ["status"])
        op.create_index("ix_chat_changes_created_at", "chat_changes", ["created_at"])


def downgrade():
    op.drop_table("chat_changes")
    op.drop_table("chat_uploads")
