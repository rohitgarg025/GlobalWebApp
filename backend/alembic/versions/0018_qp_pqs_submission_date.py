"""quarterly plan: the PQS submission date (planned quantities lock on it)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-21 12:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('qp_pqs_sheets') as batch:
        batch.add_column(sa.Column('submission_date', sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('qp_pqs_sheets') as batch:
        batch.drop_column('submission_date')
