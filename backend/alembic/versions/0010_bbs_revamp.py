"""bbs revamp: DXF -> BBS jobs replace the per-drawing BBS module

The BBS module now reads DXF files with `app.services.bbs.pipeline` and returns an Excel BBS.
All tables of the old module (drawings, sheets, members, facts, runs, bars, corrections,
Claude call log, consultants, settings, requirements, tasks) and the legacy pre-project
`bbs_jobs` table are dropped; a new `bbs_jobs` table tracks each run.

Downgrade drops the new table and recreates the old tables empty (their data is not restored).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05 10:00:00
"""
import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

# children before parents
OLD_TABLES = [
    'bbs_bars', 'bbs_member_facts', 'bbs_corrections', 'bbs_sheets', 'bbs_tasks', 'bbs_llm_calls',
    'bbs_runs', 'bbs_drawings', 'bbs_members', 'bbs_project_settings', 'bbs_consultant_profiles',
    'bbs_consultants', 'bbs_requirements', 'bbs_jobs',
]


def _json():
    return sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for t in OLD_TABLES:
        if t in existing:
            op.drop_table(t)
    op.create_table('bbs_jobs',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('progress', sa.Float(), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('files', _json(), nullable=True),
    sa.Column('options', _json(), nullable=True),
    sa.Column('result', _json(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_jobs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_jobs_project_id'), ['project_id'], unique=False)


def _run_upgrade(prefix: str) -> None:
    path = next(Path(__file__).parent.glob(f'{prefix}_*.py'))
    spec = importlib.util.spec_from_file_location(f'_bbs_old_{prefix}', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.upgrade()


def downgrade() -> None:
    with op.batch_alter_table('bbs_jobs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_jobs_project_id'))
    op.drop_table('bbs_jobs')
    # the old module's schema as of 0008, rebuilt by its own migrations
    for prefix in ('0002', '0003', '0004', '0005', '0007'):
        _run_upgrade(prefix)
    op.create_table('bbs_jobs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.String(), nullable=True),
    sa.Column('filename', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('notes_json', sa.Text(), nullable=True),
    sa.Column('strips_json', sa.Text(), nullable=True),
    sa.Column('settings_json', sa.Text(), nullable=True),
    sa.Column('lines_json', sa.Text(), nullable=True),
    sa.Column('issues_json', sa.Text(), nullable=True),
    sa.Column('plan_json', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
