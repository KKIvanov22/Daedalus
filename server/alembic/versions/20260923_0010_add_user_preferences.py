"""add account-synced editor preferences

Revision ID: 20260923_0010
Revises: 20260918_0009
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260923_0010"
down_revision = "20260918_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("theme", sa.String(length=8), nullable=True),
        sa.Column("save_mode", sa.String(length=8), nullable=False, server_default="auto"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("theme IS NULL OR theme IN ('light', 'dark')", name="ck_user_preferences_theme"),
        sa.CheckConstraint("save_mode IN ('auto', 'manual')", name="ck_user_preferences_save_mode"),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
