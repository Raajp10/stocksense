"""Purchasing details: pack size, minimum order and shelf life on products; partial receiving, the original
suggestion, a "sent to supplier" date and an expected delivery date on purchase orders

Revision ID: b3f7e2a9c4d1
Revises: a1d4f7b2c9e5
Create Date: 2026-12-08 20:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b3f7e2a9c4d1'
down_revision = 'a1d4f7b2c9e5'
branch_labels = None
depends_on = None


def upgrade():
    """Additive. Existing products have no pack/minimum (= order in single units); existing order lines have
    nothing received or cancelled yet, so a fully received order still reads as received."""
    op.add_column('product', sa.Column('pack_size', sa.Integer(), nullable=True))
    op.add_column('product', sa.Column('min_order_qty', sa.Integer(), nullable=True))
    op.add_column('product', sa.Column('shelf_life_days', sa.Integer(), nullable=True))
    op.add_column('purchase_order', sa.Column('sent_at', sa.DateTime(), nullable=True))
    op.add_column('purchase_order', sa.Column('expected_on', sa.Date(), nullable=True))
    op.add_column('purchase_order_item', sa.Column('suggested_quantity', sa.Integer(), nullable=True))
    op.add_column('purchase_order_item', sa.Column('received_quantity', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('purchase_order_item', sa.Column('cancelled_quantity', sa.Integer(), nullable=False, server_default='0'))
    # Orders received before this revision were received in full.
    op.execute("UPDATE purchase_order_item SET received_quantity = quantity WHERE order_id IN "
               "(SELECT id FROM purchase_order WHERE status = 'received')")


def downgrade():
    """Reverse the purchasing details schema changes."""
    with op.batch_alter_table('purchase_order_item', schema=None,
                              table_args=(sa.CheckConstraint("quantity > 0 AND cost_cents >= 0"),)) as batch_op:
        batch_op.drop_column('cancelled_quantity')
        batch_op.drop_column('received_quantity')
        batch_op.drop_column('suggested_quantity')
    with op.batch_alter_table('purchase_order', schema=None,
                              table_args=(sa.CheckConstraint("status IN ('draft','approved','received','cancelled')"),)) as batch_op:
        batch_op.drop_column('expected_on')
        batch_op.drop_column('sent_at')
    with op.batch_alter_table('product', schema=None,
                              table_args=(sa.CheckConstraint("cost_cents >= 0 AND price_cents >= 0 AND reorder_level >= 0"),)) as batch_op:
        batch_op.drop_column('shelf_life_days')
        batch_op.drop_column('min_order_qty')
        batch_op.drop_column('pack_size')
