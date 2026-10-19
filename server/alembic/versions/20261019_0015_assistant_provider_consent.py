"""Bind hosted inference consent to the configured data recipient.

Revision ID: 20261019_0015
Revises: 20261019_0014
"""
from alembic import op
import sqlalchemy as sa

revision = "20261019_0015"
down_revision = "20261019_0014"
branch_labels = None
depends_on = None


def upgrade():
    # Old sessions require fresh consent; never silently migrate permission to
    # an arbitrary provider configured after the original conversation.
    op.add_column("assistant_sessions", sa.Column("provider_binding", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("assistant_sessions", "provider_binding")
