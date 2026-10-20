"""Immutable revision-bound engineering scenarios.

Revision ID: 20261019_0016
Revises: 20261019_0015
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261019_0016"
down_revision = "20261019_0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assistant_scenarios",
        sa.Column("scenario_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("board_revision_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("board_revision_id", "input_sha256", name="uq_assistant_scenario_input"))
    op.create_index("ix_assistant_scenarios_board_revision_id", "assistant_scenarios", ["board_revision_id"])


def downgrade():
    op.drop_table("assistant_scenarios")
