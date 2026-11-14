"""Immutable approvals, atomic edit/audit records and durable post-check work."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261114_0031"
down_revision = "20261112_0030"
branch_labels = None
depends_on = None


def scope():
    return [sa.Column(name,pg.UUID(as_uuid=True),sa.ForeignKey(target,ondelete="CASCADE"),nullable=False)
        for name,target in [("owner_user_id","users.user_id"),("project_id","projects.project_id"),("board_id","pcb_boards.board_id")]]


def upgrade():
    op.create_table("assistant_edit_approvals",
        sa.Column("approval_id",pg.UUID(as_uuid=True),primary_key=True),*scope(),
        sa.Column("proposal_id",pg.UUID(as_uuid=True),nullable=False),
        sa.Column("base_revision_id",pg.UUID(as_uuid=True),sa.ForeignKey("pcb_board_revisions.revision_id",ondelete="CASCADE"),nullable=False),
        *[sa.Column(name,sa.String(64),nullable=False) for name in ["payload_sha256","checks_sha256","inverse_sha256"]],
        sa.Column("token_digest",sa.String(64),nullable=True),
        *[sa.Column(name,sa.DateTime(timezone=True),nullable=False) for name in ["created_at","expires_at","receipt_expires_at"]],
        sa.Column("closed_at",sa.DateTime(timezone=True),nullable=True),sa.Column("closed_reason",sa.String(16),nullable=True),
        sa.CheckConstraint("expires_at > created_at AND expires_at <= created_at + interval '1 hour' AND receipt_expires_at >= expires_at",name="ck_edit_approval_expiry"),
        sa.CheckConstraint("(closed_at IS NULL AND closed_reason IS NULL AND token_digest IS NOT NULL AND token_digest ~ '^[0-9a-f]{64}$') OR (closed_at IS NOT NULL AND closed_reason IS NOT NULL AND token_digest IS NULL AND closed_reason IN ('consumed','replaced','revoked','dismissed','expired','logout'))",name="ck_edit_approval_state"))
    for name,columns in [("owner_created",["owner_user_id","created_at"]),("project_created",["project_id","created_at"]),("expiry",["closed_at","expires_at"]),("receipt_expiry",["receipt_expires_at"])]:
        op.create_index("ix_edit_approval_"+name,"assistant_edit_approvals",columns)
    op.create_index("uq_edit_approval_live_proposal","assistant_edit_approvals",["proposal_id"],unique=True,postgresql_where=sa.text("closed_at IS NULL"))
    op.create_table("assistant_edit_transactions",
        sa.Column("transaction_id",pg.UUID(as_uuid=True),primary_key=True),*scope(),
        sa.Column("proposal_id",pg.UUID(as_uuid=True),nullable=False),
        sa.Column("approval_id",pg.UUID(as_uuid=True),sa.ForeignKey("assistant_edit_approvals.approval_id",deferrable=True,initially="DEFERRED"),nullable=False),
        sa.Column("client_request_id",pg.UUID(as_uuid=True),nullable=False),
        *[sa.Column(name,sa.String(64),nullable=False) for name in ["request_sha256","payload_sha256","committed_sha256","inverse_sha256","audit_sha256"]],
        *[sa.Column(name,pg.UUID(as_uuid=True),sa.ForeignKey("pcb_board_revisions.revision_id",ondelete="CASCADE"),nullable=False) for name in ["base_revision_id","committed_revision_id"]],
        sa.Column("committed_revision",sa.Integer(),nullable=False),
        sa.Column("inverse_json",sa.Text(),nullable=False),sa.Column("inverse_bytes",sa.Integer(),nullable=False),
        sa.Column("audit_json",sa.Text(),nullable=False),sa.Column("audit_bytes",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("owner_user_id","client_request_id",name="uq_edit_transaction_request"),
        sa.UniqueConstraint("proposal_id",name="uq_edit_transaction_proposal"),
        sa.UniqueConstraint("approval_id",name="uq_edit_transaction_approval"),
        sa.UniqueConstraint("committed_revision_id",name="uq_edit_transaction_revision"),
        sa.CheckConstraint("inverse_bytes BETWEEN 1 AND 16777216 AND inverse_bytes = octet_length(inverse_json) AND inverse_sha256 = encode(pg_catalog.sha256(convert_to(inverse_json,'UTF8')),'hex')",name="ck_edit_transaction_inverse"),
        sa.CheckConstraint("audit_bytes BETWEEN 1 AND 16777216 AND audit_bytes = octet_length(audit_json) AND audit_sha256 = encode(pg_catalog.sha256(convert_to(audit_json,'UTF8')),'hex')",name="ck_edit_transaction_audit"))
    op.create_index("ix_edit_transaction_board_created","assistant_edit_transactions",["board_id","created_at","transaction_id"])
    op.create_table("assistant_edit_audit_events",
        sa.Column("event_id",pg.UUID(as_uuid=True),primary_key=True),*scope(),
        sa.Column("proposal_id",pg.UUID(as_uuid=True),nullable=False),sa.Column("approval_id",pg.UUID(as_uuid=True),nullable=False),
        sa.Column("transaction_id",pg.UUID(as_uuid=True),nullable=True),sa.Column("kind",sa.String(16),nullable=False),sa.Column("payload",pg.JSONB(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("transaction_id",name="uq_edit_audit_commit_transaction"),
        sa.CheckConstraint("(kind = 'committed') = (transaction_id IS NOT NULL)",name="ck_edit_audit_transaction"),
        sa.CheckConstraint("kind IN ('approved','replaced','revoked','dismissed','expired','logout','committed') AND expires_at > created_at AND octet_length(payload::text) <= 8192",name="ck_edit_audit_event"))
    op.create_index("ix_edit_audit_proposal_created","assistant_edit_audit_events",["proposal_id","created_at","event_id"])
    op.create_index("ix_edit_audit_expiry","assistant_edit_audit_events",["expires_at"])
    op.create_table("assistant_edit_post_checks",
        sa.Column("transaction_id",pg.UUID(as_uuid=True),sa.ForeignKey("assistant_edit_transactions.transaction_id",ondelete="CASCADE"),primary_key=True),
        sa.Column("revision_id",pg.UUID(as_uuid=True),sa.ForeignKey("pcb_board_revisions.revision_id",ondelete="CASCADE"),nullable=False),
        sa.Column("status",sa.String(16),nullable=False,server_default="pending"),sa.Column("attempts",sa.Integer(),nullable=False,server_default="0"),
        sa.Column("lease_token",pg.UUID(as_uuid=True),nullable=True),sa.Column("lease_expires_at",sa.DateTime(timezone=True),nullable=True),
        sa.Column("next_run_at",sa.DateTime(timezone=True),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("finished_at",sa.DateTime(timezone=True),nullable=True),sa.Column("error_code",sa.String(64),nullable=True),
        sa.Column("result_json",sa.Text(),nullable=True),sa.Column("result_bytes",sa.Integer(),nullable=True),sa.Column("result_sha256",sa.String(64),nullable=True),
        sa.CheckConstraint("attempts BETWEEN 0 AND 10",name="ck_edit_post_check_attempts"),
        sa.CheckConstraint("(status = 'pending' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NULL AND result_json IS NULL) OR (status = 'running' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL AND finished_at IS NULL AND result_json IS NULL) OR (status = 'completed' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NOT NULL AND error_code IS NULL AND result_json IS NOT NULL AND result_bytes IS NOT NULL AND result_sha256 IS NOT NULL AND result_bytes BETWEEN 1 AND 16777216 AND result_bytes = octet_length(result_json) AND result_sha256 = encode(pg_catalog.sha256(convert_to(result_json,'UTF8')),'hex')) OR (status = 'failed' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NOT NULL AND error_code IS NOT NULL AND result_json IS NULL)",name="ck_edit_post_check_state"))
    op.create_index("ix_edit_post_check_due","assistant_edit_post_checks",["status","next_run_at"])
    op.execute("""
    CREATE FUNCTION edit_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-'token_digest'-'closed_at'-'closed_reason') IS DISTINCT FROM (to_jsonb(OLD)-'token_digest'-'closed_at'-'closed_reason')
          OR OLD.closed_at IS NOT NULL OR NEW.closed_at IS NULL OR NEW.closed_at<OLD.created_at OR NEW.closed_reason IS NULL OR NEW.token_digest IS NOT NULL THEN
          RAISE EXCEPTION 'Approval scope and credentials are immutable except one-way closure';
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.closed_at IS NOT NULL OR NEW.token_digest IS NULL OR
        NEW.payload_sha256 !~ '^[0-9a-f]{64}$' OR NEW.checks_sha256 !~ '^[0-9a-f]{64}$' OR NEW.inverse_sha256 !~ '^[0-9a-f]{64}$' OR NOT EXISTS (
        SELECT 1 FROM assistant_edit_proposals e JOIN pcb_boards b ON b.board_id=e.board_id AND b.project_id=e.project_id
          JOIN projects p ON p.project_id=e.project_id
        WHERE e.proposal_id=NEW.proposal_id AND e.owner_user_id=NEW.owner_user_id AND p.owner_user_id=NEW.owner_user_id
          AND e.project_id=NEW.project_id AND e.board_id=NEW.board_id AND e.base_revision_id=NEW.base_revision_id
          AND e.payload_sha256=NEW.payload_sha256 AND e.erased_at IS NULL AND e.expires_at>clock_timestamp()
          AND NEW.created_at>=e.created_at AND NEW.expires_at>clock_timestamp() AND NEW.expires_at<=e.expires_at AND b.current_revision=e.base_revision) THEN
        RAISE EXCEPTION 'Approval ownership, active proposal or revision binding is invalid';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_approval_guard BEFORE INSERT OR UPDATE ON assistant_edit_approvals FOR EACH ROW EXECUTE FUNCTION edit_approval_guard();

    CREATE FUNCTION edit_transaction_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'Edit transactions are immutable'; END IF;
      IF NEW.request_sha256 !~ '^[0-9a-f]{64}$' OR NEW.committed_sha256 !~ '^[0-9a-f]{64}$' OR NOT EXISTS (
        SELECT 1 FROM assistant_edit_approvals a JOIN pcb_boards b ON b.board_id=a.board_id AND b.project_id=a.project_id
          JOIN projects p ON p.project_id=b.project_id JOIN pcb_board_revisions r ON r.board_id=b.board_id
          JOIN pcb_board_revisions parent ON parent.revision_id=r.parent_revision_id AND parent.board_id=b.board_id
        WHERE a.approval_id=NEW.approval_id AND a.closed_reason='consumed' AND a.owner_user_id=NEW.owner_user_id
          AND p.owner_user_id=NEW.owner_user_id AND a.board_id=NEW.board_id AND a.project_id=NEW.project_id
          AND a.proposal_id=NEW.proposal_id AND a.payload_sha256=NEW.payload_sha256 AND a.inverse_sha256=NEW.inverse_sha256
          AND a.base_revision_id=NEW.base_revision_id AND r.revision_id=NEW.committed_revision_id
          AND parent.revision_id=NEW.base_revision_id AND r.revision=parent.revision+1 AND r.revision=NEW.committed_revision
          AND r.client_commit_id=NEW.client_request_id AND b.current_revision=r.revision) THEN
        RAISE EXCEPTION 'Edit transaction authorization/revision binding is invalid';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_transaction_guard BEFORE INSERT OR UPDATE ON assistant_edit_transactions FOR EACH ROW EXECUTE FUNCTION edit_transaction_guard();

    CREATE FUNCTION edit_consumption_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE aid uuid; a assistant_edit_approvals;
    BEGIN
      IF TG_TABLE_NAME='assistant_edit_approvals' THEN
        IF NEW.closed_reason IS DISTINCT FROM 'consumed' THEN RETURN NULL; END IF;
      END IF;
      aid=NEW.approval_id;
      SELECT * INTO a FROM assistant_edit_approvals WHERE approval_id=aid;
      IF NOT FOUND AND NOT EXISTS (SELECT 1 FROM assistant_edit_transactions WHERE approval_id=aid) THEN RETURN NULL; END IF;
      IF a.closed_reason IS DISTINCT FROM 'consumed' OR NOT EXISTS (SELECT 1 FROM assistant_edit_transactions t WHERE t.approval_id=aid) THEN
        RAISE EXCEPTION 'Consumed approval must commit with exactly one transaction' USING ERRCODE='23514',CONSTRAINT='ck_edit_consumption_binding';
      END IF;
      IF NOT EXISTS (SELECT 1 FROM assistant_edit_transactions t
          JOIN assistant_edit_post_checks c ON c.transaction_id=t.transaction_id AND c.revision_id=t.committed_revision_id
          JOIN assistant_edit_audit_events e ON e.transaction_id=t.transaction_id AND e.approval_id=aid AND e.kind='committed'
          JOIN validation_runs v ON v.board_revision_id=t.committed_revision_id
          JOIN pcb_board_archive_jobs j ON j.board_revision_id=t.committed_revision_id WHERE t.approval_id=aid) THEN
        RAISE EXCEPTION 'Consumed approval requires transaction, audit, validation, archive and post-check work' USING ERRCODE='23514',CONSTRAINT='ck_edit_consumption_binding';
      END IF;
      IF clock_timestamp()>=a.expires_at OR a.closed_at>a.expires_at THEN
        RAISE EXCEPTION 'Approval expired before publication' USING ERRCODE='23514',CONSTRAINT='ck_edit_approval_commit_expiry';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER edit_approval_consumption AFTER UPDATE ON assistant_edit_approvals DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_consumption_guard();
    CREATE CONSTRAINT TRIGGER edit_transaction_consumption AFTER INSERT ON assistant_edit_transactions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_consumption_guard();

    CREATE FUNCTION edit_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'Edit audit events are append-only'; END IF;
      IF jsonb_typeof(NEW.payload) IS DISTINCT FROM 'object' OR EXISTS (SELECT 1 FROM jsonb_object_keys(NEW.payload) k WHERE k NOT IN ('payload_sha256','checks_sha256','inverse_sha256','request_sha256','revision_id')) OR NOT EXISTS (
        SELECT 1 FROM assistant_edit_approvals a
        WHERE a.approval_id=NEW.approval_id AND a.proposal_id=NEW.proposal_id AND a.owner_user_id=NEW.owner_user_id
          AND a.project_id=NEW.project_id AND a.board_id=NEW.board_id
          AND ((NEW.kind='approved' AND a.closed_at IS NULL) OR (NEW.kind='committed' AND a.closed_reason='consumed') OR NEW.kind=a.closed_reason)) THEN
        RAISE EXCEPTION 'Edit audit event scope or credential-free payload is invalid';
      END IF;
      IF NEW.kind='committed' AND NOT EXISTS (SELECT 1 FROM assistant_edit_transactions t WHERE t.transaction_id=NEW.transaction_id AND t.approval_id=NEW.approval_id) THEN
        RAISE EXCEPTION 'Commit audit event must reference its transaction';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_audit_guard BEFORE INSERT OR UPDATE ON assistant_edit_audit_events FOR EACH ROW EXECUTE FUNCTION edit_audit_guard();

    CREATE FUNCTION edit_issuance_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF EXISTS (SELECT 1 FROM assistant_edit_approvals WHERE approval_id=NEW.approval_id) AND NOT EXISTS (
          SELECT 1 FROM assistant_edit_audit_events WHERE approval_id=NEW.approval_id AND kind='approved') THEN
        RAISE EXCEPTION 'Approval issuance must commit with its audit event' USING ERRCODE='23514',CONSTRAINT='ck_edit_approval_audit';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER edit_approval_issuance AFTER INSERT ON assistant_edit_approvals DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_issuance_guard();

    CREATE FUNCTION edit_transaction_erasure_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF EXISTS (SELECT 1 FROM users WHERE user_id=OLD.owner_user_id) AND
         EXISTS (SELECT 1 FROM projects WHERE project_id=OLD.project_id) AND
         EXISTS (SELECT 1 FROM pcb_boards WHERE board_id=OLD.board_id) THEN
        RAISE EXCEPTION 'Committed edit history can only be erased with its owning scope' USING ERRCODE='23514',CONSTRAINT='ck_edit_transaction_erasure';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER edit_transaction_erasure AFTER DELETE ON assistant_edit_transactions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_transaction_erasure_guard();

    CREATE FUNCTION edit_post_check_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='INSERT' THEN
        IF NEW.status<>'pending' OR NEW.attempts<>0 OR NOT EXISTS (SELECT 1 FROM assistant_edit_transactions t WHERE t.transaction_id=NEW.transaction_id AND t.committed_revision_id=NEW.revision_id) THEN
          RAISE EXCEPTION 'Post-check must start pending on its committed revision';
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.transaction_id<>OLD.transaction_id OR NEW.revision_id<>OLD.revision_id OR NEW.created_at<>OLD.created_at OR OLD.status IN ('completed','failed') THEN
        RAISE EXCEPTION 'Post-check binding and terminal result are immutable';
      END IF;
      IF NEW.status='running' THEN
        IF NEW.attempts<>OLD.attempts+1 OR NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token OR NEW.lease_expires_at<=clock_timestamp() OR
          NOT ((OLD.status='pending' AND OLD.next_run_at<=clock_timestamp()) OR (OLD.status='running' AND OLD.lease_expires_at<=clock_timestamp())) THEN
          RAISE EXCEPTION 'Invalid post-check claim';
        END IF;
      ELSE
        IF OLD.status='pending' AND NEW.status='failed' AND NEW.error_code='attempt_limit' AND NEW.attempts=OLD.attempts THEN RETURN NEW; END IF;
        IF OLD.status<>'running' OR NEW.attempts<>OLD.attempts OR NEW.status NOT IN ('pending','completed','failed') OR
          (NEW.status='completed' AND OLD.lease_expires_at<=clock_timestamp()) THEN
          RAISE EXCEPTION 'Invalid post-check completion or retry';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_post_check_guard BEFORE INSERT OR UPDATE ON assistant_edit_post_checks FOR EACH ROW EXECUTE FUNCTION edit_post_check_guard();
    """)


def downgrade():
    for table in ["assistant_edit_post_checks","assistant_edit_audit_events","assistant_edit_transactions","assistant_edit_approvals"]:
        op.drop_table(table)
    for name in ["edit_post_check_guard","edit_transaction_erasure_guard","edit_issuance_guard","edit_audit_guard","edit_consumption_guard","edit_transaction_guard","edit_approval_guard"]:
        op.execute("DROP FUNCTION "+name+"()")
