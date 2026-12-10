"""Supplier profiles: notes, an optional logo and an activity log (who created or changed what, including lead time)

Revision ID: e8b4f1c7a2d9
Revises: d6e9a2b5c8f1
"""
from alembic import op
import sqlalchemy as sa

revision = 'e8b4f1c7a2d9'
down_revision = 'd6e9a2b5c8f1'
branch_labels = None
depends_on = None


def upgrade():
    """Apply the supplier profiles schema changes."""
    op.add_column('supplier', sa.Column('notes', sa.String(1000), nullable=False, server_default=''))
    op.add_column('supplier', sa.Column('logo_key', sa.String(100)))
    op.add_column('supplier', sa.Column('activity', sa.JSON(), nullable=False, server_default='[]'))


def downgrade():
    # Plain DROP COLUMN (SQLite 3.35+, PostgreSQL): rebuilding the supplier table would trip the product foreign keys.
    """Reverse the supplier profiles schema changes."""
    for name in ('activity', 'logo_key', 'notes'):
        op.drop_column('supplier', name)
