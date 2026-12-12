"""A demo campaign that can reach one number only

The demo account (services/demo_account) shows the WhatsApp journey live on
one number; its campaigns carry that number and are refused for any other.

Revision ID: e8b2d4f6a1c3
Revises: d4f6b8a0c2e3
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e8b2d4f6a1c3'
down_revision: Union[str, None] = 'd4f6b8a0c2e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('whatsapp_campaigns', sa.Column('locked_to_phone', sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column('whatsapp_campaigns', 'locked_to_phone')
