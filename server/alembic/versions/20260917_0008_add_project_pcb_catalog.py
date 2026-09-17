"""add immutable project pcb catalog

Revision ID: 20260917_0008
Revises: 20260916_0007
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260917_0008"
down_revision = "20260916_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("project_component_definitions", sa.Column("component_definition_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("name", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("component_definition_id"))
    op.create_index("ix_pcd_project_id", "project_component_definitions", ["project_id"])
    op.create_table("project_component_definition_versions", sa.Column("component_definition_version_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("component_definition_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("version", sa.Integer(), nullable=False), sa.Column("canonical_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["component_definition_id"], ["project_component_definitions.component_definition_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("component_definition_version_id"), sa.UniqueConstraint("component_definition_id", "version", name="uq_pcdv_definition_version"))
    op.create_index("ix_pcdv_definition_id", "project_component_definition_versions", ["component_definition_id"])
    op.create_table("project_footprint_definitions", sa.Column("footprint_definition_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("name", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("footprint_definition_id"))
    op.create_index("ix_pfd_project_id", "project_footprint_definitions", ["project_id"])
    op.create_table("project_footprint_definition_versions", sa.Column("footprint_definition_version_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("footprint_definition_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("version", sa.Integer(), nullable=False), sa.Column("canonical_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["footprint_definition_id"], ["project_footprint_definitions.footprint_definition_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("footprint_definition_version_id"), sa.UniqueConstraint("footprint_definition_id", "version", name="uq_pfdv_definition_version"))
    op.create_index("ix_pfdv_definition_id", "project_footprint_definition_versions", ["footprint_definition_id"])


def downgrade() -> None:
    op.drop_index("ix_pfdv_definition_id", table_name="project_footprint_definition_versions")
    op.drop_table("project_footprint_definition_versions")
    op.drop_index("ix_pfd_project_id", table_name="project_footprint_definitions")
    op.drop_table("project_footprint_definitions")
    op.drop_index("ix_pcdv_definition_id", table_name="project_component_definition_versions")
    op.drop_table("project_component_definition_versions")
    op.drop_index("ix_pcd_project_id", table_name="project_component_definitions")
    op.drop_table("project_component_definitions")
