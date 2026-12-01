"""bbs drawing read method

How a drawing is read: "cluster" (parts = drawing details, drawn bars as evidence, faster model
first) or "standard" (viewport regions on a grid). Existing drawings were read the standard way.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-01 10:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('read_method', sa.String(), nullable=False, server_default='standard'))


def downgrade() -> None:
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.drop_column('read_method')
