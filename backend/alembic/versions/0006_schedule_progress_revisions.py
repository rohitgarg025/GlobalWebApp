"""schedule progress and revisions

Dated progress entries per activity (with the latest values cached on pm_activities),
and numbered schedule revisions: Rev 0 is the baseline, later ones are published with a reason.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30 09:00:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A pre-Alembic database gets pm_activities from today's model, so the columns may exist.
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('pm_activities')}
    new_cols = [
        sa.Column('actual_start', sa.Date(), nullable=True),
        sa.Column('actual_finish', sa.Date(), nullable=True),
        sa.Column('percent_complete', sa.Float(), nullable=True),
        sa.Column('qty_done', sa.Float(), nullable=True),
    ]
    missing = [c for c in new_cols if c.name not in have]
    if missing:
        with op.batch_alter_table('pm_activities', schema=None) as batch_op:
            for col in missing:
                batch_op.add_column(col)

    op.create_table('pm_progress_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('activity_id', sa.Integer(), nullable=False),
    sa.Column('as_of_date', sa.Date(), nullable=False),
    sa.Column('percent_complete', sa.Float(), nullable=False),
    sa.Column('qty_done', sa.Float(), nullable=True),
    sa.Column('remarks', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['activity_id'], ['pm_activities.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('activity_id', 'as_of_date')
    )
    op.create_table('pm_schedule_revisions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('rev_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('published_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'rev_no')
    )
    op.create_table('pm_revision_activities',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('activity_id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('row_type', sa.String(), nullable=False),
    sa.Column('parent_id', sa.Integer(), nullable=True),
    sa.Column('floor_id', sa.Integer(), nullable=True),
    sa.Column('duration_days', sa.Integer(), nullable=False),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('finish_date', sa.Date(), nullable=False),
    sa.Column('start_mode', sa.String(), nullable=False),
    sa.Column('quantity', sa.Float(), nullable=True),
    sa.Column('unit', sa.String(), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('predecessors', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['pm_schedule_revisions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('pm_revision_activities')
    op.drop_table('pm_schedule_revisions')
    op.drop_table('pm_progress_entries')
    with op.batch_alter_table('pm_activities', schema=None) as batch_op:
        batch_op.drop_column('qty_done')
        batch_op.drop_column('percent_complete')
        batch_op.drop_column('actual_finish')
        batch_op.drop_column('actual_start')
