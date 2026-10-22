"""Record explicitly reviewed scenario reuse across immutable revisions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261021_0020"
down_revision = "20261020_0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assistant_scenario_rebindings",
        sa.Column("rebinding_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_scenario_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_scenario_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("review_sha256", sa.String(64), nullable=False),
        sa.Column("review_version", sa.String(64), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_scenario_id", "target_scenario_id", "review_sha256", name="uq_assistant_scenario_rebinding"))
    for field in ("source_scenario_id", "target_scenario_id"):
        op.create_index(f"ix_assistant_scenario_rebindings_{field}", "assistant_scenario_rebindings", [field])


def downgrade():
    op.drop_table("assistant_scenario_rebindings")
