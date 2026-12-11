"""Aviso de puntos por vencer: qué vencimiento ya se le avisó a cada cliente.

Revision ID: 0057_points_expiry_reminder
Revises: 0056_signup_nudges
"""
import sqlalchemy as sa
from alembic import op

revision = '0057_points_expiry_reminder'
down_revision = '0056_signup_nudges'
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('client_accounts')}
    if 'points_reminded_for' not in have:
        with op.batch_alter_table('client_accounts') as b:
            b.add_column(sa.Column('points_reminded_for', sa.DateTime(), nullable=True))


def downgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('client_accounts')}
    if 'points_reminded_for' in have:
        with op.batch_alter_table('client_accounts') as b:
            b.drop_column('points_reminded_for')
