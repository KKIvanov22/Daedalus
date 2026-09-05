"""create project file storage lifecycle

Revision ID: 20260905_0004
Revises: 20260905_0003
Create Date: 2026-09-05 01:00:00
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260905_0004"
down_revision = "20260905_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_files",
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'uploaded', 'delete_pending', 'delete_failed')", name="ck_project_files_status"),
        sa.CheckConstraint("size_bytes > 0", name="ck_project_files_size_bytes"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id"),
        sa.UniqueConstraint("object_key"),
    )
    op.create_index("ix_project_files_project_id", "project_files", ["project_id"])
    op.create_index("ix_project_files_status", "project_files", ["status"])
    op.create_table(
        "storage_cleanup_jobs",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("target_type IN ('object', 'prefix')", name="ck_storage_cleanup_jobs_target_type"),
        sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')", name="ck_storage_cleanup_jobs_status"),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("ix_storage_cleanup_jobs_file_id", "storage_cleanup_jobs", ["file_id"])
    op.create_index("ix_storage_cleanup_jobs_status", "storage_cleanup_jobs", ["status"])
    op.create_index("ix_storage_cleanup_jobs_available_at", "storage_cleanup_jobs", ["available_at"])


def downgrade() -> None:
    op.drop_index("ix_storage_cleanup_jobs_available_at", table_name="storage_cleanup_jobs")
    op.drop_index("ix_storage_cleanup_jobs_status", table_name="storage_cleanup_jobs")
    op.drop_index("ix_storage_cleanup_jobs_file_id", table_name="storage_cleanup_jobs")
    op.drop_table("storage_cleanup_jobs")
    op.drop_index("ix_project_files_status", table_name="project_files")
    op.drop_index("ix_project_files_project_id", table_name="project_files")
    op.drop_table("project_files")
