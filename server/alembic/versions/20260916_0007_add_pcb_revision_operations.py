"""add pcb revision operation log and commit ancestry

Revision ID: 20260916_0007
Revises: 20260909_0006
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260916_0007"
down_revision = "20260909_0006"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("pcb_board_revisions", sa.Column("parent_revision_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("pcb_board_revisions", sa.Column("client_commit_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_unique_constraint("uq_pcb_board_revisions_board_client_commit", "pcb_board_revisions", ["board_id", "client_commit_id"])
    op.create_foreign_key("fk_pcb_board_revisions_parent_revision", "pcb_board_revisions", "pcb_board_revisions", ["parent_revision_id"], ["revision_id"], ondelete="RESTRICT")
    op.create_table("pcb_board_revision_operations", sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("board_revision_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("sequence", sa.Integer(), nullable=False), sa.Column("operation_type", sa.String(length=64), nullable=False), sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False), sa.ForeignKeyConstraint(["board_revision_id"], ["pcb_board_revisions.revision_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("operation_id"), sa.UniqueConstraint("board_revision_id", "sequence", name="uq_pcb_revision_operation_sequence"), sa.UniqueConstraint("operation_id", name="uq_pcb_revision_operation_id"))
    op.create_index("ix_pcb_board_revision_operations_board_revision_id", "pcb_board_revision_operations", ["board_revision_id"])

def downgrade() -> None:
    op.drop_index("ix_pcb_board_revision_operations_board_revision_id", table_name="pcb_board_revision_operations")
    op.drop_table("pcb_board_revision_operations")
    op.drop_constraint("fk_pcb_board_revisions_parent_revision", "pcb_board_revisions", type_="foreignkey")
    op.drop_constraint("uq_pcb_board_revisions_board_client_commit", "pcb_board_revisions", type_="unique")
    op.drop_column("pcb_board_revisions", "client_commit_id")
    op.drop_column("pcb_board_revisions", "parent_revision_id")
