"""Durable proposal-bound SPICE comparisons and exact target provenance."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261130_0035"
down_revision = "20261126_0034"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "assistant_proposal_spice_pairs",
        sa.Column("pair_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("proposal_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_edit_proposals.proposal_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
        sa.Column("board_id", pg.UUID(as_uuid=True), sa.ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False),
        sa.Column("base_revision_id", pg.UUID(as_uuid=True), sa.ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False),
        sa.Column("scenario_id", pg.UUID(as_uuid=True), sa.ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("base_sha256", sa.String(64), nullable=False),
        sa.Column("preview_sha256", sa.String(64), nullable=False),
        sa.Column("scenario_sha256", sa.String(64), nullable=False),
        sa.Column("run", pg.JSONB(), nullable=False),
        sa.Column("baseline_job_id", pg.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("proposed_job_id", pg.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("post_commit_job_id", pg.UUID(as_uuid=True), nullable=True, unique=True),
        sa.Column("preview_result_json", sa.Text(), nullable=True),
        sa.Column("preview_result_sha256", sa.String(64), nullable=True),
        sa.Column("preview_result_bytes", sa.Integer(), nullable=True),
        sa.Column("post_result_json", sa.Text(), nullable=True),
        sa.Column("post_result_sha256", sa.String(64), nullable=True),
        sa.Column("post_result_bytes", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("owner_user_id", "client_request_id", name="uq_proposal_spice_request"),
        sa.CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$' AND payload_sha256 ~ '^[0-9a-f]{64}$' AND base_sha256 ~ '^[0-9a-f]{64}$' AND preview_sha256 ~ '^[0-9a-f]{64}$' AND scenario_sha256 ~ '^[0-9a-f]{64}$'", name="ck_proposal_spice_hashes"),
        sa.CheckConstraint("(preview_result_json IS NULL AND preview_result_sha256 IS NULL AND preview_result_bytes IS NULL) OR (preview_result_json IS NOT NULL AND preview_result_sha256 ~ '^[0-9a-f]{64}$' AND preview_result_bytes = octet_length(preview_result_json))", name="ck_proposal_spice_preview_result"),
        sa.CheckConstraint("(post_result_json IS NULL AND post_result_sha256 IS NULL AND post_result_bytes IS NULL) OR (post_result_json IS NOT NULL AND post_result_sha256 ~ '^[0-9a-f]{64}$' AND post_result_bytes = octet_length(post_result_json))", name="ck_proposal_spice_post_result"),
    )
    op.create_index("ix_proposal_spice_proposal", "assistant_proposal_spice_pairs", ["proposal_id", "created_at", "pair_id"])

    for table in ("analysis_jobs", "analysis_artifacts"):
        op.add_column(table, sa.Column("target_revision_id", pg.UUID(as_uuid=True), nullable=True))
        op.create_foreign_key(f"fk_{table}_target_revision", table, "pcb_board_revisions", ["target_revision_id"], ["revision_id"], ondelete="CASCADE")
        op.add_column(table, sa.Column("proposal_phase", sa.String(16), nullable=True))
        op.add_column(table, sa.Column("target_snapshot_sha256", sa.String(64), nullable=True))
        op.create_index(f"ix_{table}_target_revision_id", table, ["target_revision_id"])
    op.add_column("analysis_jobs", sa.Column("proposal_pair_id", pg.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_analysis_jobs_proposal_pair", "analysis_jobs", "assistant_proposal_spice_pairs", ["proposal_pair_id"], ["pair_id"], ondelete="CASCADE")
    op.create_index("ix_analysis_jobs_proposal_pair_id", "analysis_jobs", ["proposal_pair_id"])

    op.create_check_constraint("ck_analysis_job_proposal_target", "analysis_jobs", "(proposal_pair_id IS NULL AND proposal_phase IS NULL AND target_snapshot_sha256 IS NULL AND target_revision_id IS NULL) OR (proposal_pair_id IS NOT NULL AND proposal_phase IN ('baseline','proposed','post_commit') AND target_snapshot_sha256 ~ '^[0-9a-f]{64}$' AND ((proposal_phase='baseline' AND target_revision_id=board_revision_id) OR (proposal_phase='proposed' AND target_revision_id IS NULL) OR (proposal_phase='post_commit' AND target_revision_id IS NOT NULL)))")
    op.create_check_constraint("ck_analysis_artifact_proposal_target", "analysis_artifacts", "(proposal_phase IS NULL AND target_snapshot_sha256 IS NULL AND target_revision_id IS NULL) OR (proposal_phase IN ('baseline','proposed','post_commit') AND target_snapshot_sha256 ~ '^[0-9a-f]{64}$' AND ((proposal_phase='baseline' AND target_revision_id=board_revision_id) OR (proposal_phase='proposed' AND target_revision_id IS NULL) OR (proposal_phase='post_commit' AND target_revision_id IS NOT NULL)))")

    op.execute("""
    CREATE FUNCTION assistant_proposal_spice_pair_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE p assistant_edit_proposals; b analysis_jobs; q analysis_jobs; post analysis_jobs; tx assistant_edit_transactions;
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.pair_id,NEW.proposal_id,NEW.owner_user_id,NEW.project_id,NEW.board_id,NEW.base_revision_id,NEW.scenario_id,
          NEW.client_request_id,NEW.request_sha256,NEW.payload_sha256,NEW.base_sha256,NEW.preview_sha256,NEW.scenario_sha256,NEW.run,
          NEW.baseline_job_id,NEW.proposed_job_id,NEW.created_at) IS DISTINCT FROM
          ROW(OLD.pair_id,OLD.proposal_id,OLD.owner_user_id,OLD.project_id,OLD.board_id,OLD.base_revision_id,OLD.scenario_id,
          OLD.client_request_id,OLD.request_sha256,OLD.payload_sha256,OLD.base_sha256,OLD.preview_sha256,OLD.scenario_sha256,OLD.run,
          OLD.baseline_job_id,OLD.proposed_job_id,OLD.created_at) THEN
          RAISE EXCEPTION 'Proposal SPICE pair request is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_immutable';
        END IF;
        IF OLD.preview_result_json IS NOT NULL AND ROW(NEW.preview_result_json,NEW.preview_result_sha256,NEW.preview_result_bytes) IS DISTINCT FROM ROW(OLD.preview_result_json,OLD.preview_result_sha256,OLD.preview_result_bytes) THEN
          RAISE EXCEPTION 'Proposal SPICE comparison is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_preview_immutable';
        END IF;
        IF OLD.post_result_json IS NOT NULL AND ROW(NEW.post_result_json,NEW.post_result_sha256,NEW.post_result_bytes) IS DISTINCT FROM ROW(OLD.post_result_json,OLD.post_result_sha256,OLD.post_result_bytes) THEN
          RAISE EXCEPTION 'Post-commit SPICE result is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_immutable';
        END IF;
        IF OLD.post_commit_job_id IS NOT NULL AND NEW.post_commit_job_id IS DISTINCT FROM OLD.post_commit_job_id THEN
          RAISE EXCEPTION 'Post-commit SPICE job identity is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_job_immutable';
        END IF;
      END IF;
      SELECT * INTO p FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id;
      SELECT * INTO b FROM analysis_jobs WHERE job_id=NEW.baseline_job_id;
      SELECT * INTO q FROM analysis_jobs WHERE job_id=NEW.proposed_job_id;
      IF p.proposal_id IS NULL OR p.owner_user_id<>NEW.owner_user_id OR p.project_id<>NEW.project_id OR p.board_id<>NEW.board_id OR
        p.base_revision_id<>NEW.base_revision_id OR p.payload_sha256<>NEW.payload_sha256 OR p.base_sha256<>NEW.base_sha256 OR p.preview_sha256<>NEW.preview_sha256 OR p.payload_json IS NULL OR
        b.job_id IS NULL OR q.job_id IS NULL OR b.proposal_pair_id<>NEW.pair_id OR q.proposal_pair_id<>NEW.pair_id OR
        b.proposal_phase<>'baseline' OR q.proposal_phase<>'proposed' OR b.owner_user_id<>NEW.owner_user_id OR q.owner_user_id<>NEW.owner_user_id OR
        b.project_id<>NEW.project_id OR q.project_id<>NEW.project_id OR b.board_revision_id<>NEW.base_revision_id OR q.board_revision_id<>NEW.base_revision_id OR
        b.scenario_id<>NEW.scenario_id OR q.scenario_id<>NEW.scenario_id OR b.request->'run'<>NEW.run OR q.request->'run'<>NEW.run OR
        b.target_snapshot_sha256<>NEW.base_sha256 OR q.target_snapshot_sha256<>NEW.preview_sha256 OR b.target_revision_id<>NEW.base_revision_id OR q.target_revision_id IS NOT NULL THEN
        RAISE EXCEPTION 'Proposal SPICE jobs do not match the immutable comparison request' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_jobs';
      END IF;
      IF NEW.preview_result_json IS NOT NULL THEN
        IF b.status IN ('pending','running') OR q.status IN ('pending','running') OR
          NEW.preview_result_sha256<>encode(pg_catalog.sha256(convert_to(NEW.preview_result_json,'UTF8')),'hex') OR
          NEW.preview_result_json::jsonb->>'pair_id'<>NEW.pair_id::text OR
          NEW.preview_result_json::jsonb#>>'{baseline,job_id}'<>b.job_id::text OR
          NEW.preview_result_json::jsonb#>>'{baseline,status}'<>b.status OR
          NEW.preview_result_json::jsonb#>>'{baseline,input_sha256}'<>b.input_sha256 OR
          NEW.preview_result_json::jsonb#>>'{proposed,job_id}'<>q.job_id::text OR
          NEW.preview_result_json::jsonb#>>'{proposed,status}'<>q.status OR
          NEW.preview_result_json::jsonb#>>'{proposed,input_sha256}'<>q.input_sha256 THEN
          RAISE EXCEPTION 'Proposal SPICE result does not bind the completed solver jobs' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_result_binding';
        END IF;
      END IF;
      IF NEW.post_commit_job_id IS NOT NULL THEN
        SELECT * INTO post FROM analysis_jobs WHERE job_id=NEW.post_commit_job_id;
        SELECT * INTO tx FROM assistant_edit_transactions WHERE proposal_id=NEW.proposal_id;
        IF post.job_id IS NULL OR tx.transaction_id IS NULL OR post.proposal_pair_id<>NEW.pair_id OR post.proposal_phase<>'post_commit' OR
          post.owner_user_id<>NEW.owner_user_id OR post.board_revision_id<>NEW.base_revision_id OR post.target_revision_id<>tx.committed_revision_id OR
          post.target_snapshot_sha256<>tx.committed_sha256 OR post.scenario_id<>NEW.scenario_id OR post.request->'run'<>NEW.run THEN
          RAISE EXCEPTION 'Post-commit SPICE job is not bound to the actual committed revision' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_job';
        END IF;
      END IF;
      IF NEW.post_result_json IS NOT NULL THEN
        IF NEW.post_commit_job_id IS NULL OR post.status IN ('pending','running') OR
          NEW.post_result_sha256<>encode(pg_catalog.sha256(convert_to(NEW.post_result_json,'UTF8')),'hex') OR
          NEW.post_result_json::jsonb->>'pair_id'<>NEW.pair_id::text OR
          NEW.post_result_json::jsonb#>>'{result,job_id}'<>post.job_id::text OR
          NEW.post_result_json::jsonb#>>'{result,status}'<>post.status OR
          NEW.post_result_json::jsonb#>>'{result,input_sha256}'<>post.input_sha256 THEN
          RAISE EXCEPTION 'Post-commit SPICE evidence does not bind the saved-revision solver job' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_result_binding';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER assistant_proposal_spice_pair_guard BEFORE INSERT OR UPDATE ON assistant_proposal_spice_pairs FOR EACH ROW EXECUTE FUNCTION assistant_proposal_spice_pair_guard();

    CREATE FUNCTION analysis_job_proposal_spice_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE p assistant_proposal_spice_pairs; tx assistant_edit_transactions;
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.board_revision_id,NEW.target_revision_id,NEW.proposal_pair_id,NEW.proposal_phase,NEW.target_snapshot_sha256,
          NEW.scenario_id,NEW.project_id,NEW.owner_user_id,NEW.client_request_id,NEW.request_hash,NEW.input_sha256,NEW.request,NEW.limits,NEW.quota_day,NEW.reserved_seconds) IS DISTINCT FROM
          ROW(OLD.board_revision_id,OLD.target_revision_id,OLD.proposal_pair_id,OLD.proposal_phase,OLD.target_snapshot_sha256,
          OLD.scenario_id,OLD.project_id,OLD.owner_user_id,OLD.client_request_id,OLD.request_hash,OLD.input_sha256,OLD.request,OLD.limits,OLD.quota_day,OLD.reserved_seconds) THEN
          RAISE EXCEPTION 'Analysis job identity and inputs are immutable' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_identity_immutable';
        END IF;
      END IF;
      IF NEW.proposal_pair_id IS NULL THEN RETURN NEW; END IF;
      SELECT * INTO p FROM assistant_proposal_spice_pairs WHERE pair_id=NEW.proposal_pair_id;
      IF p.pair_id IS NULL OR NEW.owner_user_id<>p.owner_user_id OR NEW.project_id<>p.project_id OR NEW.board_revision_id<>p.base_revision_id OR NEW.scenario_id<>p.scenario_id OR
        (NEW.proposal_phase='baseline' AND (NEW.target_snapshot_sha256<>p.base_sha256 OR NEW.target_revision_id<>p.base_revision_id)) OR
        (NEW.proposal_phase='proposed' AND (NEW.target_snapshot_sha256<>p.preview_sha256 OR NEW.target_revision_id IS NOT NULL)) THEN
        RAISE EXCEPTION 'Proposal SPICE job identity differs from its pair' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_proposal_binding';
      END IF;
      IF NEW.proposal_phase='post_commit' THEN
        SELECT * INTO tx FROM assistant_edit_transactions WHERE proposal_id=p.proposal_id;
        IF tx.transaction_id IS NULL OR NEW.target_revision_id<>tx.committed_revision_id OR NEW.target_snapshot_sha256<>tx.committed_sha256 OR
          NOT EXISTS (SELECT 1 FROM assistant_edit_approvals a WHERE a.approval_id=tx.approval_id AND a.spice_acknowledgements @> jsonb_build_array(p.preview_result_sha256)) THEN
          RAISE EXCEPTION 'Post-commit SPICE requires an approved comparison and actual transaction revision' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_post_commit_binding';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analysis_job_proposal_spice_guard BEFORE INSERT OR UPDATE ON analysis_jobs FOR EACH ROW EXECUTE FUNCTION analysis_job_proposal_spice_guard();

    CREATE FUNCTION cancel_erased_proposal_spice_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE j analysis_jobs; next_seq bigint; charge bigint;
    BEGIN
      IF OLD.payload_json IS NULL OR NEW.payload_json IS NOT NULL THEN RETURN NEW; END IF;
      FOR j IN SELECT aj.* FROM analysis_jobs aj JOIN assistant_proposal_spice_pairs pair ON pair.pair_id=aj.proposal_pair_id WHERE pair.proposal_id=NEW.proposal_id AND aj.status IN ('pending','running') ORDER BY aj.job_id FOR UPDATE OF aj LOOP
        IF j.status='pending' THEN
          charge:=LEAST(j.reserved_seconds,CEIL(j.compute_milliseconds/1000.0)::bigint+j.uncertain_seconds);
          UPDATE analysis_daily_usage SET reserved_seconds=reserved_seconds-j.reserved_seconds,used_seconds=used_seconds+charge WHERE scope='project' AND scope_id=j.project_id AND day=j.quota_day;
          UPDATE analysis_daily_usage SET reserved_seconds=reserved_seconds-j.reserved_seconds,used_seconds=used_seconds+charge WHERE scope='user' AND scope_id=j.owner_user_id AND day=j.quota_day;
          UPDATE analysis_jobs SET cancel_requested=true,status='cancelled',error_code='proposal_unavailable',finished_at=clock_timestamp(),reserved_seconds=0,event_sequence=event_sequence+2 WHERE job_id=j.job_id RETURNING event_sequence-1 INTO next_seq;
          INSERT INTO analysis_events(job_id,sequence,event_type,payload) VALUES (j.job_id,next_seq,'cancel_requested','{"reason":"proposal_unavailable"}'::jsonb),(j.job_id,next_seq+1,'cancelled','{"error_code":"proposal_unavailable"}'::jsonb);
        ELSIF NOT j.cancel_requested THEN
          UPDATE analysis_jobs SET cancel_requested=true,event_sequence=event_sequence+1 WHERE job_id=j.job_id RETURNING event_sequence INTO next_seq;
          INSERT INTO analysis_events(job_id,sequence,event_type,payload) VALUES (j.job_id,next_seq,'cancel_requested','{"reason":"proposal_unavailable"}'::jsonb);
        END IF;
      END LOOP;
      RETURN NEW;
    END $$;
    CREATE TRIGGER proposal_spice_source_erasure AFTER UPDATE OF payload_json ON assistant_edit_proposals FOR EACH ROW EXECUTE FUNCTION cancel_erased_proposal_spice_jobs();

    CREATE OR REPLACE FUNCTION edit_analysis_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE artifact jsonb; expected jsonb; expected_spice jsonb;
    BEGIN
      SELECT payload_json::jsonb INTO artifact FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id;
      SELECT COALESCE(jsonb_agg(value->'evidence_sha256' ORDER BY ordinality),'[]'::jsonb) INTO expected
        FROM jsonb_array_elements(COALESCE(artifact#>'{checks,bound_analyses}','[]'::jsonb)) WITH ORDINALITY;
      IF NEW.analysis_acknowledgements IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Approval must acknowledge every exact requested calculation' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_acknowledgements';
      END IF;
      IF EXISTS (SELECT 1 FROM assistant_proposal_spice_pairs WHERE proposal_id=NEW.proposal_id AND preview_result_sha256 IS NULL) THEN
        RAISE EXCEPTION 'Requested proposal SPICE comparisons must finish before approval' USING ERRCODE='23514',CONSTRAINT='ck_edit_spice_comparisons_pending';
      END IF;
      SELECT COALESCE(jsonb_agg(preview_result_sha256 ORDER BY created_at,pair_id),'[]'::jsonb) INTO expected_spice
        FROM assistant_proposal_spice_pairs WHERE proposal_id=NEW.proposal_id;
      IF NEW.spice_acknowledgements IS DISTINCT FROM expected_spice THEN
        RAISE EXCEPTION 'Approval must acknowledge every exact completed proposal SPICE comparison' USING ERRCODE='23514',CONSTRAINT='ck_edit_spice_acknowledgements';
      END IF;
      RETURN NEW;
    END $$;
    CREATE OR REPLACE FUNCTION edit_analysis_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE expected jsonb; expected_spice jsonb;
    BEGIN
      SELECT analysis_acknowledgements,spice_acknowledgements INTO expected,expected_spice FROM assistant_edit_approvals WHERE approval_id=NEW.approval_id;
      IF COALESCE(NEW.audit_json::jsonb->'analysis_acknowledgements','[]'::jsonb) IS DISTINCT FROM expected OR
         COALESCE(NEW.audit_json::jsonb->'spice_acknowledgements','[]'::jsonb) IS DISTINCT FROM expected_spice THEN
        RAISE EXCEPTION 'Transaction audit must retain approved calculation acknowledgements' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_audit';
      END IF;
      RETURN NEW;
    END $$;
    """)
    op.add_column("assistant_edit_approvals", sa.Column("spice_acknowledgements", pg.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint("ck_edit_approval_spice_acknowledgements", "assistant_edit_approvals", "jsonb_typeof(spice_acknowledgements)='array' AND jsonb_array_length(spice_acknowledgements)<=8")


def downgrade():
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM assistant_proposal_spice_pairs) OR EXISTS (SELECT 1 FROM assistant_edit_approvals WHERE spice_acknowledgements<>'[]'::jsonb) THEN
        RAISE EXCEPTION 'Retained proposal SPICE evidence prevents downgrade';
      END IF;
    END $$;""")
    op.execute("CREATE OR REPLACE FUNCTION edit_analysis_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE artifact jsonb; expected jsonb; BEGIN SELECT payload_json::jsonb INTO artifact FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id; SELECT COALESCE(jsonb_agg(value->'evidence_sha256' ORDER BY ordinality),'[]'::jsonb) INTO expected FROM jsonb_array_elements(COALESCE(artifact#>'{checks,bound_analyses}','[]'::jsonb)) WITH ORDINALITY; IF NEW.analysis_acknowledgements IS DISTINCT FROM expected THEN RAISE EXCEPTION 'Approval must acknowledge every exact requested analysis' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_acknowledgements'; END IF; RETURN NEW; END $$")
    op.execute("CREATE OR REPLACE FUNCTION edit_analysis_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE expected jsonb; BEGIN SELECT analysis_acknowledgements INTO expected FROM assistant_edit_approvals WHERE approval_id=NEW.approval_id; IF COALESCE(NEW.audit_json::jsonb->'analysis_acknowledgements','[]'::jsonb) IS DISTINCT FROM expected THEN RAISE EXCEPTION 'Transaction audit must retain its approved analysis acknowledgements' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_audit'; END IF; RETURN NEW; END $$")
    op.drop_constraint("ck_edit_approval_spice_acknowledgements", "assistant_edit_approvals", type_="check")
    op.drop_column("assistant_edit_approvals", "spice_acknowledgements")
    op.execute("DROP TRIGGER proposal_spice_source_erasure ON assistant_edit_proposals")
    op.execute("DROP FUNCTION cancel_erased_proposal_spice_jobs()")
    op.execute("DROP TRIGGER analysis_job_proposal_spice_guard ON analysis_jobs")
    op.execute("DROP FUNCTION analysis_job_proposal_spice_guard()")
    op.execute("DROP TRIGGER assistant_proposal_spice_pair_guard ON assistant_proposal_spice_pairs")
    op.execute("DROP FUNCTION assistant_proposal_spice_pair_guard()")
    op.drop_constraint("ck_analysis_artifact_proposal_target", "analysis_artifacts", type_="check")
    op.drop_constraint("ck_analysis_job_proposal_target", "analysis_jobs", type_="check")
    for table in ("analysis_artifacts", "analysis_jobs"):
        op.drop_index(f"ix_{table}_target_revision_id", table_name=table)
        op.drop_column(table, "target_snapshot_sha256")
        op.drop_column(table, "proposal_phase")
        op.drop_constraint(f"fk_{table}_target_revision", table, type_="foreignkey")
        op.drop_column(table, "target_revision_id")
    op.drop_index("ix_analysis_jobs_proposal_pair_id", table_name="analysis_jobs")
    op.drop_constraint("fk_analysis_jobs_proposal_pair", "analysis_jobs", type_="foreignkey")
    op.drop_column("analysis_jobs", "proposal_pair_id")
    op.drop_index("ix_proposal_spice_proposal", table_name="assistant_proposal_spice_pairs")
    op.drop_table("assistant_proposal_spice_pairs")
