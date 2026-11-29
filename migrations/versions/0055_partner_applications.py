"""Web institucional: postulaciones de repartidores y empresas de transporte (partner_applications).

Revision ID: 0055_partner_applications
Revises: 0054_errands
"""
import sqlalchemy as sa
from alembic import op

revision = '0055_partner_applications'
down_revision = '0054_errands'
branch_labels = None
depends_on = None


def upgrade() -> None:
    if 'partner_applications' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'partner_applications',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(16), nullable=False),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('status', sa.String(12), nullable=False, server_default='nueva'),
        sa.Column('name', sa.String(160), nullable=False),
        sa.Column('phone', sa.String(40), nullable=False),
        sa.Column('email', sa.String(255)),
        sa.Column('city_id', sa.Integer(), sa.ForeignKey('cities.id', ondelete='SET NULL')),
        sa.Column('city_name', sa.String(120), nullable=False),
        sa.Column('vehicle', sa.String(20)),
        sa.Column('company', sa.String(160)),
        sa.Column('vehicles', sa.Integer()),
        sa.Column('comments', sa.Text()),
        sa.Column('ip', sa.String(64)),
        sa.Column('notes', sa.Text()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('reviewed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('reviewed_at', sa.DateTime()),
    )
    op.create_index('ix_partner_applications_code', 'partner_applications', ['code'], unique=True)
    op.create_index('ix_partner_applications_kind', 'partner_applications', ['kind'])
    op.create_index('ix_partner_applications_status', 'partner_applications', ['status'])
    op.create_index('ix_partner_applications_created_at', 'partner_applications', ['created_at'])


def downgrade() -> None:
    op.drop_table('partner_applications')
