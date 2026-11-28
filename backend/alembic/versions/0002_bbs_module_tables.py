"""bbs module tables

New BBS tables only (all bbs_*); existing tables and data are not touched. Seeds the
member-type requirement recipes. Downgrade drops just these tables.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 11:48:20.590432
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


# member type → (fact type, required, typical sheet types, what it gives)
REQUIREMENTS = [
    ("beam", "geometry", True, ["framing_plan", "beam_schedule"], "size, clear span and supports"),
    ("beam", "rebar_top", True, ["beam_schedule", "beam_elevation"], "top bars"),
    ("beam", "rebar_bottom", True, ["beam_schedule", "beam_elevation"], "bottom bars"),
    ("beam", "stirrups", True, ["beam_schedule", "beam_elevation"], "stirrup size and spacing"),
    ("beam", "extra_bars", False, ["beam_elevation"], "extra top/bottom bars and curtailment"),
    ("column", "geometry", True, ["column_layout", "column_schedule"], "size and storey height"),
    ("column", "verticals", True, ["column_schedule"], "vertical bars"),
    ("column", "ties", True, ["column_schedule"], "tie size and spacing"),
    ("column", "footing_link", True, ["footing_detail"], "column start level and dowels"),
    ("footing", "geometry", True, ["footing_layout", "footing_detail"], "plan size and depth"),
    ("footing", "mesh_bottom", True, ["footing_detail"], "bottom mesh"),
    ("footing", "mesh_top", False, ["footing_detail"], "top mesh"),
    ("slab", "geometry", True, ["framing_plan", "slab_reinforcement_plan"], "panel spans and thickness"),
    ("slab", "mesh_bottom", True, ["slab_reinforcement_plan"], "main and distribution bars"),
    ("slab", "mesh_top", False, ["slab_reinforcement_plan"], "extra top bars over supports"),
]


def upgrade() -> None:
    op.create_table('bbs_requirements',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('member_type', sa.String(), nullable=False),
    sa.Column('fact_type', sa.String(), nullable=False),
    sa.Column('required', sa.Boolean(), nullable=False),
    sa.Column('typical_sheet_types_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('description', sa.String(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('member_type', 'fact_type')
    )
    op.create_table('bbs_consultants',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_by_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['created_by_id'], ['auth_users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('bbs_members',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('member_type', sa.String(), nullable=False),
    sa.Column('member_code', sa.String(), nullable=False),
    sa.Column('floor_level', sa.String(), nullable=False),
    sa.Column('count', sa.Integer(), nullable=False),
    sa.Column('source', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('missing_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['created_by_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'member_type', 'member_code', 'floor_level')
    )
    with op.batch_alter_table('bbs_members', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_members_member_code'), ['member_code'], unique=False)
        batch_op.create_index(batch_op.f('ix_bbs_members_project_id'), ['project_id'], unique=False)

    op.create_table('bbs_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(), nullable=True),
    sa.Column('member_ids_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('member_specs_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('engine_version', sa.String(), nullable=False),
    sa.Column('settings_snapshot_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('revision', sa.Integer(), nullable=False),
    sa.Column('parent_run_id', sa.Integer(), nullable=True),
    sa.Column('totals_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('approved_by_id', sa.Integer(), nullable=True),
    sa.Column('approved_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['approved_by_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['created_by_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['parent_run_id'], ['bbs_runs.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_runs_project_id'), ['project_id'], unique=False)

    op.create_table('bbs_consultant_profiles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('consultant_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('layer_map_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('id_patterns_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('abbreviations_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('callout_rules_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('approved_by_id', sa.Integer(), nullable=True),
    sa.Column('approved_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['approved_by_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['consultant_id'], ['bbs_consultants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('consultant_id', 'version')
    )
    with op.batch_alter_table('bbs_consultant_profiles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_consultant_profiles_consultant_id'), ['consultant_id'], unique=False)

    op.create_table('bbs_drawings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('drawing_revision_id', sa.Integer(), nullable=True),
    sa.Column('filename', sa.String(), nullable=False),
    sa.Column('dwg_path', sa.String(), nullable=True),
    sa.Column('dxf_path', sa.String(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('dwg_version', sa.String(), nullable=True),
    sa.Column('converter', sa.String(), nullable=True),
    sa.Column('converter_version', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('warnings_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('uploaded_by_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['drawing_revision_id'], ['drawing_revisions.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by_id'], ['auth_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_drawings_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_bbs_drawings_sha256'), ['sha256'], unique=False)

    op.create_table('bbs_project_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('consultant_id', sa.Integer(), nullable=True),
    sa.Column('concrete_grade', sa.String(), nullable=False),
    sa.Column('steel_grade', sa.String(), nullable=False),
    sa.Column('cover_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('lap_rule_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('hook_rules_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('bend_deductions_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('code_edition', sa.String(), nullable=False),
    sa.Column('stock_length_mm', sa.Float(), nullable=False),
    sa.Column('rounding_mm', sa.Float(), nullable=False),
    sa.Column('other_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('updated_by_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['consultant_id'], ['bbs_consultants.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['updated_by_id'], ['auth_users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id')
    )
    op.create_table('bbs_corrections',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('target_type', sa.String(), nullable=False),
    sa.Column('target_id', sa.Integer(), nullable=False),
    sa.Column('field', sa.String(), nullable=False),
    sa.Column('before_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('after_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('reason_code', sa.String(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('consultant_id', sa.Integer(), nullable=True),
    sa.Column('drawing_id', sa.Integer(), nullable=True),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['consultant_id'], ['bbs_consultants.id'], ),
    sa.ForeignKeyConstraint(['drawing_id'], ['bbs_drawings.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['auth_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_corrections', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_corrections_project_id'), ['project_id'], unique=False)

    op.create_table('bbs_sheets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('drawing_id', sa.Integer(), nullable=False),
    sa.Column('layout_name', sa.String(), nullable=True),
    sa.Column('title', sa.String(), nullable=True),
    sa.Column('bbox_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('sheet_type', sa.String(), nullable=False),
    sa.Column('floor_level', sa.String(), nullable=True),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('svg_path', sa.String(), nullable=True),
    sa.Column('corrected', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['drawing_id'], ['bbs_drawings.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_sheets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_sheets_drawing_id'), ['drawing_id'], unique=False)

    op.create_table('bbs_tasks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('drawing_id', sa.Integer(), nullable=True),
    sa.Column('run_id', sa.Integer(), nullable=True),
    sa.Column('task_type', sa.String(), nullable=False),
    sa.Column('backend_task_id', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('stage', sa.String(), nullable=True),
    sa.Column('progress_pct', sa.Integer(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['drawing_id'], ['bbs_drawings.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['run_id'], ['bbs_runs.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_tasks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_tasks_project_id'), ['project_id'], unique=False)

    op.create_table('bbs_member_facts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('member_id', sa.Integer(), nullable=False),
    sa.Column('fact_type', sa.String(), nullable=False),
    sa.Column('value_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_drawing_id', sa.Integer(), nullable=True),
    sa.Column('source_sheet_id', sa.Integer(), nullable=True),
    sa.Column('source_handles_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('extractor', sa.String(), nullable=False),
    sa.Column('extractor_version', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['created_by_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['member_id'], ['bbs_members.id'], ),
    sa.ForeignKeyConstraint(['source_drawing_id'], ['bbs_drawings.id'], ),
    sa.ForeignKeyConstraint(['source_sheet_id'], ['bbs_sheets.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_member_facts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_member_facts_member_id'), ['member_id'], unique=False)

    op.create_table('bbs_bars',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('member_id', sa.Integer(), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('bar_mark', sa.String(), nullable=False),
    sa.Column('member_code', sa.String(), nullable=False),
    sa.Column('member_type', sa.String(), nullable=False),
    sa.Column('floor_level', sa.String(), nullable=False),
    sa.Column('role', sa.String(), nullable=True),
    sa.Column('description', sa.String(), nullable=True),
    sa.Column('shape_key', sa.String(), nullable=False),
    sa.Column('shape_code', sa.String(), nullable=False),
    sa.Column('params_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('dia_mm', sa.Integer(), nullable=False),
    sa.Column('nos_per_member', sa.Integer(), nullable=False),
    sa.Column('members', sa.Integer(), nullable=False),
    sa.Column('nos', sa.Integer(), nullable=False),
    sa.Column('laps', sa.Integer(), nullable=False),
    sa.Column('pieces_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('cut_length_mm', sa.Float(), nullable=False),
    sa.Column('total_length_m', sa.Float(), nullable=False),
    sa.Column('weight_kg', sa.Float(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('source_fact_id', sa.Integer(), nullable=True),
    sa.Column('flags_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('trace_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('overridden', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['member_id'], ['bbs_members.id'], ),
    sa.ForeignKeyConstraint(['run_id'], ['bbs_runs.id'], ),
    sa.ForeignKeyConstraint(['source_fact_id'], ['bbs_member_facts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bbs_bars', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bbs_bars_run_id'), ['run_id'], unique=False)


    req = sa.table(
        'bbs_requirements',
        sa.column('member_type', sa.String), sa.column('fact_type', sa.String),
        sa.column('required', sa.Boolean), sa.column('typical_sheet_types_json', sa.JSON),
        sa.column('description', sa.String),
    )
    op.bulk_insert(req, [
        {'member_type': m, 'fact_type': f, 'required': r, 'typical_sheet_types_json': t, 'description': d}
        for m, f, r, t, d in REQUIREMENTS
    ])


def downgrade() -> None:
    with op.batch_alter_table('bbs_bars', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_bars_run_id'))

    op.drop_table('bbs_bars')
    with op.batch_alter_table('bbs_member_facts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_member_facts_member_id'))

    op.drop_table('bbs_member_facts')
    with op.batch_alter_table('bbs_tasks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_tasks_project_id'))

    op.drop_table('bbs_tasks')
    with op.batch_alter_table('bbs_sheets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_sheets_drawing_id'))

    op.drop_table('bbs_sheets')
    with op.batch_alter_table('bbs_corrections', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_corrections_project_id'))

    op.drop_table('bbs_corrections')
    op.drop_table('bbs_project_settings')
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_drawings_sha256'))
        batch_op.drop_index(batch_op.f('ix_bbs_drawings_project_id'))

    op.drop_table('bbs_drawings')
    with op.batch_alter_table('bbs_consultant_profiles', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_consultant_profiles_consultant_id'))

    op.drop_table('bbs_consultant_profiles')
    with op.batch_alter_table('bbs_runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_runs_project_id'))

    op.drop_table('bbs_runs')
    with op.batch_alter_table('bbs_members', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bbs_members_project_id'))
        batch_op.drop_index(batch_op.f('ix_bbs_members_member_code'))

    op.drop_table('bbs_members')
    op.drop_table('bbs_consultants')
    op.drop_table('bbs_requirements')

