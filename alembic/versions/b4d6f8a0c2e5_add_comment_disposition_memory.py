"""What a note's words set, and what was there before: Undo, and learning from corrections

Revision ID: b4d6f8a0c2e5
Revises: a9c3e5f7b1d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b4d6f8a0c2e5'
down_revision: Union[str, None] = 'a9c3e5f7b1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = [
    ('applied_disposition', sa.String(40)), ('applied_phrase', sa.String(200)),
    ('applied_at', sa.DateTime(timezone=True)), ('previous_disposition', sa.String(40)),
    ('previous_by', sa.String(200)), ('previous_at', sa.DateTime(timezone=True)), ('previous_note', sa.Text()),
    ('undone_at', sa.DateTime(timezone=True)), ('undone_by', sa.String(200)), ('corrected_to', sa.String(40)),
]


def upgrade() -> None:
    for name, kind in COLUMNS:
        op.add_column('application_comments', sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(COLUMNS):
        op.drop_column('application_comments', name)
