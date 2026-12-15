"""pinTwin as the second sign-in step: the user's pinTwin mobile and a keyed PIN fingerprint

Revision ID: c3e5a7b9d1f4
Revises: b4d6f8a0c2e5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c3e5a7b9d1f4'
down_revision: Union[str, None] = 'b4d6f8a0c2e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('pintwin_mobile', sa.String(length=10), nullable=True))
    op.add_column('users', sa.Column('pintwin_pin_hash', sa.String(length=64), nullable=True))
    op.add_column('users', sa.Column('pintwin_set_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'pintwin_set_at')
    op.drop_column('users', 'pintwin_pin_hash')
    op.drop_column('users', 'pintwin_mobile')
