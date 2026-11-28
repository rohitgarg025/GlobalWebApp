"""bbs run source drawing

The draft BBS generated automatically when a drawing is read remembers that drawing.
One nullable column; existing runs keep NULL.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28 18:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bbs_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source_drawing_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_bbs_runs_source_drawing_id', ['source_drawing_id'], unique=False)
        batch_op.create_foreign_key('fk_bbs_runs_source_drawing_id', 'bbs_drawings', ['source_drawing_id'], ['id'])


def downgrade() -> None:
    with op.batch_alter_table('bbs_runs', schema=None) as batch_op:
        batch_op.drop_constraint('fk_bbs_runs_source_drawing_id', type_='foreignkey')
        batch_op.drop_index('ix_bbs_runs_source_drawing_id')
        batch_op.drop_column('source_drawing_id')
