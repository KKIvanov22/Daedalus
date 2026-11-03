"""Project-owned datasheet retrieval jobs, audit and accepted-request quotas."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261022_0022"
down_revision = "20261022_0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("datasheet_jobs",
        sa.Column("document_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("source_snapshot", pg.JSONB(), nullable=False),
        sa.Column("source_policy_sha256", sa.String(64), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("limits", pg.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default="false"),
        *[sa.Column(name, sa.Integer(), nullable=False, server_default="0") for name in ("attempts", "archive_attempts")],
        *[sa.Column(name, sa.BigInteger(), nullable=False, server_default="0") for name in ("event_sequence", "reserved_bytes", "size_bytes")],
        sa.Column("sha256", sa.String(64)),
        sa.Column("receipt", pg.JSONB(), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("pending_payload", sa.LargeBinary()),
        sa.Column("object_key", sa.Text()),
        sa.Column("storage_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("storage_error", sa.String(64)),
        *[sa.Column(name, sa.DateTime(timezone=True)) for name in ("archive_locked_at", "started_at", "finished_at", "lease_expires_at")],
        *[sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()) for name in ("archive_available_at", "created_at")],
        sa.UniqueConstraint("owner_user_id", "client_request_id", name="uq_datasheet_request"),
        sa.CheckConstraint("status IN ('pending','running','completed','failed','cancelled')", name="ck_datasheet_status"),
        sa.CheckConstraint("reserved_bytes >= 0 AND size_bytes >= 0 AND attempts >= 0 AND event_sequence >= 0 AND archive_attempts >= 0", name="ck_datasheet_nonnegative"),
        sa.CheckConstraint("(status IN ('pending','running') AND reserved_bytes > 0) OR (status NOT IN ('pending','running') AND reserved_bytes = 0)", name="ck_datasheet_reservation"),
        sa.CheckConstraint("status != 'completed' OR (size_bytes > 0 AND sha256 IS NOT NULL AND object_key IS NOT NULL)", name="ck_datasheet_completion"),
        sa.CheckConstraint("storage_status IN ('pending','processing','uploaded','failed')", name="ck_datasheet_storage_status"),
    )
    for name, columns in [("project_history", ["project_id", "created_at", "document_id"]), ("owner_status", ["owner_user_id", "status"]), ("due", ["status", "created_at"]), ("archive", ["storage_status", "archive_available_at"])]:
        op.create_index("ix_datasheet_"+name, "datasheet_jobs", columns)
    op.create_table("datasheet_events",
        sa.Column("document_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_jobs.document_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sequence", sa.BigInteger(), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", pg.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table("datasheet_daily_usage",
        sa.Column("scope", sa.String(16), primary_key=True),
        sa.Column("scope_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("requests", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("requests >= 0", name="ck_datasheet_daily_nonnegative"),
    )


def downgrade():
    op.drop_table("datasheet_daily_usage")
    op.drop_table("datasheet_events")
    op.drop_table("datasheet_jobs")
