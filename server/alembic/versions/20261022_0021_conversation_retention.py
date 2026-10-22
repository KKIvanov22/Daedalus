"""Owner-controlled conversation retention with asynchronous fenced erasure."""
from alembic import op
import sqlalchemy as sa

revision = "20261022_0021"
down_revision = "20261021_0020"
branch_labels = None
depends_on = None


def upgrade():
    # Existing conversations explicitly keep NULL policy; never silently expire
    # historical user data as a side effect of installing a new default.
    op.add_column("assistant_sessions", sa.Column("retention_days", sa.Integer(), nullable=True))
    for name in ("expires_at", "deleted_at", "cleanup_after"):
        op.add_column("assistant_sessions", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.add_column("assistant_sessions", sa.Column("cleanup_error", sa.String(64), nullable=True))
    op.create_check_constraint("ck_assistant_session_retention", "assistant_sessions", "(retention_days IS NULL AND expires_at IS NULL) OR (retention_days BETWEEN 1 AND 3650 AND expires_at IS NOT NULL)")
    op.create_index("ix_assistant_sessions_expiry", "assistant_sessions", ["expires_at", "session_id"], postgresql_where=sa.text("expires_at IS NOT NULL"))
    op.create_index("ix_assistant_sessions_deletion", "assistant_sessions", ["deleted_at", "session_id"], postgresql_where=sa.text("deleted_at IS NOT NULL"))


def downgrade():
    op.drop_index("ix_assistant_sessions_deletion", table_name="assistant_sessions")
    op.drop_index("ix_assistant_sessions_expiry", table_name="assistant_sessions")
    op.drop_constraint("ck_assistant_session_retention", "assistant_sessions", type_="check")
    for name in ("cleanup_error", "cleanup_after", "deleted_at", "expires_at", "retention_days"):
        op.drop_column("assistant_sessions", name)
