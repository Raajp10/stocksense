"""Purchase order details and immutable activity snapshots."""
from alembic import op
import sqlalchemy as sa
revision = 'd6e9a2b5c8f1'
down_revision = 'c5a8d3e1f6b2'
branch_labels = None
depends_on = None

def upgrade():
    """Apply the order activity schema changes."""
    op.add_column('purchase_order', sa.Column('details', sa.JSON(), nullable=False, server_default='{}'))

def downgrade():
    """Reverse the order activity schema changes."""
    op.drop_column('purchase_order', 'details')
