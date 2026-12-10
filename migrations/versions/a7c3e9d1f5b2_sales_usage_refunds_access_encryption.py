"""Sales sources, discounts and refunds; products used in the store; staff permissions; encrypted supplier contacts and bill text

Revision ID: a7c3e9d1f5b2
Revises: e8b4f1c7a2d9
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7c3e9d1f5b2'
down_revision = 'e8b4f1c7a2d9'
branch_labels = None
depends_on = None


def upgrade():
    """Apply the sales usage refunds access encryption schema changes."""
    bind = op.get_bind()
    op.add_column('product', sa.Column('usage', sa.String(10), nullable=False, server_default='sold'))
    op.add_column('sale', sa.Column('discount_cents', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('sale', sa.Column('source', sa.String(12), nullable=False, server_default='manual'))
    op.add_column('user', sa.Column('permissions', sa.JSON(), nullable=True))
    # A unique index (not a table rebuild) lets refunds reference (store_id, sale id) on SQLite and PostgreSQL.
    op.create_index('uq_sale_store_id', 'sale', ['store_id', 'id'], unique=True)
    op.create_table('sale_refund',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('store_id', sa.Integer(), sa.ForeignKey('store.id'), nullable=False, index=True),
        sa.Column('sale_id', sa.Integer(), nullable=False, index=True),
        sa.Column('product_id', sa.Integer(), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('amount_cents', sa.Integer(), nullable=False),
        sa.Column('restocked', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('location_id', sa.Integer()),
        sa.Column('reason', sa.String(250), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('operation_id', sa.Integer(), nullable=False, unique=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, index=True),
        sa.CheckConstraint('quantity > 0 AND amount_cents >= 0'),
        sa.ForeignKeyConstraint(['store_id', 'sale_id'], ['sale.store_id', 'sale.id']),
        sa.ForeignKeyConstraint(['store_id', 'product_id'], ['product.store_id', 'product.id']),
        sa.ForeignKeyConstraint(['store_id', 'location_id'], ['location.store_id', 'location.id']),
        sa.ForeignKeyConstraint(['store_id', 'actor_id'], ['user.store_id', 'user.id']),
        sa.ForeignKeyConstraint(['store_id', 'operation_id'], ['operation.store_id', 'operation.id']))
    # Where each existing sale came from: till imports have pos- tokens; scans and sales-screen sales saved their
    # source from Dec 2026. Older ones cannot be told apart, so they are marked "unknown" rather than guessed.
    import json
    rows = bind.execute(sa.text('SELECT sale.id, operation.token, operation.result FROM sale JOIN operation ON operation.id = sale.operation_id')).all()
    for sale_id, token, result in rows:
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                result = {}
        saved = (result or {}).get('source')
        source = 'imported' if token.startswith('pos-') else saved if saved in ('scan', 'manual') else 'unknown'
        bind.execute(sa.text('UPDATE sale SET source = :s WHERE id = :i'), dict(s=source, i=sale_id))
    # Encrypted values are longer than the old limits (SQLite ignores lengths; PostgreSQL needs TEXT).
    if bind.dialect.name == 'postgresql':
        for column in ('contact', 'email', 'phone', 'address', 'notes'):
            op.alter_column('supplier', column, type_=sa.Text())
    from flask import has_app_context
    if has_app_context():
        from app.crypto import encrypt_existing
        encrypt_existing(bind)
    else:
        print('Run `flask --app app encrypt-data` to encrypt existing supplier contacts and bill text.')


def downgrade():
    # Values stay encrypted after a downgrade; decrypt first with the app if you need plain text again.
    """Reverse the sales usage refunds access encryption schema changes."""
    op.drop_table('sale_refund')
    op.drop_index('uq_sale_store_id', 'sale')
    for table, column in (('user', 'permissions'), ('sale', 'source'), ('sale', 'discount_cents'), ('product', 'usage')):
        op.drop_column(table, column)
