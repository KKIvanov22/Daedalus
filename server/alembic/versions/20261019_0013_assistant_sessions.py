"""Durable revision-bound assistant sessions, turns, events and evidence.

Revision ID: 20261019_0013
Revises: 20261012_0012
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261019_0013"
down_revision = "20261012_0012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assistant_sessions",
        sa.Column("session_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("board_id", pg.UUID(as_uuid=True), sa.ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_consent", sa.Boolean(), nullable=False),
        sa.Column("event_sequence", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_assistant_sessions_board_id", "assistant_sessions", ["board_id"])
    op.create_index("ix_assistant_sessions_owner_user_id", "assistant_sessions", ["owner_user_id"])
    op.create_table("assistant_messages",
        sa.Column("message_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("session_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("board_revision_id", pg.UUID(as_uuid=True), sa.ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("request", pg.JSONB(), nullable=False),
        sa.Column("response", pg.JSONB(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("model", sa.String(255), nullable=True),
        sa.Column("usage", pg.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("session_id", "client_request_id", name="uq_assistant_message_request"),
        sa.CheckConstraint("status IN ('pending','running','completed','cancelled','failed','stale')", name="ck_assistant_message_status"))
    op.create_index("ix_assistant_messages_session_id", "assistant_messages", ["session_id"])
    op.create_index("ix_assistant_messages_status", "assistant_messages", ["status"])
    op.create_index("uq_assistant_active_turn", "assistant_messages", ["session_id"], unique=True, postgresql_where=sa.text("status IN ('pending','running')"))
    op.create_table("assistant_events",
        sa.Column("session_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_sessions.session_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sequence", sa.BigInteger(), primary_key=True),
        sa.Column("message_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_messages.message_id", ondelete="CASCADE"), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", pg.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table("assistant_tool_runs",
        sa.Column("tool_run_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("message_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_messages.message_id", ondelete="CASCADE"), nullable=False),
        sa.Column("call_id", sa.String(255), nullable=False),
        sa.Column("tool", sa.String(64), nullable=False),
        sa.Column("arguments_digest", sa.String(64), nullable=False),
        sa.Column("result", pg.JSONB(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("message_id", "call_id", name="uq_assistant_tool_call"))
    op.create_index("ix_assistant_tool_runs_message_id", "assistant_tool_runs", ["message_id"])


def downgrade():
    op.drop_table("assistant_tool_runs")
    op.drop_table("assistant_events")
    op.drop_table("assistant_messages")
    op.drop_table("assistant_sessions")
