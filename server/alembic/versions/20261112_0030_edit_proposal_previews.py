"""Owned immutable edit previews with bounded body/receipt retention."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261112_0030"
down_revision = "20261109_0029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assistant_edit_proposals",
        sa.Column("proposal_id",pg.UUID(as_uuid=True),primary_key=True),
        sa.Column("owner_user_id",pg.UUID(as_uuid=True),sa.ForeignKey("users.user_id",ondelete="CASCADE"),nullable=False),
        sa.Column("client_request_id",pg.UUID(as_uuid=True),nullable=False),
        sa.Column("project_id",pg.UUID(as_uuid=True),sa.ForeignKey("projects.project_id",ondelete="CASCADE"),nullable=False),
        sa.Column("board_id",pg.UUID(as_uuid=True),sa.ForeignKey("pcb_boards.board_id",ondelete="CASCADE"),nullable=False),
        sa.Column("base_revision_id",pg.UUID(as_uuid=True),sa.ForeignKey("pcb_board_revisions.revision_id",ondelete="CASCADE"),nullable=False),
        sa.Column("base_revision",sa.Integer(),nullable=False),
        *[sa.Column(name,sa.String(64),nullable=False) for name in ["request_sha256","base_sha256","preview_sha256","payload_sha256"]],
        sa.Column("payload_json",sa.Text(),nullable=True),sa.Column("payload_bytes",sa.Integer(),nullable=False),
        sa.Column("operation_count",sa.Integer(),nullable=False),sa.Column("change_count",sa.Integer(),nullable=False),
        *[sa.Column(name,sa.DateTime(timezone=True),nullable=False) for name in ["created_at","expires_at","receipt_expires_at"]],
        sa.Column("erased_at",sa.DateTime(timezone=True),nullable=True),sa.Column("erasure_reason",sa.String(16),nullable=True),
        sa.UniqueConstraint("owner_user_id","client_request_id",name="uq_edit_proposal_request"),
        sa.CheckConstraint("base_revision >= 1",name="ck_edit_proposal_revision"),
        sa.CheckConstraint("payload_bytes BETWEEN 1 AND 16777216",name="ck_edit_proposal_size"),
        sa.CheckConstraint("expires_at > created_at AND receipt_expires_at >= expires_at",name="ck_edit_proposal_expiry"),
        sa.CheckConstraint("(payload_json IS NOT NULL AND erased_at IS NULL AND erasure_reason IS NULL AND payload_bytes = octet_length(payload_json) AND payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')) OR (payload_json IS NULL AND erased_at IS NOT NULL AND erasure_reason IS NOT NULL AND erasure_reason IN ('expired','dismissed','logout'))",name="ck_edit_proposal_payload"))
    for name,columns in [("owner_created",["owner_user_id","created_at","proposal_id"]),("board_created",["board_id","created_at","proposal_id"]),("project",["project_id"]),("expiry",["expires_at"]),("receipt_expiry",["receipt_expires_at"])]:
        op.create_index("ix_edit_proposal_"+name,"assistant_edit_proposals",columns)
    op.execute("""CREATE FUNCTION edit_proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW)-'payload_json'-'erased_at'-'erasure_reason') IS DISTINCT FROM
           (to_jsonb(OLD)-'payload_json'-'erased_at'-'erasure_reason') OR
           OLD.payload_json IS NULL OR NEW.payload_json IS NOT NULL OR
           NEW.erased_at IS NULL OR NEW.erasure_reason IS NULL OR NEW.erasure_reason NOT IN ('expired','dismissed','logout') THEN
          RAISE EXCEPTION 'Edit proposal preview and bindings are immutable';
        END IF;
        RETURN NEW;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pcb_boards b JOIN projects p ON p.project_id=b.project_id
        JOIN pcb_board_revisions r ON r.board_id=b.board_id
        WHERE b.board_id=NEW.board_id AND b.project_id=NEW.project_id AND p.owner_user_id=NEW.owner_user_id
          AND r.revision_id=NEW.base_revision_id AND r.revision=NEW.base_revision) THEN
        RAISE EXCEPTION 'Edit proposal ownership/revision binding is invalid';
      END IF;
      IF NEW.payload_json IS NULL OR NEW.operation_count NOT BETWEEN 1 AND 1000 OR NEW.change_count < 1 OR
         NEW.request_sha256 !~ '^[0-9a-f]{64}$' OR NEW.base_sha256 !~ '^[0-9a-f]{64}$' OR
         NEW.preview_sha256 !~ '^[0-9a-f]{64}$' OR NEW.payload_sha256 !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Edit proposal content metadata is invalid';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_proposal_guard BEFORE INSERT OR UPDATE ON assistant_edit_proposals
      FOR EACH ROW EXECUTE FUNCTION edit_proposal_guard();""")


def downgrade():
    op.drop_table("assistant_edit_proposals")
    op.execute("DROP FUNCTION edit_proposal_guard()")
