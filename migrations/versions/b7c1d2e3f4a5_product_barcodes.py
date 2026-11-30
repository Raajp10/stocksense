"""Product manufacturer barcodes

Revision ID: b7c1d2e3f4a5
Revises: e0874f2d0b09
Create Date: 2026-11-23 13:00:00

"""
from alembic import op
import sqlalchemy as sa

revision = 'b7c1d2e3f4a5'
down_revision = 'e0874f2d0b09'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN + unique index: avoids SQLite batch table recreation, which would drop
    # the product table's unnamed CHECK constraint.
    op.add_column('product', sa.Column('barcode', sa.String(length=32), nullable=True))
    op.create_index('uq_product_store_barcode', 'product', ['store_id', 'barcode'], unique=True)


def downgrade():
    op.drop_index('uq_product_store_barcode', table_name='product')
    with op.batch_alter_table('product', schema=None) as batch_op:
        batch_op.drop_column('barcode')
