"""add device_tag (asset tag / serial number) to ticket

Revision ID: a3c9e1f05b62
Revises: f7a1d3b6c820
Create Date: 2026-12-12 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3c9e1f05b62'
down_revision = 'f7a1d3b6c820'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('ticket', schema=None) as batch_op:
        batch_op.add_column(sa.Column('device_tag', sa.String(length=64), nullable=True))
        batch_op.create_index(batch_op.f('ix_ticket_device_tag'), ['device_tag'], unique=False)


def downgrade():
    with op.batch_alter_table('ticket', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ticket_device_tag'))
        batch_op.drop_column('device_tag')
