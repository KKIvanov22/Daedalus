"""Separate unknown-attempt reservations from measured solver duration.

Revision ID: 20261020_0019
Revises: 20261020_0018
"""
from alembic import op
import sqlalchemy as sa

revision = "20261020_0019"
down_revision = "20261020_0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("analysis_jobs", sa.Column("uncertain_seconds", sa.Integer(), server_default="0", nullable=False))
    op.drop_constraint("ck_analysis_job_nonnegative", "analysis_jobs", type_="check")
    op.create_check_constraint("ck_analysis_job_nonnegative", "analysis_jobs", "attempts >= 0 AND reserved_seconds >= 0 AND compute_milliseconds >= 0 AND uncertain_seconds >= 0")
    op.execute("""
    CREATE OR REPLACE FUNCTION analysis_release_deleted_reservation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE charged bigint;
    BEGIN
      IF OLD.reserved_seconds > 0 THEN
        charged := LEAST(OLD.reserved_seconds,
          CEIL(OLD.compute_milliseconds / 1000.0)::bigint + OLD.uncertain_seconds +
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
    """)


def downgrade():
    # Restore the preceding function before removing its referenced column.
    op.execute("""
    CREATE OR REPLACE FUNCTION analysis_release_deleted_reservation() RETURNS trigger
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
    """)
    op.drop_constraint("ck_analysis_job_nonnegative", "analysis_jobs", type_="check")
    op.create_check_constraint("ck_analysis_job_nonnegative", "analysis_jobs", "attempts >= 0 AND reserved_seconds >= 0 AND compute_milliseconds >= 0")
    op.drop_column("analysis_jobs", "uncertain_seconds")
