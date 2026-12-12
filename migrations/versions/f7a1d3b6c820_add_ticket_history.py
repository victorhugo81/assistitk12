"""add ticket_history audit trail

Revision ID: f7a1d3b6c820
Revises: e5b8c2d94a17
Create Date: 2026-12-12 00:00:00.000000

Each existing ticket gets one 'created' entry, using its created_at and the
name of the user who filed it, so older tickets don't show an empty history.
Changes made before this migration were not recorded and can't be recovered.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f7a1d3b6c820'
down_revision = 'e5b8c2d94a17'
branch_labels = None
depends_on = None

PRIORITY_LABELS = {'urgent': 'Urgent', 'normal': 'Normal', 'low': 'Low'}


def upgrade():
    op.create_table(
        'ticket_history',
        sa.Column('id', sa.Integer(), nullable=False),
        # No foreign key on ticket_id on purpose: history must survive ticket deletion.
        sa.Column('ticket_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('actor_name', sa.String(length=160), nullable=False),
        sa.Column('event', sa.String(length=20), nullable=False),
        sa.Column('old_value', sa.String(length=255), nullable=True),
        sa.Column('new_value', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('ticket_history', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ticket_history_ticket_id'), ['ticket_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ticket_history_created_at'), ['created_at'], unique=False)

    # Backfill one 'created' entry per existing ticket.
    bind = op.get_bind()
    meta = sa.MetaData()
    ticket = sa.Table('ticket', meta, sa.Column('id', sa.Integer), sa.Column('created_at', sa.DateTime),
                      sa.Column('user_id', sa.Integer), sa.Column('tck_status', sa.String),
                      sa.Column('priority', sa.String))
    user = sa.Table('user', meta, sa.Column('id', sa.Integer), sa.Column('first_name', sa.String),
                    sa.Column('last_name', sa.String))
    history = sa.Table('ticket_history', meta, sa.Column('ticket_id', sa.Integer), sa.Column('user_id', sa.Integer),
                       sa.Column('actor_name', sa.String), sa.Column('event', sa.String),
                       sa.Column('new_value', sa.String), sa.Column('created_at', sa.DateTime))
    rows = bind.execute(
        sa.select(ticket.c.id, ticket.c.created_at, ticket.c.user_id, ticket.c.priority,
                  user.c.first_name, user.c.last_name)
        .select_from(ticket.outerjoin(user, user.c.id == ticket.c.user_id))
    ).fetchall()
    entries = []
    for ticket_id, created_at, user_id, priority, first, last in rows:
        name = ' '.join(p for p in (first, last) if p) or 'Unknown user'
        entries.append({
            'ticket_id': ticket_id,
            'user_id': user_id if first is not None else None,
            'actor_name': name[:160],
            'event': 'created',
            # The status at creation is always Pending; the priority is the current one.
            'new_value': f"Pending, {PRIORITY_LABELS.get(priority, 'Normal')} priority",
            'created_at': created_at,
        })
    if entries:
        bind.execute(history.insert(), entries)


def downgrade():
    with op.batch_alter_table('ticket_history', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ticket_history_created_at'))
        batch_op.drop_index(batch_op.f('ix_ticket_history_ticket_id'))
    op.drop_table('ticket_history')
