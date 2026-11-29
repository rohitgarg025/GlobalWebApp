"""bbs drawing notes

What Claude read from a drawing's general notes (grades, covers, lap table). A drawing's BBS
uses these specs; there are no project-level BBS settings in the app any more.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29 09:00:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('notes_json', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
                                      nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('bbs_drawings', schema=None) as batch_op:
        batch_op.drop_column('notes_json')
