"""An Aadhaar's number blacked out by hand: when, and by whom

Documents brought back from Google Drive into DISHA's table (services/drive_uploads)
have their Aadhaar masked in the app (services/document_store.mask).

Revision ID: a9c3e5f7b1d2
Revises: e8b2d4f6a1c3
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'a9c3e5f7b1d2'
down_revision: Union[str, None] = 'e8b2d4f6a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('onboarding_documents', sa.Column('masked_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('onboarding_documents', sa.Column('masked_by', sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column('onboarding_documents', 'masked_by')
    op.drop_column('onboarding_documents', 'masked_at')
