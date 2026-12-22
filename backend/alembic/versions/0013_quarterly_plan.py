"""quarterly plan: planned vs achieved quantities per project and FY quarter

New tables only: qp_plans (project + FY quarter), qp_plan_months (3 per plan, with remarks)
and qp_plan_values (planned / achieved quantity per work item per month).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17 12:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'qp_plans',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('fy_year', sa.Integer(), nullable=False),
        sa.Column('quarter', sa.Integer(), nullable=False),
        sa.Column('created_by', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'fy_year', 'quarter'),
    )
    op.create_index('ix_qp_plans_project_id', 'qp_plans', ['project_id'])
    op.create_table(
        'qp_plan_months',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=False),
        sa.Column('month', sa.String(), nullable=False),
        sa.Column('plan_remarks', sa.Text(), nullable=True),
        sa.Column('achieve_remarks', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['plan_id'], ['qp_plans.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_id', 'month'),
    )
    op.create_index('ix_qp_plan_months_plan_id', 'qp_plan_months', ['plan_id'])
    op.create_table(
        'qp_plan_values',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('plan_month_id', sa.Integer(), nullable=False),
        sa.Column('item_key', sa.String(), nullable=False),
        sa.Column('planned_qty', sa.Float(), nullable=True),
        sa.Column('achieved_qty', sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(['plan_month_id'], ['qp_plan_months.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_month_id', 'item_key'),
    )
    op.create_index('ix_qp_plan_values_plan_month_id', 'qp_plan_values', ['plan_month_id'])


def downgrade() -> None:
    op.drop_index('ix_qp_plan_values_plan_month_id', table_name='qp_plan_values')
    op.drop_table('qp_plan_values')
    op.drop_index('ix_qp_plan_months_plan_id', table_name='qp_plan_months')
    op.drop_table('qp_plan_months')
    op.drop_index('ix_qp_plans_project_id', table_name='qp_plans')
    op.drop_table('qp_plans')
