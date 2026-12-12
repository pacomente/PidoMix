"""Trappi Market: armado del pedido producto por producto (en la bolsa / falta).

Revision ID: 0058_market_picking
Revises: 0057_points_expiry_reminder
"""
import sqlalchemy as sa
from alembic import op

revision = '0058_market_picking'
down_revision = '0057_points_expiry_reminder'
branch_labels = None
depends_on = None

COLS = ('picked', 'missing')


def upgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('order_items')}
    with op.batch_alter_table('order_items') as b:
        for name in COLS:
            if name not in have:
                b.add_column(sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('order_items')}
    with op.batch_alter_table('order_items') as b:
        for name in COLS:
            if name in have:
                b.drop_column(name)
