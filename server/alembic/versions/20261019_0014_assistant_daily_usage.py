"""Reserve and settle per-user/project daily inference token budgets.

Revision ID: 20261019_0014
Revises: 20261019_0013
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261019_0014"
down_revision = "20261019_0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_messages", sa.Column("quota_day", sa.Date(), nullable=True))
    op.add_column("assistant_messages", sa.Column("quota_project_id", pg.UUID(as_uuid=True), nullable=True))
    op.add_column("assistant_messages", sa.Column("reserved_tokens", sa.BigInteger(), nullable=False, server_default="0"))
    op.create_table("assistant_daily_usage",
        sa.Column("scope", sa.String(16), primary_key=True),
        sa.Column("scope_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("used_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reserved_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("used_tokens >= 0 AND reserved_tokens >= 0", name="ck_assistant_daily_usage_nonnegative"))


def downgrade():
    op.drop_table("assistant_daily_usage")
    op.drop_column("assistant_messages", "reserved_tokens")
    op.drop_column("assistant_messages", "quota_project_id")
    op.drop_column("assistant_messages", "quota_day")
