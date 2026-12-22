"""quarterly plan: drop the PQS rows' estimated and executed quantities (no longer used)

Removes qp_pqs_rows.est_total_qty ("Total Estimated Qty for Project") and
qp_pqs_rows.executed_qty ("Qty Executed till ..."). Their values are deleted.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-21 18:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == 'sqlite':
        # Never rebuild this table on SQLite: it references itself (parent_id ... ON DELETE
        # CASCADE), and dropping the old copy during a rebuild deletes every row under a
        # work item. SQLite 3.35+ drops a plain column in place.
        for col in ('est_total_qty', 'executed_qty'):
            op.execute(f'ALTER TABLE qp_pqs_rows DROP COLUMN {col}')
    else:
        op.drop_column('qp_pqs_rows', 'est_total_qty')
        op.drop_column('qp_pqs_rows', 'executed_qty')


def downgrade() -> None:
    # the columns come back empty: dropped values can't be restored
    op.add_column('qp_pqs_rows', sa.Column('est_total_qty', sa.Float(), nullable=True))
    op.add_column('qp_pqs_rows', sa.Column('executed_qty', sa.Float(), nullable=True))
