"""Defer paired-job binding checks and freeze terminal solver evidence."""
from alembic import op

revision = "20261130_0036"
down_revision = "20261130_0035"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_proposal_spice_preview_result","assistant_proposal_spice_pairs",type_="check")
    op.drop_constraint("ck_proposal_spice_post_result","assistant_proposal_spice_pairs",type_="check")
    op.create_check_constraint("ck_proposal_spice_preview_result","assistant_proposal_spice_pairs", "(preview_result_json IS NULL AND preview_result_sha256 IS NULL AND preview_result_bytes IS NULL) OR (preview_result_json IS NOT NULL AND preview_result_sha256 ~ '^[0-9a-f]{64}$' AND preview_result_bytes BETWEEN 1 AND 1048576 AND preview_result_bytes = octet_length(preview_result_json))")
    op.create_check_constraint("ck_proposal_spice_post_result","assistant_proposal_spice_pairs", "(post_result_json IS NULL AND post_result_sha256 IS NULL AND post_result_bytes IS NULL) OR (post_result_json IS NOT NULL AND post_result_sha256 ~ '^[0-9a-f]{64}$' AND post_result_bytes BETWEEN 1 AND 1048576 AND post_result_bytes = octet_length(post_result_json))")
    op.execute("DROP TRIGGER assistant_proposal_spice_pair_guard ON assistant_proposal_spice_pairs")
    op.execute("""
    CREATE CONSTRAINT TRIGGER assistant_proposal_spice_pair_guard
      AFTER INSERT OR UPDATE ON assistant_proposal_spice_pairs
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assistant_proposal_spice_pair_guard();

    CREATE FUNCTION analysis_artifact_target_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF ROW(NEW.board_revision_id,NEW.target_revision_id,NEW.proposal_phase,NEW.target_snapshot_sha256,NEW.project_id,NEW.object_key,NEW.sha256,NEW.size_bytes,NEW.uncompressed_bytes) IS DISTINCT FROM
         ROW(OLD.board_revision_id,OLD.target_revision_id,OLD.proposal_phase,OLD.target_snapshot_sha256,OLD.project_id,OLD.object_key,OLD.sha256,OLD.size_bytes,OLD.uncompressed_bytes) THEN
        RAISE EXCEPTION 'Analysis artifact identity and provenance are immutable' USING ERRCODE='23514',CONSTRAINT='ck_analysis_artifact_identity_immutable';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analysis_artifact_target_guard BEFORE UPDATE ON analysis_artifacts FOR EACH ROW EXECUTE FUNCTION analysis_artifact_target_guard();

    CREATE FUNCTION analysis_job_terminal_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.status IN ('completed','failed','cancelled') AND ROW(NEW.status,NEW.cancel_requested,NEW.cache_key,NEW.cache_hit,NEW.artifact_id,NEW.summary,
        NEW.error_code,NEW.compute_milliseconds,NEW.uncertain_seconds,NEW.reserved_seconds,NEW.event_sequence,NEW.finished_at) IS DISTINCT FROM
        ROW(OLD.status,OLD.cancel_requested,OLD.cache_key,OLD.cache_hit,OLD.artifact_id,OLD.summary,OLD.error_code,OLD.compute_milliseconds,
        OLD.uncertain_seconds,OLD.reserved_seconds,OLD.event_sequence,OLD.finished_at) THEN
        RAISE EXCEPTION 'Terminal analysis result is immutable' USING ERRCODE='23514',CONSTRAINT='ck_analysis_job_terminal_immutable';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analysis_job_terminal_immutable BEFORE UPDATE ON analysis_jobs FOR EACH ROW EXECUTE FUNCTION analysis_job_terminal_immutable();
    """)


def downgrade():
    op.execute("DROP TRIGGER analysis_job_terminal_immutable ON analysis_jobs")
    op.execute("DROP FUNCTION analysis_job_terminal_immutable()")
    op.execute("DROP TRIGGER analysis_artifact_target_guard ON analysis_artifacts")
    op.execute("DROP FUNCTION analysis_artifact_target_guard()")
    op.execute("DROP TRIGGER assistant_proposal_spice_pair_guard ON assistant_proposal_spice_pairs")
    op.execute("CREATE TRIGGER assistant_proposal_spice_pair_guard BEFORE INSERT OR UPDATE ON assistant_proposal_spice_pairs FOR EACH ROW EXECUTE FUNCTION assistant_proposal_spice_pair_guard()")
    op.drop_constraint("ck_proposal_spice_post_result","assistant_proposal_spice_pairs",type_="check")
    op.drop_constraint("ck_proposal_spice_preview_result","assistant_proposal_spice_pairs",type_="check")
    op.create_check_constraint("ck_proposal_spice_preview_result","assistant_proposal_spice_pairs", "(preview_result_json IS NULL AND preview_result_sha256 IS NULL AND preview_result_bytes IS NULL) OR (preview_result_json IS NOT NULL AND preview_result_sha256 ~ '^[0-9a-f]{64}$' AND preview_result_bytes = octet_length(preview_result_json))")
    op.create_check_constraint("ck_proposal_spice_post_result","assistant_proposal_spice_pairs", "(post_result_json IS NULL AND post_result_sha256 IS NULL AND post_result_bytes IS NULL) OR (post_result_json IS NOT NULL AND post_result_sha256 ~ '^[0-9a-f]{64}$' AND post_result_bytes = octet_length(post_result_json))")
