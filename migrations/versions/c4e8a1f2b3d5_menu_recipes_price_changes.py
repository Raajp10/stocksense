"""Menu items with recipes, menu sales, recipe usage carry, and supplier price-change history

Revision ID: c4e8a1f2b3d5
Revises: b7c3d9e1a2f4
Create Date: 2026-11-30 00:30:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'c4e8a1f2b3d5'
down_revision = 'b7c3d9e1a2f4'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMNs: no table rebuild, so SQLite keeps existing CHECK constraints.
    op.add_column('product', sa.Column('usage_carry', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('sale', sa.Column('menu_sale_id', sa.Integer(), nullable=True))
    op.create_index('ix_sale_menu_sale_id', 'sale', ['menu_sale_id'])
    op.create_table('menu_item',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), sa.ForeignKey('store.id'), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('category', sa.String(length=60), nullable=False),
        sa.Column('price_cents', sa.Integer(), nullable=False),
        sa.Column('archived', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('price_cents >= 0'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('store_id', 'id'),
        sa.UniqueConstraint('store_id', 'name'))
    op.create_index('ix_menu_item_store_id', 'menu_item', ['store_id'])
    op.create_table('recipe_line',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), sa.ForeignKey('store.id'), nullable=False),
        sa.Column('menu_item_id', sa.Integer(), nullable=False),
        sa.Column('product_id', sa.Integer(), nullable=False),
        sa.Column('milli', sa.Integer(), nullable=False),
        sa.CheckConstraint('milli > 0'),
        sa.ForeignKeyConstraint(['store_id', 'menu_item_id'], ['menu_item.store_id', 'menu_item.id']),
        sa.ForeignKeyConstraint(['store_id', 'product_id'], ['product.store_id', 'product.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('menu_item_id', 'product_id'))
    op.create_index('ix_recipe_line_store_id', 'recipe_line', ['store_id'])
    op.create_table('menu_sale',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), sa.ForeignKey('store.id'), nullable=False),
        sa.Column('menu_item_id', sa.Integer(), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('price_cents', sa.Integer(), nullable=False),
        sa.Column('cost_cents', sa.Integer(), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('operation_id', sa.Integer(), nullable=False),
        sa.Column('effective_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('quantity > 0 AND price_cents >= 0 AND cost_cents >= 0'),
        sa.ForeignKeyConstraint(['store_id', 'menu_item_id'], ['menu_item.store_id', 'menu_item.id']),
        sa.ForeignKeyConstraint(['store_id', 'actor_id'], ['user.store_id', 'user.id']),
        sa.ForeignKeyConstraint(['store_id', 'operation_id'], ['operation.store_id', 'operation.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('operation_id'))
    op.create_index('ix_menu_sale_store_id', 'menu_sale', ['store_id'])
    op.create_index('ix_menu_sale_effective_at', 'menu_sale', ['effective_at'])
    op.create_table('price_change',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('store_id', sa.Integer(), sa.ForeignKey('store.id'), nullable=False),
        sa.Column('product_id', sa.Integer(), nullable=False),
        sa.Column('supplier_id', sa.Integer(), nullable=True),
        sa.Column('old_cents', sa.Integer(), nullable=False),
        sa.Column('new_cents', sa.Integer(), nullable=False),
        sa.Column('source', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('old_cents >= 0 AND new_cents >= 0'),
        sa.ForeignKeyConstraint(['store_id', 'product_id'], ['product.store_id', 'product.id']),
        sa.ForeignKeyConstraint(['store_id', 'supplier_id'], ['supplier.store_id', 'supplier.id']),
        sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_price_change_store_id', 'price_change', ['store_id'])
    op.create_index('ix_price_change_created_at', 'price_change', ['created_at'])


def downgrade():
    op.drop_table('price_change')
    op.drop_table('menu_sale')
    op.drop_table('recipe_line')
    op.drop_table('menu_item')
    op.drop_index('ix_sale_menu_sale_id', table_name='sale')
    with op.batch_alter_table('sale') as batch_op:
        batch_op.drop_column('menu_sale_id')
    with op.batch_alter_table('product') as batch_op:
        batch_op.drop_column('usage_carry')
