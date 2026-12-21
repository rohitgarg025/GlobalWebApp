"""voice assistant

Conversations and turns of the Voice Assistant (a spoken update, its transcript and the tasks
read from it) and its tickets: a simple, shared task list with a history of updates.
New tables only.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11 14:00:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('voice_conversations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['auth_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_voice_conversations_user_id'), 'voice_conversations', ['user_id'], unique=False)
    op.create_table('voice_turns',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('conversation_id', sa.Integer(), nullable=False),
    sa.Column('input_type', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('transcript', sa.Text(), nullable=True),
    sa.Column('language', sa.String(), nullable=True),
    sa.Column('duration_s', sa.Float(), nullable=True),
    sa.Column('result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['conversation_id'], ['voice_conversations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_voice_turns_conversation_id'), 'voice_turns', ['conversation_id'], unique=False)
    op.create_table('tickets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(), nullable=False),
    sa.Column('details', sa.Text(), nullable=True),
    sa.Column('assignee_name', sa.String(), nullable=True),
    sa.Column('assignee_user_id', sa.Integer(), nullable=True),
    sa.Column('deadline', sa.Date(), nullable=True),
    sa.Column('deadline_said', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('priority', sa.String(), nullable=True),
    sa.Column('progress_pct', sa.Integer(), nullable=True),
    sa.Column('blockers', sa.Text(), nullable=True),
    sa.Column('parent_id', sa.Integer(), nullable=True),
    sa.Column('reporter_user_id', sa.Integer(), nullable=False),
    sa.Column('reporter_name', sa.String(), nullable=True),
    sa.Column('source_turn_id', sa.Integer(), nullable=True),
    sa.Column('source_quote', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.Column('closed_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['assignee_user_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['parent_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reporter_user_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['source_turn_id'], ['voice_turns.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_tickets_assignee_name'), 'tickets', ['assignee_name'], unique=False)
    op.create_index(op.f('ix_tickets_assignee_user_id'), 'tickets', ['assignee_user_id'], unique=False)
    op.create_index(op.f('ix_tickets_deadline'), 'tickets', ['deadline'], unique=False)
    op.create_index(op.f('ix_tickets_parent_id'), 'tickets', ['parent_id'], unique=False)
    op.create_index(op.f('ix_tickets_status'), 'tickets', ['status'], unique=False)
    op.create_table('ticket_updates',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('ticket_id', sa.Integer(), nullable=False),
    sa.Column('author_user_id', sa.Integer(), nullable=True),
    sa.Column('author_name', sa.String(), nullable=True),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('via', sa.String(), nullable=False),
    sa.Column('changes', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['author_user_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ticket_updates_ticket_id'), 'ticket_updates', ['ticket_id'], unique=False)
    op.create_table('ticket_links',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('from_ticket_id', sa.Integer(), nullable=False),
    sa.Column('to_ticket_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['auth_users.id'], ),
    sa.ForeignKeyConstraint(['from_ticket_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_ticket_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('from_ticket_id', 'to_ticket_id', name='uq_ticket_links_pair')
    )
    op.create_index(op.f('ix_ticket_links_from_ticket_id'), 'ticket_links', ['from_ticket_id'], unique=False)
    op.create_index(op.f('ix_ticket_links_to_ticket_id'), 'ticket_links', ['to_ticket_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_ticket_links_to_ticket_id'), table_name='ticket_links')
    op.drop_index(op.f('ix_ticket_links_from_ticket_id'), table_name='ticket_links')
    op.drop_table('ticket_links')
    op.drop_index(op.f('ix_ticket_updates_ticket_id'), table_name='ticket_updates')
    op.drop_table('ticket_updates')
    for ix in ('status', 'parent_id', 'deadline', 'assignee_user_id', 'assignee_name'):
        op.drop_index(op.f(f'ix_tickets_{ix}'), table_name='tickets')
    op.drop_table('tickets')
    op.drop_index(op.f('ix_voice_turns_conversation_id'), table_name='voice_turns')
    op.drop_table('voice_turns')
    op.drop_index(op.f('ix_voice_conversations_user_id'), table_name='voice_conversations')
    op.drop_table('voice_conversations')
