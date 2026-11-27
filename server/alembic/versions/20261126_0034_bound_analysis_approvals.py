"""Bind explicit requested-analysis acknowledgements into grants and audits."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision="20261126_0034"
down_revision="20261115_0033"
branch_labels=None
depends_on=None


def upgrade():
    op.add_column("assistant_edit_approvals",sa.Column("analysis_acknowledgements",pg.JSONB(),nullable=False,server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint("ck_edit_approval_analysis_acknowledgements","assistant_edit_approvals","jsonb_typeof(analysis_acknowledgements)='array' AND jsonb_array_length(analysis_acknowledgements)<=16")
    op.execute("""
    CREATE FUNCTION edit_analysis_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE artifact jsonb; expected jsonb;
    BEGIN
      SELECT payload_json::jsonb INTO artifact FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id;
      SELECT COALESCE(jsonb_agg(value->'evidence_sha256' ORDER BY ordinality),'[]'::jsonb) INTO expected
        FROM jsonb_array_elements(COALESCE(artifact#>'{checks,bound_analyses}','[]'::jsonb)) WITH ORDINALITY;
      IF NEW.analysis_acknowledgements IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Approval must acknowledge every exact requested analysis' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_acknowledgements';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_analysis_approval BEFORE INSERT ON assistant_edit_approvals FOR EACH ROW EXECUTE FUNCTION edit_analysis_approval_guard();
    CREATE FUNCTION edit_analysis_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE expected jsonb;
    BEGIN
      SELECT analysis_acknowledgements INTO expected FROM assistant_edit_approvals WHERE approval_id=NEW.approval_id;
      IF COALESCE(NEW.audit_json::jsonb->'analysis_acknowledgements','[]'::jsonb) IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Transaction audit must retain its approved analysis acknowledgements' USING ERRCODE='23514',CONSTRAINT='ck_edit_analysis_audit';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_analysis_audit BEFORE INSERT ON assistant_edit_transactions FOR EACH ROW EXECUTE FUNCTION edit_analysis_audit_guard();
    """)


def downgrade():
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM assistant_edit_approvals WHERE analysis_acknowledgements<>'[]'::jsonb) OR
         EXISTS (SELECT 1 FROM assistant_edit_proposals WHERE jsonb_array_length(COALESCE(payload_json::jsonb#>'{checks,bound_analyses}','[]'::jsonb))>0) THEN
        RAISE EXCEPTION 'Retained requested-analysis authority prevents downgrade';
      END IF;
    END $$;""")
    op.execute("DROP TRIGGER edit_analysis_audit ON assistant_edit_transactions")
    op.execute("DROP FUNCTION edit_analysis_audit_guard()")
    op.execute("DROP TRIGGER edit_analysis_approval ON assistant_edit_approvals")
    op.execute("DROP FUNCTION edit_analysis_approval_guard()")
    op.drop_constraint("ck_edit_approval_analysis_acknowledgements","assistant_edit_approvals",type_="check")
    op.drop_column("assistant_edit_approvals","analysis_acknowledgements")
