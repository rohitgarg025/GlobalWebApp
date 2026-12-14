"""contract management: contract_jobs table

One row per contract extraction run (Claude or the private AI), marked as a tender or a potential
project by the user. Runs are not tied to a project.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-10 10:00:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def _json():
    return sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')


def upgrade() -> None:
    op.create_table('contract_jobs',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('engine', sa.String(), nullable=False),
    sa.Column('file_name', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('progress', sa.Float(), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('result', _json(), nullable=True),
    sa.Column('category', sa.String(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('contract_jobs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_contract_jobs_created_by'), ['created_by'], unique=False)
        batch_op.create_index(batch_op.f('ix_contract_jobs_category'), ['category'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('contract_jobs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_contract_jobs_category'))
        batch_op.drop_index(batch_op.f('ix_contract_jobs_created_by'))
    op.drop_table('contract_jobs')
