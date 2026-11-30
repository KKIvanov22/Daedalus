"""Bind proposal SPICE evidence to saved scenario, jobs and transaction audit."""
from alembic import op

revision = "20261130_0037"
down_revision = "20261130_0036"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE FUNCTION assistant_scenario_inputs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF ROW(NEW.scenario_id,NEW.board_revision_id,NEW.owner_user_id,NEW.input_sha256,NEW.inputs,NEW.created_at)  IS DISTINCT FROM
         ROW(OLD.scenario_id,OLD.board_revision_id,OLD.owner_user_id,OLD.input_sha256,OLD.inputs,OLD.created_at) THEN
        RAISE EXCEPTION 'Saved scenario identity and inputs are immutable' USING ERRCODE='23514',CONSTRAINT='ck_assistant_scenario_immutable';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER assistant_scenario_inputs_immutable BEFORE UPDATE ON assistant_scenarios
      FOR EACH ROW EXECUTE FUNCTION assistant_scenario_inputs_immutable();

    CREATE OR REPLACE FUNCTION assistant_proposal_spice_pair_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE p assistant_edit_proposals; b analysis_jobs; q analysis_jobs; post analysis_jobs; tx assistant_edit_transactions; s assistant_scenarios;
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.pair_id,NEW.proposal_id,NEW.owner_user_id,NEW.project_id,NEW.board_id,NEW.base_revision_id,NEW.scenario_id,
          NEW.client_request_id,NEW.request_sha256,NEW.payload_sha256,NEW.base_sha256,NEW.preview_sha256,NEW.scenario_sha256,NEW.run,
          NEW.baseline_job_id,NEW.proposed_job_id,NEW.created_at)  IS DISTINCT FROM
          ROW(OLD.pair_id,OLD.proposal_id,OLD.owner_user_id,OLD.project_id,OLD.board_id,OLD.base_revision_id,OLD.scenario_id,
          OLD.client_request_id,OLD.request_sha256,OLD.payload_sha256,OLD.base_sha256,OLD.preview_sha256,OLD.scenario_sha256,OLD.run,
          OLD.baseline_job_id,OLD.proposed_job_id,OLD.created_at) THEN
          RAISE EXCEPTION 'Proposal SPICE pair request is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_immutable';
        END IF;
        IF OLD.preview_result_json IS NOT NULL AND ROW(NEW.preview_result_json,NEW.preview_result_sha256,NEW.preview_result_bytes)  IS DISTINCT FROM  ROW(OLD.preview_result_json,OLD.preview_result_sha256,OLD.preview_result_bytes) THEN
          RAISE EXCEPTION 'Proposal SPICE comparison is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_preview_immutable';
        END IF;
        IF OLD.post_result_json IS NOT NULL AND ROW(NEW.post_result_json,NEW.post_result_sha256,NEW.post_result_bytes)  IS DISTINCT FROM  ROW(OLD.post_result_json,OLD.post_result_sha256,OLD.post_result_bytes) THEN
          RAISE EXCEPTION 'Post-commit SPICE result is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_immutable';
        END IF;
        IF OLD.post_commit_job_id IS NOT NULL AND NEW.post_commit_job_id  IS DISTINCT FROM  OLD.post_commit_job_id THEN
          RAISE EXCEPTION 'Post-commit SPICE job identity is immutable' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_job_immutable';
        END IF;
      END IF;
      SELECT * INTO p FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id;
      SELECT * INTO s FROM assistant_scenarios WHERE scenario_id=NEW.scenario_id;
      SELECT * INTO b FROM analysis_jobs WHERE job_id=NEW.baseline_job_id;
      SELECT * INTO q FROM analysis_jobs WHERE job_id=NEW.proposed_job_id;
      IF p.proposal_id IS NULL OR p.owner_user_id IS DISTINCT FROM NEW.owner_user_id OR p.project_id IS DISTINCT FROM NEW.project_id OR p.board_id IS DISTINCT FROM NEW.board_id OR
        p.base_revision_id IS DISTINCT FROM NEW.base_revision_id OR p.payload_sha256 IS DISTINCT FROM NEW.payload_sha256 OR p.base_sha256 IS DISTINCT FROM NEW.base_sha256 OR p.preview_sha256 IS DISTINCT FROM NEW.preview_sha256 OR p.payload_json IS NULL OR
        s.scenario_id IS NULL OR s.owner_user_id IS DISTINCT FROM NEW.owner_user_id OR s.board_revision_id IS DISTINCT FROM NEW.base_revision_id OR s.input_sha256 IS DISTINCT FROM NEW.scenario_sha256 OR
        b.job_id IS NULL OR q.job_id IS NULL OR b.proposal_pair_id IS DISTINCT FROM NEW.pair_id OR q.proposal_pair_id IS DISTINCT FROM NEW.pair_id OR
        b.proposal_phase IS DISTINCT FROM 'baseline' OR q.proposal_phase IS DISTINCT FROM 'proposed' OR b.owner_user_id IS DISTINCT FROM NEW.owner_user_id OR q.owner_user_id IS DISTINCT FROM NEW.owner_user_id OR
        b.project_id IS DISTINCT FROM NEW.project_id OR q.project_id IS DISTINCT FROM NEW.project_id OR b.board_revision_id IS DISTINCT FROM NEW.base_revision_id OR q.board_revision_id IS DISTINCT FROM NEW.base_revision_id OR
        b.scenario_id IS DISTINCT FROM NEW.scenario_id OR q.scenario_id IS DISTINCT FROM NEW.scenario_id OR b.request->'run' IS DISTINCT FROM NEW.run OR q.request->'run' IS DISTINCT FROM NEW.run OR
        b.target_snapshot_sha256 IS DISTINCT FROM NEW.base_sha256 OR q.target_snapshot_sha256 IS DISTINCT FROM NEW.preview_sha256 OR b.target_revision_id IS DISTINCT FROM NEW.base_revision_id OR q.target_revision_id IS NOT NULL THEN
        RAISE EXCEPTION 'Proposal SPICE jobs or scenario do not match the immutable comparison request' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_jobs';
      END IF;
      IF NEW.preview_result_json IS NOT NULL THEN
        IF b.status IN ('pending','running') OR q.status IN ('pending','running') OR
          NEW.preview_result_sha256 IS DISTINCT FROM encode(pg_catalog.sha256(convert_to(NEW.preview_result_json,'UTF8')),'hex') OR
          NEW.preview_result_json::jsonb->>'schema' IS DISTINCT FROM 'proposal_spice_comparison/1' OR NEW.preview_result_json::jsonb->>'phase' IS DISTINCT FROM 'preview' OR
          NEW.preview_result_json::jsonb->>'pair_id' IS DISTINCT FROM NEW.pair_id::text OR NEW.preview_result_json::jsonb->>'proposal_id' IS DISTINCT FROM NEW.proposal_id::text OR
          NEW.preview_result_json::jsonb->>'payload_sha256' IS DISTINCT FROM NEW.payload_sha256 OR NEW.preview_result_json::jsonb->>'board_id' IS DISTINCT FROM NEW.board_id::text OR
          NEW.preview_result_json::jsonb->>'base_revision_id' IS DISTINCT FROM NEW.base_revision_id::text OR NEW.preview_result_json::jsonb->>'base_sha256' IS DISTINCT FROM NEW.base_sha256 OR
          NEW.preview_result_json::jsonb->>'preview_sha256' IS DISTINCT FROM NEW.preview_sha256 OR NEW.preview_result_json::jsonb->>'scenario_id' IS DISTINCT FROM NEW.scenario_id::text OR
          NEW.preview_result_json::jsonb->>'scenario_sha256' IS DISTINCT FROM NEW.scenario_sha256 OR NEW.preview_result_json::jsonb->>'scenario_name' IS DISTINCT FROM s.inputs->>'name' OR
          NEW.preview_result_json::jsonb#>'{run}'  IS DISTINCT FROM  NEW.run OR
          NEW.preview_result_json::jsonb#>>'{baseline,job_id}' IS DISTINCT FROM b.job_id::text OR
          NEW.preview_result_json::jsonb#>>'{baseline,phase}' IS DISTINCT FROM b.proposal_phase OR
          NEW.preview_result_json::jsonb#>>'{baseline,status}' IS DISTINCT FROM b.status OR
          NEW.preview_result_json::jsonb#>>'{baseline,error_code}'  IS DISTINCT FROM  b.error_code OR
          NEW.preview_result_json::jsonb#>>'{baseline,input_sha256}' IS DISTINCT FROM b.input_sha256 OR
          NEW.preview_result_json::jsonb#>>'{baseline,target_snapshot_sha256}' IS DISTINCT FROM b.target_snapshot_sha256 OR
          NEW.preview_result_json::jsonb#>>'{baseline,target_revision_id}'  IS DISTINCT FROM  b.target_revision_id::text OR
          NEW.preview_result_json::jsonb#>'{baseline,cache_hit}'  IS DISTINCT FROM  to_jsonb(b.cache_hit) OR
          NEW.preview_result_json::jsonb#>'{baseline,compute_milliseconds}'  IS DISTINCT FROM  to_jsonb(b.compute_milliseconds) OR
          NEW.preview_result_json::jsonb#>'{baseline,usage_uncertain_seconds}'  IS DISTINCT FROM  to_jsonb(b.uncertain_seconds) OR
          NEW.preview_result_json::jsonb#>'{baseline,summary}'  IS DISTINCT FROM  COALESCE(b.summary,'{}'::jsonb) OR
          NEW.preview_result_json::jsonb#>>'{proposed,job_id}' IS DISTINCT FROM q.job_id::text OR
          NEW.preview_result_json::jsonb#>>'{proposed,phase}' IS DISTINCT FROM q.proposal_phase OR
          NEW.preview_result_json::jsonb#>>'{proposed,status}' IS DISTINCT FROM q.status OR
          NEW.preview_result_json::jsonb#>>'{proposed,error_code}'  IS DISTINCT FROM  q.error_code OR
          NEW.preview_result_json::jsonb#>>'{proposed,input_sha256}' IS DISTINCT FROM q.input_sha256 OR
          NEW.preview_result_json::jsonb#>>'{proposed,target_snapshot_sha256}' IS DISTINCT FROM q.target_snapshot_sha256 OR
          NEW.preview_result_json::jsonb#>>'{proposed,target_revision_id}'  IS DISTINCT FROM  q.target_revision_id::text OR
          NEW.preview_result_json::jsonb#>'{proposed,cache_hit}'  IS DISTINCT FROM  to_jsonb(q.cache_hit) OR
          NEW.preview_result_json::jsonb#>'{proposed,compute_milliseconds}'  IS DISTINCT FROM  to_jsonb(q.compute_milliseconds) OR
          NEW.preview_result_json::jsonb#>'{proposed,usage_uncertain_seconds}'  IS DISTINCT FROM  to_jsonb(q.uncertain_seconds) OR
          NEW.preview_result_json::jsonb#>'{proposed,summary}'  IS DISTINCT FROM  COALESCE(q.summary,'{}'::jsonb) THEN
          RAISE EXCEPTION 'Proposal SPICE result does not bind the exact solver jobs and saved scenario' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_result_binding';
        END IF;
      END IF;
      IF NEW.post_commit_job_id IS NOT NULL THEN
        SELECT * INTO post FROM analysis_jobs WHERE job_id=NEW.post_commit_job_id;
        SELECT * INTO tx FROM assistant_edit_transactions WHERE proposal_id=NEW.proposal_id;
        IF post.job_id IS NULL OR tx.transaction_id IS NULL OR post.proposal_pair_id IS DISTINCT FROM NEW.pair_id OR post.proposal_phase IS DISTINCT FROM 'post_commit' OR
          post.owner_user_id IS DISTINCT FROM NEW.owner_user_id OR post.project_id IS DISTINCT FROM NEW.project_id OR post.board_revision_id IS DISTINCT FROM NEW.base_revision_id OR post.target_revision_id IS DISTINCT FROM tx.committed_revision_id OR
          post.target_snapshot_sha256 IS DISTINCT FROM tx.committed_sha256 OR post.scenario_id IS DISTINCT FROM NEW.scenario_id OR post.request->'run' IS DISTINCT FROM NEW.run THEN
          RAISE EXCEPTION 'Post-commit SPICE job is not bound to the actual committed revision' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_job';
        END IF;
      END IF;
      IF NEW.post_result_json IS NOT NULL THEN
        IF NEW.post_commit_job_id IS NULL OR post.status IN ('pending','running') OR
          NEW.post_result_sha256 IS DISTINCT FROM encode(pg_catalog.sha256(convert_to(NEW.post_result_json,'UTF8')),'hex') OR
          NEW.post_result_json::jsonb->>'schema' IS DISTINCT FROM 'proposal_spice_post_commit/1' OR NEW.post_result_json::jsonb->>'phase' IS DISTINCT FROM 'post_commit' OR
          NEW.post_result_json::jsonb->>'pair_id' IS DISTINCT FROM NEW.pair_id::text OR NEW.post_result_json::jsonb->>'proposal_id' IS DISTINCT FROM NEW.proposal_id::text OR
          NEW.post_result_json::jsonb->>'transaction_id' IS DISTINCT FROM tx.transaction_id::text OR NEW.post_result_json::jsonb->>'committed_revision_id' IS DISTINCT FROM tx.committed_revision_id::text OR
          NEW.post_result_json::jsonb->>'committed_sha256' IS DISTINCT FROM tx.committed_sha256 OR NEW.post_result_json::jsonb->>'approved_comparison_sha256' IS DISTINCT FROM NEW.preview_result_sha256 OR
          NEW.post_result_json::jsonb->>'source_scenario_id' IS DISTINCT FROM NEW.scenario_id::text OR NEW.post_result_json::jsonb->>'source_scenario_sha256' IS DISTINCT FROM NEW.scenario_sha256 OR
          NEW.post_result_json::jsonb#>>'{result,job_id}' IS DISTINCT FROM post.job_id::text OR
          NEW.post_result_json::jsonb#>>'{result,phase}' IS DISTINCT FROM post.proposal_phase OR
          NEW.post_result_json::jsonb#>>'{result,status}' IS DISTINCT FROM post.status OR
          NEW.post_result_json::jsonb#>>'{result,error_code}'  IS DISTINCT FROM  post.error_code OR
          NEW.post_result_json::jsonb#>>'{result,input_sha256}' IS DISTINCT FROM post.input_sha256 OR
          NEW.post_result_json::jsonb#>>'{result,target_snapshot_sha256}' IS DISTINCT FROM post.target_snapshot_sha256 OR
          NEW.post_result_json::jsonb#>>'{result,target_revision_id}'  IS DISTINCT FROM  post.target_revision_id::text OR
          NEW.post_result_json::jsonb#>'{result,cache_hit}'  IS DISTINCT FROM  to_jsonb(post.cache_hit) OR
          NEW.post_result_json::jsonb#>'{result,compute_milliseconds}'  IS DISTINCT FROM  to_jsonb(post.compute_milliseconds) OR
          NEW.post_result_json::jsonb#>'{result,usage_uncertain_seconds}'  IS DISTINCT FROM  to_jsonb(post.uncertain_seconds) OR
          NEW.post_result_json::jsonb#>'{result,summary}'  IS DISTINCT FROM  COALESCE(post.summary,'{}'::jsonb) THEN
          RAISE EXCEPTION 'Post-commit SPICE evidence does not bind the exact saved-revision solver job' USING ERRCODE='23514',CONSTRAINT='ck_proposal_spice_post_result_binding';
        END IF;
      END IF;
      RETURN NEW;
    END $$;

    CREATE OR REPLACE FUNCTION edit_analysis_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE expected jsonb; expected_spice jsonb; expected_comparisons jsonb;
    BEGIN
      SELECT analysis_acknowledgements,spice_acknowledgements INTO expected,expected_spice FROM assistant_edit_approvals WHERE approval_id=NEW.approval_id;
      SELECT COALESCE(jsonb_agg(preview_result_json::jsonb ORDER BY created_at,pair_id),'[]'::jsonb) INTO expected_comparisons
        FROM assistant_proposal_spice_pairs WHERE proposal_id=NEW.proposal_id;
      IF COALESCE(NEW.audit_json::jsonb->'analysis_acknowledgements','[]'::jsonb)  IS DISTINCT FROM  expected OR
         COALESCE(NEW.audit_json::jsonb->'spice_acknowledgements','[]'::jsonb)  IS DISTINCT FROM  expected_spice OR
         COALESCE(NEW.audit_json::jsonb->'proposal_spice_comparisons','[]'::jsonb)  IS DISTINCT FROM  expected_comparisons OR
         NEW.audit_json::jsonb->>'payload_sha256'  IS DISTINCT FROM  NEW.payload_sha256 THEN
        RAISE EXCEPTION 'Transaction audit must retain the exact approved calculation and SPICE evidence' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_audit';
      END IF;
      RETURN NEW;
    END $$;
    """)


def downgrade():
    op.execute("DROP TRIGGER assistant_scenario_inputs_immutable ON assistant_scenarios")
    op.execute("DROP FUNCTION assistant_scenario_inputs_immutable()")
