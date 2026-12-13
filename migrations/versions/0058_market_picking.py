"""Trappi Market: armado del pedido producto por producto (en la bolsa / falta) y reemplazos de faltantes.

Revision ID: 0058_market_picking
Revises: 0057_points_expiry_reminder
"""
import sqlalchemy as sa
from alembic import op

revision = '0058_market_picking'
down_revision = '0057_points_expiry_reminder'
branch_labels = None
depends_on = None

ITEM_COLS = (
    ('picked', lambda: sa.Column('picked', sa.Boolean(), nullable=False, server_default=sa.false())),
    ('missing', lambda: sa.Column('missing', sa.Boolean(), nullable=False, server_default=sa.false())),
    ('sub_product_id', lambda: sa.Column('sub_product_id', sa.Integer(), nullable=True)),
    ('sub_name', lambda: sa.Column('sub_name', sa.String(180), nullable=True)),
    ('sub_price', lambda: sa.Column('sub_price', sa.Numeric(12, 2), nullable=True)),
    ('sub_status', lambda: sa.Column('sub_status', sa.String(12), nullable=True)),
    ('sub_asked_at', lambda: sa.Column('sub_asked_at', sa.DateTime(), nullable=True)),
    ('replaced_name', lambda: sa.Column('replaced_name', sa.String(180), nullable=True)),
)


def _have(table):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    have = _have('order_items')
    with op.batch_alter_table('order_items') as b:
        for name, col in ITEM_COLS:
            if name not in have:
                b.add_column(col())
    if 'refund_due' not in _have('orders'):
        with op.batch_alter_table('orders') as b:
            b.add_column(sa.Column('refund_due', sa.Numeric(12, 2), nullable=True))


def downgrade() -> None:
    if 'refund_due' in _have('orders'):
        with op.batch_alter_table('orders') as b:
            b.drop_column('refund_due')
    have = _have('order_items')
    with op.batch_alter_table('order_items') as b:
        for name, _ in reversed(ITEM_COLS):
            if name in have:
                b.drop_column(name)
