"""Allow terminal settlement to release proposal job reservations."""
from alembic import op

revision = "20261130_0039"
down_revision = "20261130_0038"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION analysis_job_proposal_spice_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE p assistant_proposal_spice_pairs; tx assistant_edit_transactions;
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.board_revision_id,NEW.target_revision_id,NEW.proposal_pair_id,NEW.proposal_phase,NEW.target_snapshot_sha256,
          NEW.scenario_id,NEW.project_id,NEW.owner_user_id,NEW.client_request_id,NEW.request_hash,NEW.input_sha256,NEW.request,NEW.limits,NEW.quota_day) IS DISTINCT FROM
          ROW(OLD.board_revision_id,OLD.target_revision_id,OLD.proposal_pair_id,OLD.proposal_phase,OLD.target_snapshot_sha256,
          OLD.scenario_id,OLD.project_id,OLD.owner_user_id,OLD.client_request_id,OLD.request_hash,OLD.input_sha256,OLD.request,OLD.limits,OLD.quota_day) THEN
          RAISE EXCEPTION 'Analysis job identity and inputs are immutable' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_identity_immutable';
        END IF;
      END IF;
      IF NEW.proposal_pair_id IS NULL THEN RETURN NEW; END IF;
      SELECT * INTO p FROM assistant_proposal_spice_pairs WHERE pair_id=NEW.proposal_pair_id;
      IF p.pair_id IS NULL OR NEW.owner_user_id IS DISTINCT FROM p.owner_user_id OR NEW.project_id IS DISTINCT FROM p.project_id OR
        NEW.board_revision_id IS DISTINCT FROM p.base_revision_id OR NEW.scenario_id IS DISTINCT FROM p.scenario_id OR
        (NEW.proposal_phase='baseline' AND (NEW.target_snapshot_sha256 IS DISTINCT FROM p.base_sha256 OR NEW.target_revision_id IS DISTINCT FROM p.base_revision_id)) OR
        (NEW.proposal_phase='proposed' AND (NEW.target_snapshot_sha256 IS DISTINCT FROM p.preview_sha256 OR NEW.target_revision_id IS NOT NULL)) THEN
        RAISE EXCEPTION 'Proposal SPICE job identity differs from its pair' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_proposal_binding';
      END IF;
      IF NEW.proposal_phase='post_commit' THEN
        SELECT * INTO tx FROM assistant_edit_transactions WHERE proposal_id=p.proposal_id;
        IF tx.transaction_id IS NULL OR NEW.target_revision_id IS DISTINCT FROM tx.committed_revision_id OR
          NEW.target_snapshot_sha256 IS DISTINCT FROM tx.committed_sha256 OR
          NOT EXISTS (SELECT 1 FROM assistant_edit_approvals a WHERE a.approval_id=tx.approval_id AND a.spice_acknowledgements @> jsonb_build_array(p.preview_result_sha256)) THEN
          RAISE EXCEPTION 'Post-commit SPICE requires an approved comparison and actual transaction revision' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_post_commit_binding';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    """)


def downgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION analysis_job_proposal_spice_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
    """)
