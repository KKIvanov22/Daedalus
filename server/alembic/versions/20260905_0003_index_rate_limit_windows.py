"""index rate-limit bucket expiry

Revision ID: 20260905_0003
Revises: 20260905_0002
Create Date: 2026-09-05 00:05:00
"""

from alembic import op

revision = "20260905_0003"
down_revision = "20260905_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_rate_limit_buckets_window_started_at", "rate_limit_buckets", ["window_started_at"])


def downgrade() -> None:
    op.drop_index("ix_rate_limit_buckets_window_started_at", table_name="rate_limit_buckets")
