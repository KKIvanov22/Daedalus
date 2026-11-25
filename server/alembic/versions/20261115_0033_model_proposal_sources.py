"""Immutable turn origins, consent fencing and model-preview cleanup cursor."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision="20261115_0033"
down_revision="20261114_0032"
branch_labels=None
depends_on=None


def proposal_guard(include_source):
    reasons="'expired','dismissed','logout'"+(",'source_unavailable'" if include_source else "")
    op.execute(f"""CREATE OR REPLACE FUNCTION edit_proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW)-'payload_json'-'erased_at'-'erasure_reason') IS DISTINCT FROM
           (to_jsonb(OLD)-'payload_json'-'erased_at'-'erasure_reason') OR
           OLD.payload_json IS NULL OR NEW.payload_json IS NOT NULL OR
           NEW.erased_at IS NULL OR NEW.erasure_reason IS NULL OR NEW.erasure_reason NOT IN ({reasons}) THEN
          RAISE EXCEPTION 'Edit proposal preview and bindings are immutable';
        END IF;
        RETURN NEW;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pcb_boards b JOIN projects p ON p.project_id=b.project_id
        JOIN pcb_board_revisions r ON r.board_id=b.board_id
        WHERE b.board_id=NEW.board_id AND b.project_id=NEW.project_id AND p.owner_user_id=NEW.owner_user_id
          AND r.revision_id=NEW.base_revision_id AND r.revision=NEW.base_revision) THEN
        RAISE EXCEPTION 'Edit proposal ownership/revision binding is invalid';
      END IF;
      IF NEW.payload_json IS NULL OR NEW.operation_count NOT BETWEEN 1 AND 1000 OR NEW.change_count < 1 OR
         NEW.request_sha256 !~ '^[0-9a-f]{{64}}$' OR NEW.base_sha256 !~ '^[0-9a-f]{{64}}$' OR
         NEW.preview_sha256 !~ '^[0-9a-f]{{64}}$' OR NEW.payload_sha256 !~ '^[0-9a-f]{{64}}$' THEN
        RAISE EXCEPTION 'Edit proposal content metadata is invalid';
      END IF;
      RETURN NEW;
    END $$;""")


def upgrade():
    op.add_column("assistant_sessions",sa.Column("consent_generation",sa.BigInteger(),nullable=False,server_default="1"))
    op.create_check_constraint("ck_assistant_session_consent_generation","assistant_sessions","consent_generation >= 1")
    for name,kind in [("session_id",pg.UUID(as_uuid=True)),("message_id",pg.UUID(as_uuid=True)),("call_id",sa.String(255)),
        ("arguments_sha256",sa.String(64)),("request_sha256",sa.String(64)),("model",sa.String(255)),("provider_binding",sa.String(64)),("consent_generation",sa.BigInteger())]:
        op.add_column("assistant_edit_proposals",sa.Column("source_"+name,kind,nullable=True))
    op.create_check_constraint("ck_edit_proposal_model_source","assistant_edit_proposals","num_nonnulls(source_session_id,source_message_id,source_call_id,source_arguments_sha256,source_request_sha256,source_model,source_provider_binding,source_consent_generation) = 0 OR (num_nonnulls(source_session_id,source_message_id,source_call_id,source_arguments_sha256,source_request_sha256,source_model,source_provider_binding,source_consent_generation) = 8 AND transaction_kind='edit' AND length(source_call_id)>0 AND length(source_model)>0 AND source_consent_generation>=1 AND source_arguments_sha256 ~ '^[0-9a-f]{64}$' AND source_request_sha256 ~ '^[0-9a-f]{64}$' AND source_provider_binding ~ '^[0-9a-f]{64}$')")
    for name in ["session","message"]:op.create_index("ix_edit_proposal_model_"+name,"assistant_edit_proposals",["source_"+name+"_id"])
    op.create_index("ix_edit_proposal_model_live","assistant_edit_proposals",["created_at","proposal_id"],postgresql_where=sa.text("source_message_id IS NOT NULL AND erased_at IS NULL"))
    op.alter_column("assistant_edit_proposals","erasure_reason",type_=sa.String(32),existing_type=sa.String(16))
    op.drop_constraint("ck_edit_proposal_payload","assistant_edit_proposals",type_="check")
    op.create_check_constraint("ck_edit_proposal_payload","assistant_edit_proposals","(payload_json IS NOT NULL AND erased_at IS NULL AND erasure_reason IS NULL AND payload_bytes = octet_length(payload_json) AND payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')) OR (payload_json IS NULL AND erased_at IS NOT NULL AND erasure_reason IS NOT NULL AND erasure_reason IN ('expired','dismissed','logout','source_unavailable'))")
    op.create_table("assistant_edit_source_sweeps",sa.Column("name",sa.String(32),primary_key=True),sa.Column("after_created_at",sa.DateTime(timezone=True),nullable=True),sa.Column("after_proposal_id",pg.UUID(as_uuid=True),nullable=True),sa.CheckConstraint("(after_created_at IS NULL) = (after_proposal_id IS NULL)",name="ck_edit_source_sweep_cursor"))
    op.execute("INSERT INTO assistant_edit_source_sweeps(name) VALUES ('model_drafts')")
    proposal_guard(True)
    op.execute("""
    CREATE FUNCTION assistant_consent_generation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      NEW.consent_generation=OLD.consent_generation;
      IF NEW.provider_consent IS DISTINCT FROM OLD.provider_consent OR NEW.provider_binding IS DISTINCT FROM OLD.provider_binding OR
         (OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS NULL) OR
         (OLD.expires_at<=clock_timestamp() AND NEW.expires_at>clock_timestamp()) THEN
        NEW.consent_generation=OLD.consent_generation+1;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER assistant_consent_generation BEFORE UPDATE ON assistant_sessions FOR EACH ROW EXECUTE FUNCTION assistant_consent_generation_guard();
    CREATE FUNCTION assistant_lease_renewal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.status='running' AND NEW.status='running' AND NEW.lease_expires_at IS NOT NULL AND
        (OLD.lease_expires_at IS NULL OR NEW.lease_expires_at>OLD.lease_expires_at) AND
        (OLD.lease_expires_at IS NULL OR OLD.lease_expires_at<=clock_timestamp()) THEN
        RAISE EXCEPTION 'An expired turn lease cannot be renewed' USING ERRCODE='23514',CONSTRAINT='ck_assistant_lease_renewal';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER assistant_lease_renewal BEFORE UPDATE ON assistant_messages FOR EACH ROW EXECUTE FUNCTION assistant_lease_renewal_guard();

    CREATE FUNCTION edit_model_source_json(e assistant_edit_proposals) RETURNS jsonb LANGUAGE sql STABLE AS $$
      SELECT CASE WHEN e.source_message_id IS NULL THEN NULL ELSE jsonb_build_object(
        'session_id',e.source_session_id,'message_id',e.source_message_id,'call_id',e.source_call_id,
        'arguments_sha256',e.source_arguments_sha256,'request_sha256',e.source_request_sha256,'model',e.source_model,
        'provider_binding',e.source_provider_binding,'consent_generation',e.source_consent_generation) END
    $$;
    CREATE FUNCTION edit_model_source_valid(e assistant_edit_proposals, phase text) RETURNS boolean LANGUAGE sql VOLATILE AS $$
      SELECT e.source_message_id IS NULL OR EXISTS (
        SELECT 1 FROM assistant_messages m JOIN assistant_sessions s ON s.session_id=m.session_id
        LEFT JOIN assistant_tool_runs t ON t.message_id=m.message_id AND t.call_id=e.source_call_id
        WHERE m.message_id=e.source_message_id AND s.session_id=e.source_session_id AND s.owner_user_id=e.owner_user_id
          AND s.board_id=e.board_id AND m.board_revision_id=e.base_revision_id AND m.request_hash=e.source_request_sha256
          AND m.model=e.source_model AND s.provider_consent AND s.provider_binding=e.source_provider_binding
          AND s.consent_generation=e.source_consent_generation AND s.deleted_at IS NULL
          AND (s.expires_at IS NULL OR s.expires_at>clock_timestamp()) AND NOT m.cancel_requested
          AND ((phase IN ('snapshot','admission') AND m.status='running' AND m.lease_expires_at>clock_timestamp()) OR
               (phase='approval' AND m.status='completed' AND
                m.response->'evidence_ids' @> jsonb_build_array(e.source_call_id) AND
                (m.response->>'proposal_id'=e.proposal_id::text OR m.response->'actions' @> jsonb_build_array(jsonb_build_object('type','show_proposal','proposal_id',e.proposal_id::text)))))
          AND (phase='snapshot' OR (t.tool='propose_edit' AND t.arguments_digest=e.source_arguments_sha256
            AND t.result->>'call_id'=e.source_call_id AND t.result->>'tool'='propose_edit' AND t.result->>'status'='ok'
            AND t.result->>'board_id'=e.board_id::text AND t.result->>'rev'=e.base_revision::text
            AND t.result#>>'{data,proposal,proposal_id}'=e.proposal_id::text AND t.result#>>'{data,proposal,payload_sha256}'=e.payload_sha256))
      )
    $$;
    CREATE FUNCTION edit_model_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE e assistant_edit_proposals;
    BEGIN
      IF TG_TABLE_NAME='assistant_edit_proposals' THEN
        IF NULLIF(NEW.payload_json::jsonb->'source','null'::jsonb) IS DISTINCT FROM edit_model_source_json(NEW) OR
          (NEW.source_message_id IS NOT NULL AND NOT edit_model_source_valid(NEW,'snapshot')) THEN
          RAISE EXCEPTION 'Model draft source does not match its active owned turn and artifact' USING ERRCODE='23514',CONSTRAINT='ck_model_draft_source';
        END IF;
      ELSE
        SELECT * INTO e FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id;
        IF e.source_message_id IS NOT NULL AND NOT edit_model_source_valid(e,'approval') THEN
          RAISE EXCEPTION 'Model draft needs a visible consenting completed source and cited trace' USING ERRCODE='23514',CONSTRAINT='ck_model_source_ready';
        END IF;
        IF TG_TABLE_NAME='assistant_edit_transactions' THEN
          IF e.source_message_id IS NOT NULL AND NEW.audit_json::jsonb->'source' IS DISTINCT FROM edit_model_source_json(e) THEN
            RAISE EXCEPTION 'Model transaction audit must retain its immutable source' USING ERRCODE='23514',CONSTRAINT='ck_model_source_audit';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER edit_proposal_model_source BEFORE INSERT ON assistant_edit_proposals FOR EACH ROW EXECUTE FUNCTION edit_model_source_guard();
    CREATE TRIGGER edit_approval_model_source BEFORE INSERT ON assistant_edit_approvals FOR EACH ROW EXECUTE FUNCTION edit_model_source_guard();
    CREATE TRIGGER edit_transaction_model_source BEFORE INSERT ON assistant_edit_transactions FOR EACH ROW EXECUTE FUNCTION edit_model_source_guard();
    CREATE FUNCTION edit_model_source_commit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE e assistant_edit_proposals; phase text;
    BEGIN
      IF TG_TABLE_NAME='assistant_edit_proposals' THEN
        IF NOT EXISTS (SELECT 1 FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id) THEN RETURN NULL; END IF;
        e=NEW; phase='admission';
      ELSE SELECT * INTO e FROM assistant_edit_proposals WHERE proposal_id=NEW.proposal_id; phase='approval'; END IF;
      IF e.source_message_id IS NOT NULL AND NOT edit_model_source_valid(e,phase) THEN
        RAISE EXCEPTION 'Model source and its trace must remain valid at commit' USING ERRCODE='23514',CONSTRAINT='ck_model_source_commit';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER edit_model_draft_commit AFTER INSERT ON assistant_edit_proposals DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_model_source_commit_guard();
    CREATE CONSTRAINT TRIGGER edit_model_approval_commit AFTER INSERT ON assistant_edit_approvals DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_model_source_commit_guard();
    CREATE CONSTRAINT TRIGGER edit_model_transaction_commit AFTER INSERT ON assistant_edit_transactions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION edit_model_source_commit_guard();
    """)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM assistant_edit_proposals WHERE source_message_id IS NOT NULL OR erasure_reason='source_unavailable') THEN
      RAISE EXCEPTION 'Retained model draft history prevents source downgrade'; END IF; END $$;""")
    for table,trigger in [("assistant_edit_proposals","edit_model_draft_commit"),("assistant_edit_approvals","edit_model_approval_commit"),("assistant_edit_transactions","edit_model_transaction_commit"),
        ("assistant_edit_proposals","edit_proposal_model_source"),("assistant_edit_approvals","edit_approval_model_source"),("assistant_edit_transactions","edit_transaction_model_source"),
        ("assistant_sessions","assistant_consent_generation"),("assistant_messages","assistant_lease_renewal")]:op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for name in ["edit_model_source_commit_guard()","edit_model_source_guard()","edit_model_source_valid(assistant_edit_proposals,text)","edit_model_source_json(assistant_edit_proposals)","assistant_consent_generation_guard()","assistant_lease_renewal_guard()"]:op.execute("DROP FUNCTION "+name)
    proposal_guard(False)
    op.drop_table("assistant_edit_source_sweeps")
    op.drop_constraint("ck_edit_proposal_payload","assistant_edit_proposals",type_="check")
    op.create_check_constraint("ck_edit_proposal_payload","assistant_edit_proposals","(payload_json IS NOT NULL AND erased_at IS NULL AND erasure_reason IS NULL AND payload_bytes = octet_length(payload_json) AND payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')) OR (payload_json IS NULL AND erased_at IS NOT NULL AND erasure_reason IS NOT NULL AND erasure_reason IN ('expired','dismissed','logout'))")
    op.alter_column("assistant_edit_proposals","erasure_reason",type_=sa.String(16),existing_type=sa.String(32))
    op.drop_constraint("ck_edit_proposal_model_source","assistant_edit_proposals",type_="check")
    for name in ["ix_edit_proposal_model_live","ix_edit_proposal_model_message","ix_edit_proposal_model_session"]:op.drop_index(name,"assistant_edit_proposals")
    for name in ["session_id","message_id","call_id","arguments_sha256","request_sha256","model","provider_binding","consent_generation"]:op.drop_column("assistant_edit_proposals","source_"+name)
    op.drop_constraint("ck_assistant_session_consent_generation","assistant_sessions",type_="check")
    op.drop_column("assistant_sessions","consent_generation")
