"""Location capacity: optional product slots per location and per-product space at a location

Revision ID: d4a7c2e9b1f3
Revises: c9d8e7f6a5b4
Create Date: 2026-12-08 10:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd4a7c2e9b1f3'
down_revision = 'c9d8e7f6a5b4'
branch_labels = None
depends_on = None


def upgrade():
    """Add nullable location.capacity_slots and the location_space table. Existing data is untouched (capacity not set)."""
    # Plain ADD COLUMN: no table rebuild, so SQLite keeps location's existing (unnamed) CHECK on kind.
    # Positive values are enforced by the capacity form (whole number 1-100,000).
    op.add_column('location', sa.Column('capacity_slots', sa.Integer(), nullable=True))
    op.create_table('location_space',
        sa.Column('product_id', sa.Integer(), nullable=False),
        sa.Column('location_id', sa.Integer(), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False),
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), nullable=False),
        sa.CheckConstraint('capacity > 0'),
        sa.ForeignKeyConstraint(['store_id', 'product_id'], ['product.store_id', 'product.id']),
        sa.ForeignKeyConstraint(['store_id', 'location_id'], ['location.store_id', 'location.id']),
        sa.ForeignKeyConstraint(['store_id'], ['store.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('store_id', 'product_id', 'location_id'))
    with op.batch_alter_table('location_space', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_location_space_store_id'), ['store_id'], unique=False)


def downgrade():
    """Reverse the location capacity schema changes."""
    with op.batch_alter_table('location_space', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_location_space_store_id'))
    op.drop_table('location_space')
    with op.batch_alter_table('location', schema=None,
                              table_args=(sa.CheckConstraint("kind IN ('shelf','backroom','general')"),)) as batch_op:
        batch_op.drop_column('capacity_slots')
