"""quarterly plan: a deadline per achieved month on the PQS

Adds qp_pqs_sheets.ach_deadline_m1..m3 (empty = the 7th of the next month). Plain ADD COLUMN:
the table is never rebuilt, so no row is touched.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-21 20:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None

COLS = ('ach_deadline_m1', 'ach_deadline_m2', 'ach_deadline_m3')


def upgrade() -> None:
    for c in COLS:
        op.add_column('qp_pqs_sheets', sa.Column(c, sa.Date(), nullable=True))


def downgrade() -> None:
    for c in reversed(COLS):
        if op.get_bind().dialect.name == 'sqlite':
            op.execute(f'ALTER TABLE qp_pqs_sheets DROP COLUMN {c}')
        else:
            op.drop_column('qp_pqs_sheets', c)
