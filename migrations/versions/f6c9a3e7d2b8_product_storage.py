"""Product storage need (room temperature, chilled, frozen) for the location suitability check

Revision ID: f6c9a3e7d2b8
Revises: e5b8d1f4a2c6
Create Date: 2026-12-08 15:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'f6c9a3e7d2b8'
down_revision = 'e5b8d1f4a2c6'
branch_labels = None
depends_on = None


def upgrade():
    """Nullable: existing products have no storage need set, so nothing is flagged until the owner sets one."""
    op.add_column('product', sa.Column('storage', sa.String(length=20), nullable=True))


def downgrade():
    """Reverse the product storage schema changes."""
    with op.batch_alter_table('product', schema=None) as batch_op:
        batch_op.drop_column('storage')
