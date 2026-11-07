"""Index project-scoped parse admission and retained-output accounting."""
from alembic import op

revision = "20261107_0024"
down_revision = "20261107_0023"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_datasheet_parse_project_status", "datasheet_parse_jobs", ["project_id", "status"])


def downgrade():
    op.drop_index("ix_datasheet_parse_project_status", table_name="datasheet_parse_jobs")
