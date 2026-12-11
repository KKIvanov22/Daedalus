"""Recover a lost approval-grant response using its exact request identity.

Revision ID: 20261211_0042
Revises: 20261202_0041
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg


revision = "20261211_0042"
down_revision = "20261202_0041"
branch_labels = None
depends_on = None


def upgrade():
    # Volatile UUID defaults give every legacy row a distinct, unreachable
    # request identity without updating immutable approval records.
    op.add_column("assistant_edit_approvals", sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False, server_default=sa.text("gen_random_uuid()")))
    op.add_column("assistant_edit_approvals", sa.Column("request_sha256", sa.String(length=64), nullable=False, server_default="0" * 64))
    op.alter_column("assistant_edit_approvals", "client_request_id", server_default=None)
    op.alter_column("assistant_edit_approvals", "request_sha256", server_default=None)
    op.create_unique_constraint("uq_edit_approval_owner_request", "assistant_edit_approvals", ["owner_user_id", "client_request_id"])
    op.create_check_constraint("ck_edit_approval_request_sha256", "assistant_edit_approvals", "request_sha256 ~ '^[0-9a-f]{64}$'")


def downgrade():
    op.drop_constraint("ck_edit_approval_request_sha256", "assistant_edit_approvals", type_="check")
    op.drop_constraint("uq_edit_approval_owner_request", "assistant_edit_approvals", type_="unique")
    op.drop_column("assistant_edit_approvals", "request_sha256")
    op.drop_column("assistant_edit_approvals", "client_request_id")
