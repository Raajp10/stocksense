"""Join the two compatible, released barcode migration histories."""
revision='c9d8e7f6a5b4'
down_revision=('b7c1d2e3f4a5','b7c3d9e1a2f4')
branch_labels=None
depends_on=None

def upgrade():
    """Apply the merge barcode histories schema changes."""
    pass

def downgrade():
    """Reverse the merge barcode histories schema changes."""
    pass
