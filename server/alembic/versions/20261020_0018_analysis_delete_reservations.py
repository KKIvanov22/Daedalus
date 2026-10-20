"""Release job reservations atomically when boards/projects cascade-delete.

Revision ID: 20261020_0018
Revises: 20261020_0017
"""
from alembic import op

revision = "20261020_0018"
down_revision = "20261020_0017"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE FUNCTION analysis_release_deleted_reservation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE charged bigint;
    BEGIN
      IF OLD.reserved_seconds > 0 THEN
        charged := LEAST(OLD.reserved_seconds,
          CEIL(OLD.compute_milliseconds / 1000.0)::bigint +
          CASE WHEN OLD.status = 'running' THEN (OLD.limits->>'wall_seconds')::bigint + 2 ELSE 0 END);
        UPDATE analysis_daily_usage
          SET reserved_seconds = reserved_seconds - OLD.reserved_seconds,
              used_seconds = used_seconds + charged
          WHERE scope = 'project' AND scope_id = OLD.project_id AND day = OLD.quota_day;
        UPDATE analysis_daily_usage
          SET reserved_seconds = reserved_seconds - OLD.reserved_seconds,
              used_seconds = used_seconds + charged
          WHERE scope = 'user' AND scope_id = OLD.owner_user_id AND day = OLD.quota_day;
      END IF;
      RETURN OLD;
    END $$;
    CREATE TRIGGER analysis_job_delete_reservation
      BEFORE DELETE ON analysis_jobs
      FOR EACH ROW EXECUTE FUNCTION analysis_release_deleted_reservation();
    """)


def downgrade():
    op.execute("DROP TRIGGER analysis_job_delete_reservation ON analysis_jobs")
    op.execute("DROP FUNCTION analysis_release_deleted_reservation()")
