"""Refill rules: a trigger level (suggest refilling at or below it) and a paused switch

Revision ID: a1d4f7b2c9e5
Revises: f6c9a3e7d2b8
Create Date: 2026-12-08 16:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a1d4f7b2c9e5'
down_revision = 'f6c9a3e7d2b8'
branch_labels = None
depends_on = None


def upgrade():
    """Additive. Existing rules keep working: no trigger (= suggest whenever below target), not paused."""
    op.add_column('shelf_rule', sa.Column('refill_at', sa.Integer(), nullable=True))
    op.add_column('shelf_rule', sa.Column('paused', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    """Reverse the refill rules schema changes."""
    with op.batch_alter_table('shelf_rule', schema=None,
                              table_args=(sa.CheckConstraint("target >= 0 AND shelf_id != source_id"),)) as batch_op:
        batch_op.drop_column('paused')
        batch_op.drop_column('refill_at')
