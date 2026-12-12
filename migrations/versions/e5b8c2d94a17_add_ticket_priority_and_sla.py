"""add ticket priority, due date (SLA) and organization SLA hours

Revision ID: e5b8c2d94a17
Revises: d3e7a9c1f452
Create Date: 2026-12-12 00:00:00.000000

Existing tickets become 'normal' priority, due 72 hours (the default Normal
SLA) after they were created. Open tickets older than that will therefore
show as overdue straight away.
"""
from datetime import timedelta

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b8c2d94a17'
down_revision = 'd3e7a9c1f452'
branch_labels = None
depends_on = None

DEFAULT_NORMAL_SLA_HOURS = 72


def upgrade():
    with op.batch_alter_table('ticket', schema=None) as batch_op:
        batch_op.add_column(sa.Column('priority', sa.String(length=10), nullable=False, server_default='normal'))
        batch_op.add_column(sa.Column('due_at', sa.DateTime(), nullable=True))
        batch_op.create_index(batch_op.f('ix_ticket_priority'), ['priority'], unique=False)
        batch_op.create_index(batch_op.f('ix_ticket_due_at'), ['due_at'], unique=False)

    with op.batch_alter_table('organization', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sla_urgent_hours', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sla_normal_hours', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sla_low_hours', sa.Integer(), nullable=True))

    # Backfill due_at in Python so the date arithmetic works the same on MySQL and SQLite.
    bind = op.get_bind()
    ticket = sa.table('ticket', sa.column('id', sa.Integer), sa.column('created_at', sa.DateTime),
                      sa.column('due_at', sa.DateTime))
    rows = bind.execute(sa.select(ticket.c.id, ticket.c.created_at).where(ticket.c.due_at.is_(None))).fetchall()
    for ticket_id, created_at in rows:
        if created_at is None:
            continue
        bind.execute(
            ticket.update().where(ticket.c.id == ticket_id)
            .values(due_at=created_at + timedelta(hours=DEFAULT_NORMAL_SLA_HOURS))
        )


def downgrade():
    with op.batch_alter_table('organization', schema=None) as batch_op:
        batch_op.drop_column('sla_low_hours')
        batch_op.drop_column('sla_normal_hours')
        batch_op.drop_column('sla_urgent_hours')

    with op.batch_alter_table('ticket', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ticket_due_at'))
        batch_op.drop_index(batch_op.f('ix_ticket_priority'))
        batch_op.drop_column('due_at')
        batch_op.drop_column('priority')
