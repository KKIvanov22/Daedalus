"""Index immutable catalog creation order for stable keyset pagination."""
from alembic import op

revision = "20261107_0026"
down_revision = "20261107_0025"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index("ix_component_catalog_updated", table_name="component_catalog_parts")
    op.create_index("ix_component_catalog_created", "component_catalog_parts", ["project_id", "created_at", "part_id"])


def downgrade():
    op.drop_index("ix_component_catalog_created", table_name="component_catalog_parts")
    op.create_index("ix_component_catalog_updated", "component_catalog_parts", ["project_id", "updated_at", "part_id"])
