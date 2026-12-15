"""Formato de Trappi Caja según el rubro del local (gastronomía o supermercado).

Revision ID: 0060_pos_format
Revises: 0059_cost_price
"""
import sqlalchemy as sa
from alembic import op

revision = '0060_pos_format'
down_revision = '0059_cost_price'
branch_labels = None
depends_on = None


def _have(table):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if 'pos_format' not in _have('stores'):
        with op.batch_alter_table('stores') as b:
            b.add_column(sa.Column('pos_format', sa.String(12), nullable=True))


def downgrade() -> None:
    if 'pos_format' in _have('stores'):
        with op.batch_alter_table('stores') as b:
            b.drop_column('pos_format')
