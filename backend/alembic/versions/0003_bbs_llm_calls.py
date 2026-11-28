"""bbs llm calls

Log (and cache) of Claude calls made by the BBS drawing reader. New table only.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28 13:04:49.139396
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('bbs_llm_calls',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('cache_key', sa.String(length=64), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=True),
    sa.Column('drawing_id', sa.Integer(), nullable=True),
    sa.Column('purpose', sa.String(), nullable=False),
    sa.Column('model', sa.String(), nullable=False),
    sa.Column('prompt_version', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('cache_read_tokens', sa.Integer(), nullable=False),
    sa.Column('cost_usd', sa.Float(), nullable=False),
    sa.Column('response_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['drawing_id'], ['bbs_drawings.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_llm_calls', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_llm_calls_cache_key'), ['cache_key'], unique=False)
        batch_op.create_index(batch_op.f('ix_bbs_llm_calls_project_id'), ['project_id'], unique=False)




def downgrade() -> None:
    with op.batch_alter_table('bbs_llm_calls', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_llm_calls_project_id'))
        batch_op.drop_index(batch_op.f('ix_bbs_llm_calls_cache_key'))

    op.drop_table('bbs_llm_calls')

