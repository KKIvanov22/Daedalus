"""Index project-scoped recovery admission and cascading erasure."""
from alembic import op

revision="20261109_0029"
down_revision="20261108_0028"
branch_labels=None
depends_on=None


def upgrade():
    op.create_index("ix_catalog_submission_project","catalog_submissions",["project_id"])


def downgrade():
    op.drop_index("ix_catalog_submission_project",table_name="catalog_submissions")
