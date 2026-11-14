"""Protected inverse proposals and immutable transaction lineage."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision="20261114_0032"
down_revision="20261114_0031"
branch_labels=None
depends_on=None


def upgrade():
    for table,prefix in [("assistant_edit_proposals","proposal"),("assistant_edit_transactions","transaction")]:
        op.add_column(table,sa.Column("transaction_kind",sa.String(8),nullable=False,server_default="edit"))
        op.add_column(table,sa.Column("source_transaction_id",pg.UUID(as_uuid=True),nullable=True))
        op.create_foreign_key("fk_edit_"+prefix+"_source",table,"assistant_edit_transactions",["source_transaction_id"],["transaction_id"],ondelete="CASCADE")
        op.create_check_constraint("ck_edit_"+prefix+"_kind",table,"(transaction_kind = 'edit' AND source_transaction_id IS NULL) OR (transaction_kind = 'undo' AND source_transaction_id IS NOT NULL)")
        op.create_index("ix_edit_"+prefix+"_source",table,["source_transaction_id"])
    op.execute("""
    CREATE FUNCTION edit_lineage_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE body jsonb;
    BEGIN
      IF TG_TABLE_NAME='assistant_edit_proposals' THEN
        body=NEW.payload_json::jsonb;
        IF COALESCE(body->>'transaction_kind','edit') IS DISTINCT FROM NEW.transaction_kind OR
           (body->>'source_transaction_id') IS DISTINCT FROM NEW.source_transaction_id::text THEN
          RAISE EXCEPTION 'Proposal artifact must bind its transaction lineage';
        END IF;
        IF NEW.transaction_kind='edit' THEN RETURN NEW; END IF;
        IF NEW.operation_count<>1 OR jsonb_array_length(body->'prepared_operations')<>1 OR
           body->'prepared_operations'->0->>'type' IS DISTINCT FROM 'apply_inverse' OR NOT EXISTS (
          SELECT 1 FROM assistant_edit_transactions t JOIN pcb_boards b ON b.board_id=t.board_id AND b.project_id=t.project_id
          JOIN projects p ON p.project_id=b.project_id WHERE t.transaction_id=NEW.source_transaction_id
          AND t.owner_user_id=NEW.owner_user_id AND p.owner_user_id=NEW.owner_user_id AND t.project_id=NEW.project_id AND t.board_id=NEW.board_id
          AND t.committed_revision_id=NEW.base_revision_id AND t.committed_revision=NEW.base_revision AND b.current_revision=NEW.base_revision
          AND body->>'source_inverse_sha256'=t.inverse_sha256 AND body->'prepared_operations'->0->'payload'=t.inverse_json::jsonb) THEN
          RAISE EXCEPTION 'Undo proposal must bind its owned current transaction and exact stored inverse';
        END IF;
      ELSE
        IF NOT EXISTS (SELECT 1 FROM assistant_edit_proposals e WHERE e.proposal_id=NEW.proposal_id
            AND e.transaction_kind=NEW.transaction_kind AND e.source_transaction_id IS NOT DISTINCT FROM NEW.source_transaction_id) THEN
          RAISE EXCEPTION 'Committed transaction lineage must match its approved proposal';
        END IF;
        IF NEW.transaction_kind='undo' AND NOT EXISTS (SELECT 1 FROM assistant_edit_transactions t
            WHERE t.transaction_id=NEW.source_transaction_id AND t.owner_user_id=NEW.owner_user_id AND t.project_id=NEW.project_id
            AND t.board_id=NEW.board_id AND t.committed_revision_id=NEW.base_revision_id) THEN
          RAISE EXCEPTION 'Inverse transaction must descend from its exact owned source revision';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_proposal_lineage BEFORE INSERT ON assistant_edit_proposals FOR EACH ROW EXECUTE FUNCTION edit_lineage_guard();
    CREATE TRIGGER edit_transaction_lineage BEFORE INSERT ON assistant_edit_transactions FOR EACH ROW EXECUTE FUNCTION edit_lineage_guard();
    """)


def downgrade():
    # Removing lineage from saved inverse history would misrepresent it as edits.
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM assistant_edit_transactions WHERE transaction_kind='undo') OR
      EXISTS (SELECT 1 FROM assistant_edit_proposals WHERE transaction_kind='undo') THEN
      RAISE EXCEPTION 'Retained undo history prevents lineage downgrade'; END IF; END $$;""")
    op.execute("DROP TRIGGER edit_proposal_lineage ON assistant_edit_proposals; DROP TRIGGER edit_transaction_lineage ON assistant_edit_transactions; DROP FUNCTION edit_lineage_guard()")
    for table,prefix in [("assistant_edit_proposals","proposal"),("assistant_edit_transactions","transaction")]:
        op.drop_index("ix_edit_"+prefix+"_source",table)
        op.drop_constraint("ck_edit_"+prefix+"_kind",table,type_="check")
        op.drop_constraint("fk_edit_"+prefix+"_source",table,type_="foreignkey")
        op.drop_column(table,"source_transaction_id")
        op.drop_column(table,"transaction_kind")
