"""archive immutable PCB revisions in object storage

Revision ID: 20260918_0009
Revises: 20260917_0008
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260918_0009"
down_revision = "20260917_0008"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("pcb_board_revisions", sa.Column("snapshot_object_key", sa.Text(), nullable=True))
    op.add_column("pcb_board_revisions", sa.Column("source_object_key", sa.Text(), nullable=True))
    op.add_column("pcb_board_revisions", sa.Column("archive_status", sa.String(length=16), server_default="pending", nullable=False))
    op.execute("UPDATE pcb_board_revisions SET snapshot_object_key = 'legacy/' || revision_id::text || '/board.json' WHERE snapshot_object_key IS NULL")
    op.alter_column("pcb_board_revisions", "snapshot_object_key", nullable=False)
    op.create_index("ix_pcb_board_revisions_archive_status", "pcb_board_revisions", ["archive_status"])
    op.create_table("pcb_board_archive_jobs", sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("board_revision_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("source_payload", sa.LargeBinary(), nullable=True), sa.Column("status", sa.String(length=16), server_default="pending", nullable=False), sa.Column("attempts", sa.Integer(), server_default="0", nullable=False), sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True), sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True), sa.Column("last_error", sa.Text(), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')", name="ck_pcb_board_archive_jobs_status"), sa.ForeignKeyConstraint(["board_revision_id"], ["pcb_board_revisions.revision_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("job_id"), sa.UniqueConstraint("board_revision_id", name="uq_pcb_board_archive_jobs_revision"))
    op.create_index("ix_pcb_board_archive_jobs_board_revision_id", "pcb_board_archive_jobs", ["board_revision_id"])
    op.create_index("ix_pcb_board_archive_jobs_status", "pcb_board_archive_jobs", ["status"])
    op.create_index("ix_pcb_board_archive_jobs_available_at", "pcb_board_archive_jobs", ["available_at"])

def downgrade() -> None:
    op.drop_index("ix_pcb_board_archive_jobs_available_at", table_name="pcb_board_archive_jobs"); op.drop_index("ix_pcb_board_archive_jobs_status", table_name="pcb_board_archive_jobs"); op.drop_index("ix_pcb_board_archive_jobs_board_revision_id", table_name="pcb_board_archive_jobs"); op.drop_table("pcb_board_archive_jobs")
    op.drop_index("ix_pcb_board_revisions_archive_status", table_name="pcb_board_revisions")
    op.drop_column("pcb_board_revisions", "archive_status"); op.drop_column("pcb_board_revisions", "source_object_key"); op.drop_column("pcb_board_revisions", "snapshot_object_key")
