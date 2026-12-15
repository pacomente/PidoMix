"""Precio de costo de los productos y costo de cada línea del pedido (ganancia real del Market).

Revision ID: 0059_cost_price
Revises: 0058_market_picking
"""
import sqlalchemy as sa
from alembic import op

revision = '0059_cost_price'
down_revision = '0058_market_picking'
branch_labels = None
depends_on = None


def _have(table):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if 'cost_price' not in _have('products'):
        with op.batch_alter_table('products') as b:
            b.add_column(sa.Column('cost_price', sa.Numeric(12, 2), nullable=True))
    if 'unit_cost' not in _have('order_items'):
        with op.batch_alter_table('order_items') as b:
            b.add_column(sa.Column('unit_cost', sa.Numeric(12, 2), nullable=True))


def downgrade() -> None:
    if 'unit_cost' in _have('order_items'):
        with op.batch_alter_table('order_items') as b:
            b.drop_column('unit_cost')
    if 'cost_price' in _have('products'):
        with op.batch_alter_table('products') as b:
            b.drop_column('cost_price')
