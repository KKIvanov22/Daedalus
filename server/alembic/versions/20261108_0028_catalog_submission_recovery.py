"""Bounded owned immutable catalog submission recovery records."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261108_0028"
down_revision = "20261108_0027"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("catalog_submissions",
        sa.Column("owner_user_id",pg.UUID(as_uuid=True),sa.ForeignKey("users.user_id",ondelete="CASCADE"),primary_key=True),
        sa.Column("client_request_id",pg.UUID(as_uuid=True),primary_key=True),
        sa.Column("project_id",pg.UUID(as_uuid=True),sa.ForeignKey("projects.project_id",ondelete="CASCADE"),nullable=False),
        sa.Column("board_id",pg.UUID(as_uuid=True),sa.ForeignKey("pcb_boards.board_id",ondelete="CASCADE"),nullable=False),
        sa.Column("payload_json",sa.Text(),nullable=False),sa.Column("payload_bytes",sa.Integer(),nullable=False),sa.Column("payload_sha256",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("payload_bytes = octet_length(payload_json) AND payload_bytes BETWEEN 1 AND 131072",name="ck_catalog_submission_size"),
        sa.CheckConstraint("payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')",name="ck_catalog_submission_hash"),
        sa.CheckConstraint("expires_at > created_at",name="ck_catalog_submission_expiry"))
    op.create_index("ix_catalog_submission_board","catalog_submissions",["board_id","created_at","client_request_id"])
    op.create_index("ix_catalog_submission_expiry","catalog_submissions",["expires_at"])
    op.execute("""CREATE FUNCTION catalog_submission_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN RAISE EXCEPTION 'Catalog submission input is immutable'; END $$;
      CREATE TRIGGER catalog_submission_immutable BEFORE UPDATE ON catalog_submissions
      FOR EACH ROW EXECUTE FUNCTION catalog_submission_immutable();""")


def downgrade():
    op.drop_table("catalog_submissions")
    op.execute("DROP FUNCTION catalog_submission_immutable()")
