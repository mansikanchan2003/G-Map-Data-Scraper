"""An "Other" hiring type and a search's own label (1 Dec 2026)

Revision ID: d4f6b8a0c2e3
Revises: c3e5a7b9d1f2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'd4f6b8a0c2e3'
down_revision: Union[str, None] = 'c3e5a7b9d1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('businesses', sa.Column('for_other', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('businesses', sa.Column('labels', sa.String(length=500), nullable=True))
    op.create_index('ix_businesses_for_other', 'businesses', ['for_other'])
    op.add_column('jobs', sa.Column('label', sa.String(length=60), nullable=True))
    op.create_index('ix_jobs_label', 'jobs', ['label'])


def downgrade() -> None:
    op.drop_index('ix_jobs_label', table_name='jobs')
    op.drop_column('jobs', 'label')
    op.drop_index('ix_businesses_for_other', table_name='businesses')
    op.drop_column('businesses', 'labels')
    op.drop_column('businesses', 'for_other')
