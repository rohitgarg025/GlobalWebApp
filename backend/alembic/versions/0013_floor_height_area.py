"""floor height and built-up area

Adds two optional numbers to each project floor: floor-to-floor height (metres) and
built-up area (square metres).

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
    with op.batch_alter_table('qs_floors') as batch:
        batch.add_column(sa.Column('floor_height_m', sa.Float(), nullable=True))
        batch.add_column(sa.Column('built_up_area_sqm', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('qs_floors') as batch:
        batch.drop_column('built_up_area_sqm')
        batch.drop_column('floor_height_m')
