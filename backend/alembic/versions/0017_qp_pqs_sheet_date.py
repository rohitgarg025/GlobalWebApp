"""quarterly plan: the PQS sheet's date (set when first saved, kept on later saves)

Adds qp_pqs_sheets.created_on; existing sheets take the date they were last saved.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-19 12:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('qp_pqs_sheets') as batch:
        batch.add_column(sa.Column('created_on', sa.Date(), nullable=True))
    if op.get_bind().dialect.name == 'sqlite':
        op.execute("UPDATE qp_pqs_sheets SET created_on = date(updated_at) WHERE updated_at IS NOT NULL")
    else:
        op.execute("UPDATE qp_pqs_sheets SET created_on = CAST(updated_at AS DATE) WHERE updated_at IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table('qp_pqs_sheets') as batch:
        batch.drop_column('created_on')
