"""Add account-synced snap grid and routing-angle defaults.

Revision ID: 20261012_0012
Revises: 20260928_0011
"""

from alembic import op
import sqlalchemy as sa


revision = "20261012_0012"
down_revision = "20260928_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column("grid_nm", sa.Integer(), nullable=False, server_default="100000"))
    op.add_column("user_preferences", sa.Column("route_angle", sa.String(length=2), nullable=False, server_default="45"))
    op.create_check_constraint("ck_user_preferences_grid_nm", "user_preferences", "grid_nm BETWEEN 1000 AND 10000000")
    op.create_check_constraint("ck_user_preferences_route_angle", "user_preferences", "route_angle IN ('45', '90')")


def downgrade() -> None:
    op.drop_constraint("ck_user_preferences_route_angle", "user_preferences", type_="check")
    op.drop_constraint("ck_user_preferences_grid_nm", "user_preferences", type_="check")
    op.drop_column("user_preferences", "route_angle")
    op.drop_column("user_preferences", "grid_nm")
