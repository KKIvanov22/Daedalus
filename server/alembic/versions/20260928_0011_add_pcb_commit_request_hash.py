"""bind PCB idempotency keys to the request they committed

Revision ID: 20260928_0011
Revises: 20260923_0010
"""
from alembic import op
import sqlalchemy as sa

revision = "20260928_0011"
down_revision = "20260923_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Historical commits did not retain the original request body; those rows
    # remain nullable and are checked against their operation log on retry.
    op.add_column("pcb_board_revisions", sa.Column("request_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("pcb_board_revisions", "request_hash")
