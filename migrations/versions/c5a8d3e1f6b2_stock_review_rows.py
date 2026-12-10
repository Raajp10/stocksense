"""Stock reviews: per-row count time, counter, cutoff, skip/recount state and linked correction; review scope;
optional location review frequency

Revision ID: c5a8d3e1f6b2
Revises: b3f7e2a9c4d1
Create Date: 2026-12-08 22:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c5a8d3e1f6b2'
down_revision = 'b3f7e2a9c4d1'
branch_labels = None
depends_on = None


def upgrade():
    """Additive. Existing rows: counted rows become 'counted'; rows of approved sheets become 'adjusted' or 'matched'
    with the sheet's submit/approval times, so history and "last counted" keep working."""
    op.add_column('count_session', sa.Column('scope', sa.String(20), nullable=False, server_default='selected'))
    op.add_column('count_session', sa.Column('full_locations', sa.JSON(), nullable=True))
    op.add_column('count_session_line', sa.Column('row_status', sa.String(20), nullable=False, server_default='open'))
    op.add_column('count_session_line', sa.Column('counted_at', sa.DateTime(), nullable=True))
    op.add_column('count_session_line', sa.Column('counted_by', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('baseline_movement_id', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('count_version', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('count_movement_id', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('skip_reason', sa.String(250), nullable=False, server_default=''))
    op.add_column('count_session_line', sa.Column('correction_reason', sa.String(250), nullable=False, server_default=''))
    op.add_column('count_session_line', sa.Column('adjusted_delta', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('adjustment_operation_id', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('decided_by', sa.Integer(), nullable=True))
    op.add_column('count_session_line', sa.Column('decided_at', sa.DateTime(), nullable=True))
    op.add_column('location', sa.Column('count_every_days', sa.Integer(), nullable=True))
    op.execute("UPDATE count_session_line SET row_status='counted', count_version=observed_version, "
               "counted_at=(SELECT submitted_at FROM count_session WHERE count_session.id=count_session_line.session_id) "
               "WHERE counted_quantity IS NOT NULL")
    op.execute("UPDATE count_session_line SET "
               "row_status=CASE WHEN counted_quantity=expected_quantity THEN 'matched' ELSE 'adjusted' END, "
               "adjusted_delta=CASE WHEN counted_quantity=expected_quantity THEN NULL ELSE counted_quantity-expected_quantity END, "
               "decided_by=(SELECT reviewed_by FROM count_session WHERE count_session.id=count_session_line.session_id), "
               "decided_at=(SELECT reviewed_at FROM count_session WHERE count_session.id=count_session_line.session_id) "
               "WHERE counted_quantity IS NOT NULL AND session_id IN (SELECT id FROM count_session WHERE status='approved')")


def downgrade():
    """Reverse the stock review rows schema changes."""
    with op.batch_alter_table('location', schema=None,
                              table_args=(sa.CheckConstraint("kind IN ('shelf','backroom','general')"),)) as batch_op:
        batch_op.drop_column('count_every_days')
    with op.batch_alter_table('count_session_line', schema=None, table_args=(
            sa.CheckConstraint("expected_quantity >= 0 AND (counted_quantity IS NULL OR counted_quantity >= 0)"),)) as batch_op:
        for name in ('decided_at', 'decided_by', 'adjustment_operation_id', 'adjusted_delta', 'correction_reason', 'skip_reason',
                     'count_movement_id', 'count_version', 'baseline_movement_id', 'counted_by', 'counted_at', 'row_status'):
            batch_op.drop_column(name)
    with op.batch_alter_table('count_session', schema=None, table_args=(
            sa.CheckConstraint("status IN ('counting','submitted','approved','rejected')"),)) as batch_op:
        batch_op.drop_column('full_locations')
        batch_op.drop_column('scope')
