"""Eko's own harness: its saved rule versions and what the harness stopped (services/harness), 1 Jan 2027. Additive.

Revision ID: f1a3c5e7b9d2
Revises: c4e8a2f6b1d3
"""
from alembic import op
import sqlalchemy as sa

revision = "f1a3c5e7b9d2"
down_revision = "c4e8a2f6b1d3"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    # A start (init_db) may already have made them from the models.
    if not inspector.has_table("harness_versions"):
        op.create_table(
            "harness_versions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("rules", sa.JSON(), nullable=False),
            sa.Column("saved_by", sa.String(200), nullable=False),
            sa.Column("note", sa.String(300), nullable=True),
            sa.Column("restored_from", sa.Integer(), nullable=True),
            sa.Column("platform_version", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_harness_versions_version", "harness_versions", ["version"], unique=True)
        op.create_index("ix_harness_versions_created_at", "harness_versions", ["created_at"])
    if not inspector.has_table("harness_events"):
        op.create_table(
            "harness_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("layer", sa.String(20), nullable=False),
            sa.Column("rule_id", sa.String(80), nullable=False),
            sa.Column("action", sa.String(20), nullable=False),
            sa.Column("source", sa.String(20), nullable=False),
        )
        op.create_index("ix_harness_events_at", "harness_events", ["at"])
        op.create_index("ix_harness_events_rule_id", "harness_events", ["rule_id"])


def downgrade():
    op.drop_table("harness_events")
    op.drop_table("harness_versions")
