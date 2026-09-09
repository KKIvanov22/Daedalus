"""create pcb boards and revision-bound validation runs

Revision ID: 20260909_0006
Revises: 20260905_0005
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260909_0006"
down_revision = "20260905_0005"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("pcb_boards", sa.Column("board_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("name", sa.Text(), nullable=False), sa.Column("current_revision", sa.Integer(), server_default="1", nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("board_id"))
    op.create_index("ix_pcb_boards_project_id", "pcb_boards", ["project_id"])
    op.create_table("pcb_board_revisions", sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("board_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("revision", sa.Integer(), nullable=False), sa.Column("source_format", sa.String(length=64), nullable=False), sa.Column("source_filename", sa.Text(), nullable=False), sa.Column("canonical_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False), sa.Column("import_report", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["board_id"], ["pcb_boards.board_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("revision_id"), sa.UniqueConstraint("board_id", "revision", name="uq_pcb_board_revisions_board_revision"))
    op.create_index("ix_pcb_board_revisions_board_id", "pcb_board_revisions", ["board_id"])
    op.create_table("validation_runs", sa.Column("validation_run_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("board_revision_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("status", sa.String(length=16), server_default="completed", nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False), sa.ForeignKeyConstraint(["board_revision_id"], ["pcb_board_revisions.revision_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("validation_run_id"))
    op.create_index("ix_validation_runs_board_revision_id", "validation_runs", ["board_revision_id"])
    op.create_table("validation_violations", sa.Column("violation_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("validation_run_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("ordinal", sa.Integer(), nullable=False), sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False), sa.ForeignKeyConstraint(["validation_run_id"], ["validation_runs.validation_run_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("violation_id"))
    op.create_index("ix_validation_violations_validation_run_id", "validation_violations", ["validation_run_id"])

def downgrade() -> None:
    op.drop_index("ix_validation_violations_validation_run_id", table_name="validation_violations"); op.drop_table("validation_violations"); op.drop_index("ix_validation_runs_board_revision_id", table_name="validation_runs"); op.drop_table("validation_runs"); op.drop_index("ix_pcb_board_revisions_board_id", table_name="pcb_board_revisions"); op.drop_table("pcb_board_revisions"); op.drop_index("ix_pcb_boards_project_id", table_name="pcb_boards"); op.drop_table("pcb_boards")
