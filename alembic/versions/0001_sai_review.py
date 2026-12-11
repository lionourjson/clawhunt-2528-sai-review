"""Create SAI task and review callback tables."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_sai_review"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    for table in ("sai_tasks", "sai_review_callback_logs"):
        op.create_table(table,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sai_tasks", sa.Column("status", sa.String(32), nullable=False, server_default="succeeded"))
    op.add_column("sai_tasks", sa.Column("output_version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("sai_tasks", sa.Column("review_item_id", sa.String(128)))
    op.add_column("sai_tasks", sa.Column("decision", sa.String(32)))
    op.add_column("sai_review_callback_logs", sa.Column("callback_id", sa.String(128), nullable=False))
    op.add_column("sai_review_callback_logs", sa.Column("task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sai_tasks.id"), nullable=False))
    op.add_column("sai_review_callback_logs", sa.Column("decision", sa.String(32), nullable=False))
    op.create_unique_constraint("uq_sai_callback_id", "sai_review_callback_logs", ["callback_id"])

def downgrade():
    op.drop_table("sai_review_callback_logs")
    op.drop_table("sai_tasks")
