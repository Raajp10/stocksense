"""Location details: place type, description, directions, parent, status, photo; product assignments with levels

Revision ID: e5b8d1f4a2c6
Revises: d4a7c2e9b1f3
Create Date: 2026-12-08 14:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e5b8d1f4a2c6'
down_revision = 'd4a7c2e9b1f3'
branch_labels = None
depends_on = None

NEW_COLUMNS = ('place_type', 'description', 'directions', 'parent_id', 'status', 'image_key')


def upgrade():
    """Additive only. Existing locations keep working: blank details, no parent, status active, type from kind."""
    # Plain ADD COLUMN (no table rebuild) so SQLite keeps location's existing unnamed CHECK on kind.
    op.add_column('location', sa.Column('place_type', sa.String(length=20), nullable=True))
    op.add_column('location', sa.Column('description', sa.String(length=500), nullable=False, server_default=''))
    op.add_column('location', sa.Column('directions', sa.String(length=500), nullable=False, server_default=''))
    op.add_column('location', sa.Column('parent_id', sa.Integer(), nullable=True))
    op.add_column('location', sa.Column('status', sa.String(length=20), nullable=False, server_default='active'))
    op.add_column('location', sa.Column('image_key', sa.String(length=100), nullable=True))
    op.create_table('location_product',
        sa.Column('product_id', sa.Integer(), nullable=False),
        sa.Column('location_id', sa.Integer(), nullable=False),
        sa.Column('minimum', sa.Integer(), nullable=True),
        sa.Column('target', sa.Integer(), nullable=True),
        sa.Column('slots', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), nullable=False),
        sa.CheckConstraint('slots >= 1'),
        sa.CheckConstraint('minimum IS NULL OR minimum >= 0'),
        sa.CheckConstraint('target IS NULL OR target >= 1'),
        sa.ForeignKeyConstraint(['store_id', 'product_id'], ['product.store_id', 'product.id']),
        sa.ForeignKeyConstraint(['store_id', 'location_id'], ['location.store_id', 'location.id']),
        sa.ForeignKeyConstraint(['store_id'], ['store.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('store_id', 'product_id', 'location_id'))
    with op.batch_alter_table('location_product', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_location_product_store_id'), ['store_id'], unique=False)


def downgrade():
    """Reverse the location details schema changes."""
    with op.batch_alter_table('location_product', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_location_product_store_id'))
    op.drop_table('location_product')
    with op.batch_alter_table('location', schema=None,
                              table_args=(sa.CheckConstraint("kind IN ('shelf','backroom','general')"),)) as batch_op:
        for name in reversed(NEW_COLUMNS):
            batch_op.drop_column(name)
