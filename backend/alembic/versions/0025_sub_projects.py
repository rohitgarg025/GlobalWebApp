"""sub-project master: the blocks / buildings / phases of each project

Every existing project gets one sub-project carrying its own name.

Revision ID: 0025
Revises: 0024
"""
from alembic import op
import sqlalchemy as sa

revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('sub_projects',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('code', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code'),
    sa.UniqueConstraint('project_id', 'name')
    )
    op.create_index(op.f('ix_sub_projects_project_id'), 'sub_projects', ['project_id'], unique=False)
    op.execute("INSERT INTO sub_projects (project_id, name, status, created_at) "
               "SELECT id, name, 'active', CURRENT_TIMESTAMP FROM projects")


def downgrade() -> None:
    op.drop_index(op.f('ix_sub_projects_project_id'), table_name='sub_projects')
    op.drop_table('sub_projects')
