"""Owned immutable page-text jobs, bounded pages and admission audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261107_0023"
down_revision = "20261022_0022"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("datasheet_parse_jobs",
        sa.Column("parse_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_jobs.document_id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False),
        *[sa.Column(name, sa.String(64), nullable=False) for name in ("request_hash", "pdf_sha256", "parser_sha256")],
        sa.Column("pdf_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("read_seconds", sa.Integer(), nullable=False),
        *[sa.Column(name, pg.JSONB(), nullable=False) for name in ("limits", "selection", "summary")],
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        *[sa.Column(name, sa.BigInteger(), nullable=False, server_default="0") for name in ("event_sequence", "reserved_bytes", "stored_bytes")],
        sa.Column("result_sha256", sa.String(64)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        *[sa.Column(name, sa.DateTime(timezone=True)) for name in ("started_at", "finished_at", "lease_expires_at")],
        sa.UniqueConstraint("owner_user_id", "client_request_id", name="uq_datasheet_parse_request"),
        sa.CheckConstraint("status IN ('pending','running','completed','failed','cancelled')", name="ck_datasheet_parse_status"),
        sa.CheckConstraint("reserved_bytes >= 0 AND stored_bytes >= 0 AND attempts >= 0 AND event_sequence >= 0", name="ck_datasheet_parse_nonnegative"),
        sa.CheckConstraint("(status IN ('pending','running') AND reserved_bytes > 0) OR (status NOT IN ('pending','running') AND reserved_bytes = 0)", name="ck_datasheet_parse_reservation"),
        sa.CheckConstraint("status != 'completed' OR (stored_bytes > 0 AND result_sha256 IS NOT NULL)", name="ck_datasheet_parse_completion"),
        sa.CheckConstraint("pdf_size_bytes >= 5 AND read_seconds > 0", name="ck_datasheet_parse_input"),
    )
    for name, columns in [("history", ["document_id", "created_at", "parse_id"]), ("owner_status", ["owner_user_id", "status"]), ("due", ["status", "created_at"])]:
        op.create_index("ix_datasheet_parse_"+name, "datasheet_parse_jobs", columns)
    op.create_table("datasheet_parsed_pages",
        sa.Column("parse_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_parse_jobs.parse_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("page", sa.Integer(), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        *[sa.Column(name, sa.Integer(), nullable=False) for name in ("text_bytes", "text_chars", "removed_controls")],
        sa.Column("status", sa.String(16), nullable=False),
        sa.CheckConstraint("page >= 1 AND text_bytes >= 0 AND text_chars >= 0 AND removed_controls >= 0", name="ck_datasheet_page_bounds"),
        sa.CheckConstraint("status IN ('extracted','no_text')", name="ck_datasheet_page_status"),
        sa.CheckConstraint("text_chars = char_length(text) AND text_bytes = octet_length(text)", name="ck_datasheet_page_size"),
    )
    op.create_table("datasheet_parse_events",
        sa.Column("parse_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_parse_jobs.parse_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sequence", sa.BigInteger(), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", pg.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table("datasheet_parse_daily_usage",
        sa.Column("scope", sa.String(16), primary_key=True),
        sa.Column("scope_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("requests", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("requests >= 0", name="ck_datasheet_parse_daily_nonnegative"),
    )


def downgrade():
    for name in ("datasheet_parse_daily_usage", "datasheet_parse_events", "datasheet_parsed_pages", "datasheet_parse_jobs"):
        op.drop_table(name)
