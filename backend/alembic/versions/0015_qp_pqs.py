"""quarterly plan: Planned Quantity Sheet (PQS) header and rows

New tables only: qp_pqs_sheets (one per plan, project area) and qp_pqs_rows
(high-level work items and the low-level rows under them).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18 12:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'qp_pqs_sheets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=False),
        sa.Column('total_area', sa.Float(), nullable=True),
        sa.Column('updated_by', sa.String(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['plan_id'], ['qp_plans.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_id'),
    )
    op.create_table(
        'qp_pqs_rows',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=False),
        sa.Column('parent_id', sa.Integer(), nullable=True),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('item_key', sa.String(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('est_total_qty', sa.Float(), nullable=True),
        sa.Column('executed_qty', sa.Float(), nullable=True),
        sa.Column('plan_m1', sa.Float(), nullable=True),
        sa.Column('plan_m2', sa.Float(), nullable=True),
        sa.Column('plan_m3', sa.Float(), nullable=True),
        sa.Column('ach_m1', sa.Float(), nullable=True),
        sa.Column('ach_m2', sa.Float(), nullable=True),
        sa.Column('ach_m3', sa.Float(), nullable=True),
        sa.Column('start_date', sa.Date(), nullable=True),
        sa.Column('finish_date', sa.Date(), nullable=True),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['plan_id'], ['qp_plans.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['parent_id'], ['qp_pqs_rows.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_qp_pqs_rows_plan_id', 'qp_pqs_rows', ['plan_id'])
    op.create_index('ix_qp_pqs_rows_parent_id', 'qp_pqs_rows', ['parent_id'])


def downgrade() -> None:
    op.drop_index('ix_qp_pqs_rows_parent_id', table_name='qp_pqs_rows')
    op.drop_index('ix_qp_pqs_rows_plan_id', table_name='qp_pqs_rows')
    op.drop_table('qp_pqs_rows')
    op.drop_table('qp_pqs_sheets')
