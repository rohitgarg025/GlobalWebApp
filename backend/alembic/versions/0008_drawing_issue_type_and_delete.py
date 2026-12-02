"""drawing register: issue type and soft delete

Each drawing revision is issued either GFC (good for construction) or as an Advance Copy;
revisions uploaded before this change are GFC. Drawings and revisions can be deleted: they are
marked deleted (who, when) and hidden, never removed, because BBS drawings keep a link to the
register revision they were read from. New nullable columns only, plus one with a default, so
no table is rebuilt.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29 13:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('drawing_revisions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('issue_type', sa.String(), nullable=False, server_default='GFC'))
        batch_op.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('deleted_by', sa.String(), nullable=True))
    with op.batch_alter_table('drawings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('deleted_by', sa.String(), nullable=True))


def downgrade() -> None:
    # plain DROP COLUMN (SQLite 3.35+): a batch rebuild of drawings fails while revisions point at it
    for table, cols in (('drawings', ('deleted_by', 'deleted_at')),
                        ('drawing_revisions', ('deleted_by', 'deleted_at', 'issue_type'))):
        for col in cols:
            op.drop_column(table, col)
