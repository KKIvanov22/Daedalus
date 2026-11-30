"""Keep independent saved-revision solver runs alive after preview erasure."""
from alembic import op

revision = "20261130_0038"
down_revision = "20261130_0037"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION cancel_erased_proposal_spice_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE j analysis_jobs; next_seq bigint; charge bigint;
    BEGIN
      IF OLD.payload_json IS NULL OR NEW.payload_json IS NOT NULL THEN RETURN NEW; END IF;
      FOR j IN SELECT aj.* FROM analysis_jobs aj JOIN assistant_proposal_spice_pairs pair ON pair.pair_id=aj.proposal_pair_id
        WHERE pair.proposal_id=NEW.proposal_id AND aj.proposal_phase IN ('baseline','proposed') AND aj.status IN ('pending','running')
        ORDER BY aj.job_id FOR UPDATE OF aj LOOP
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
    """)


def downgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION cancel_erased_proposal_spice_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE j analysis_jobs; next_seq bigint; charge bigint;
    BEGIN
      IF OLD.payload_json IS NULL OR NEW.payload_json IS NOT NULL THEN RETURN NEW; END IF;
      FOR j IN SELECT aj.* FROM analysis_jobs aj JOIN assistant_proposal_spice_pairs pair ON pair.pair_id=aj.proposal_pair_id
        WHERE pair.proposal_id=NEW.proposal_id AND aj.status IN ('pending','running') ORDER BY aj.job_id FOR UPDATE OF aj LOOP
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
    """)
