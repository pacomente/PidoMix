"""Recordatorios "terminá tu local" para los comercios que se dieron de alta solos.

Revision ID: 0056_signup_nudges
Revises: 0055_partner_applications
"""
import sqlalchemy as sa
from alembic import op

revision = '0056_signup_nudges'
down_revision = '0055_partner_applications'
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('merchant_applications')}
    with op.batch_alter_table('merchant_applications') as b:
        if 'nudges_sent' not in have:
            b.add_column(sa.Column('nudges_sent', sa.Integer(), nullable=False, server_default='0'))
        if 'nudged_at' not in have:
            b.add_column(sa.Column('nudged_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('merchant_applications')}
    with op.batch_alter_table('merchant_applications') as b:
        for name in ('nudged_at', 'nudges_sent'):
            if name in have:
                b.drop_column(name)
