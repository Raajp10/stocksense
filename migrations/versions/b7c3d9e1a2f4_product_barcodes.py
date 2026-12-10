"""Manufacturer barcodes on products (EAN/UPC/Code 128), unique per store

Revision ID: b7c3d9e1a2f4
Revises: e0874f2d0b09
Create Date: 2026-11-29 22:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'b7c3d9e1a2f4'
down_revision = 'e0874f2d0b09'
branch_labels = None
depends_on = None


def upgrade():
    # Two released branches introduced this same column. Accept either history
    # without losing barcode values or SQLite's existing CHECK constraints.
    """Apply the product barcodes schema changes."""
    bind=op.get_bind()
    columns={c['name']:c for c in sa.inspect(bind).get_columns('product')}
    if 'barcode' not in columns:
        op.add_column('product',sa.Column('barcode',sa.String(length=48),nullable=True))
    elif 48==48 and bind.dialect.name!='sqlite' and getattr(columns['barcode']['type'],'length',48)<48:
        op.alter_column('product','barcode',existing_type=columns['barcode']['type'],type_=sa.String(48))
    indexes={i['name'] for i in sa.inspect(bind).get_indexes('product')}
    if 'uq_product_store_barcode' not in indexes:
        op.create_index('uq_product_store_barcode','product',['store_id','barcode'],unique=True)


def downgrade():
    """Reverse the product barcodes schema changes."""
    bind=op.get_bind()
    versions=set(bind.execute(sa.text('SELECT version_num FROM alembic_version')).scalars())
    if 'b7c1d2e3f4a5' in versions:
        return  # the other applied branch still owns the shared barcode column
    if 'barcode' not in {c['name'] for c in sa.inspect(bind).get_columns('product')}: return
    if 'uq_product_store_barcode' in {i['name'] for i in sa.inspect(bind).get_indexes('product')}:
        op.drop_index('uq_product_store_barcode',table_name='product')
    with op.batch_alter_table('product',schema=None) as batch_op:
        batch_op.drop_column('barcode')
