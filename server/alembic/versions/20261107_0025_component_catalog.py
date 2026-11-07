"""Immutable reviewed source history and transactional catalog heads."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261107_0025"
down_revision = "20261107_0024"
branch_labels = None
depends_on = None


def upgrade():
    if not op.get_bind().scalar(sa.text("SELECT to_regprocedure('pg_catalog.sha256(bytea)') IS NOT NULL")):
        raise RuntimeError("Catalog records require PostgreSQL's native SHA-256 function")
    op.create_table("component_catalog_parts",
        sa.Column("part_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("identity_sha256", sa.String(64), nullable=False),
        sa.Column("manufacturer", sa.String(160), nullable=False),
        sa.Column("mpn", sa.String(128), nullable=False),
        sa.Column("package", sa.String(128), nullable=False),
        sa.Column("head_revision_id", pg.UUID(as_uuid=True)),
        sa.Column("head_sha256", sa.String(64)),
        sa.Column("state", sa.String(16)),
        *[sa.Column(name, sa.Integer(), nullable=False, server_default="0") for name in ("version", "review_count")],
        *[sa.Column(name, sa.BigInteger(), nullable=False, server_default="0") for name in ("stored_bytes", "withdrawal_reserved_bytes")],
        *[sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()) for name in ("created_at", "updated_at")],
        sa.UniqueConstraint("project_id", "identity_sha256", name="uq_component_catalog_identity"),
        sa.CheckConstraint("version >= 0 AND review_count >= 0 AND stored_bytes >= 0", name="ck_component_catalog_counters"),
        sa.CheckConstraint("(version = 0 AND head_revision_id IS NULL AND head_sha256 IS NULL AND state IS NULL AND review_count = 0 AND stored_bytes = 0 AND withdrawal_reserved_bytes = 0) OR (version > 0 AND head_revision_id IS NOT NULL AND head_sha256 IS NOT NULL AND state IS NOT NULL AND review_count > 0 AND review_count <= version AND version <= 2 * review_count AND stored_bytes > 0 AND ((state = 'reviewed' AND withdrawal_reserved_bytes = 24576) OR (state = 'withdrawn' AND withdrawal_reserved_bytes = 0)))", name="ck_component_catalog_head"),
    )
    for name, columns in [("owner", ["owner_user_id"]), ("updated", ["project_id", "updated_at", "part_id"]), ("mpn", ["project_id", "mpn"]), ("head", ["head_revision_id"])]:
        op.create_index("ix_component_catalog_"+name, "component_catalog_parts", columns)
    op.create_table("component_spec_revisions",
        sa.Column("revision_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("part_id", pg.UUID(as_uuid=True), sa.ForeignKey("component_catalog_parts.part_id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", pg.UUID(as_uuid=True), sa.ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewed_by_user_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("client_request_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("previous_revision_id", pg.UUID(as_uuid=True), sa.ForeignKey("component_spec_revisions.revision_id", deferrable=True, initially="DEFERRED")),
        sa.Column("previous_sha256", sa.String(64)),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("record_json", sa.Text(), nullable=False),
        sa.Column("record_sha256", sa.String(64), nullable=False),
        sa.Column("record_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("part_id", "version", name="uq_component_spec_version"),
        sa.UniqueConstraint("owner_user_id", "client_request_id", name="uq_component_spec_request"),
        sa.CheckConstraint("state IN ('reviewed','withdrawn') AND version >= 1 AND reviewed_by_user_id = owner_user_id", name="ck_component_spec_state"),
        sa.CheckConstraint("(version = 1 AND previous_revision_id IS NULL AND previous_sha256 IS NULL) OR (version > 1 AND previous_revision_id IS NOT NULL AND previous_sha256 IS NOT NULL AND previous_revision_id <> revision_id)", name="ck_component_spec_lineage"),
        sa.CheckConstraint("record_bytes = octet_length(record_json) AND record_bytes BETWEEN 1 AND 294912 AND (state <> 'withdrawn' OR record_bytes <= 24576)", name="ck_component_spec_record_size"),
        sa.CheckConstraint("record_sha256 = encode(pg_catalog.sha256(convert_to(record_json, 'UTF8')), 'hex')", name="ck_component_spec_record_hash"),
    )
    op.create_index("ix_component_spec_project", "component_spec_revisions", ["project_id", "created_at", "revision_id"])
    op.create_index("ix_component_spec_previous", "component_spec_revisions", ["previous_revision_id"])
    op.create_foreign_key("fk_component_catalog_head", "component_catalog_parts", "component_spec_revisions", ["head_revision_id"], ["revision_id"], deferrable=True, initially="DEFERRED")
    op.create_table("component_spec_sources",
        sa.Column("revision_id", pg.UUID(as_uuid=True), sa.ForeignKey("component_spec_revisions.revision_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("document_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_jobs.document_id", deferrable=True, initially="DEFERRED"), primary_key=True),
        sa.Column("parse_id", pg.UUID(as_uuid=True), sa.ForeignKey("datasheet_parse_jobs.parse_id", deferrable=True, initially="DEFERRED"), nullable=False),
    )
    op.create_index("ix_component_spec_source_document", "component_spec_sources", ["document_id", "revision_id"])
    op.create_index("ix_component_spec_source_parse", "component_spec_sources", ["parse_id"])
    op.create_table("component_catalog_daily_usage",
        sa.Column("scope", sa.String(16), primary_key=True),
        sa.Column("scope_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("reviews", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("scope IN ('user','project') AND reviews >= 0", name="ck_component_catalog_daily"),
    )
    op.execute("""CREATE FUNCTION component_catalog_part_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'INSERT' THEN
  IF NEW.version <> 0 OR NEW.review_count <> 0 OR NEW.head_revision_id IS NOT NULL OR NEW.state IS NOT NULL OR NEW.head_sha256 IS NOT NULL OR NEW.stored_bytes <> 0 OR NEW.withdrawal_reserved_bytes <> 0 THEN
   RAISE EXCEPTION 'Catalog heads are derived from appended revisions' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
 ELSIF TG_OP = 'UPDATE' THEN
  IF pg_trigger_depth() < 2 OR ROW(NEW.part_id, NEW.project_id, NEW.owner_user_id, NEW.identity_sha256, NEW.manufacturer, NEW.mpn, NEW.package, NEW.created_at) IS DISTINCT FROM ROW(OLD.part_id, OLD.project_id, OLD.owner_user_id, OLD.identity_sha256, OLD.manufacturer, OLD.mpn, OLD.package, OLD.created_at) THEN
   RAISE EXCEPTION 'Catalog identity and derived heads are immutable to direct updates' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
 ELSE
  IF EXISTS(SELECT 1 FROM projects WHERE project_id = OLD.project_id) AND EXISTS(SELECT 1 FROM users WHERE user_id = OLD.owner_user_id) THEN
   RAISE EXCEPTION 'Catalog history is removed only with its project or owner' USING ERRCODE = '23514';
  END IF;
  RETURN OLD;
 END IF;
END $$;
CREATE TRIGGER component_catalog_part_guard BEFORE INSERT OR UPDATE OR DELETE ON component_catalog_parts FOR EACH ROW EXECUTE FUNCTION component_catalog_part_guard();

CREATE FUNCTION component_spec_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE part component_catalog_parts%ROWTYPE; payload jsonb;
BEGIN
 IF TG_OP = 'UPDATE' THEN
  RAISE EXCEPTION 'Specification revisions are append only' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_catalog_parts p JOIN projects j ON j.project_id = p.project_id JOIN users u ON u.user_id = p.owner_user_id WHERE p.part_id = OLD.part_id) THEN
   RAISE EXCEPTION 'Specification history is removed only with its project or owner' USING ERRCODE = '23514';
  END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT part FROM component_catalog_parts WHERE part_id = NEW.part_id FOR UPDATE;
 payload := NEW.record_json::jsonb;
 IF NEW.project_id <> part.project_id OR NEW.owner_user_id <> part.owner_user_id OR NEW.reviewed_by_user_id <> part.owner_user_id OR NEW.version <> part.version + 1 OR NEW.previous_revision_id IS DISTINCT FROM part.head_revision_id OR NEW.previous_sha256 IS DISTINCT FROM part.head_sha256 OR (NEW.state = 'withdrawn' AND (part.state IS DISTINCT FROM 'reviewed')) OR NOT EXISTS(SELECT 1 FROM projects WHERE project_id = NEW.project_id AND owner_user_id = NEW.owner_user_id) THEN
  RAISE EXCEPTION 'Specification ownership or revision lineage mismatch' USING ERRCODE = '23514';
 END IF;
 IF payload->>'schema' IS DISTINCT FROM 'component_spec/1' OR payload->>'revision_id' IS DISTINCT FROM NEW.revision_id::text OR payload->>'part_id' IS DISTINCT FROM NEW.part_id::text OR payload->>'project_id' IS DISTINCT FROM NEW.project_id::text OR payload->>'reviewed_by_user_id' IS DISTINCT FROM NEW.reviewed_by_user_id::text OR (payload->>'version')::integer IS DISTINCT FROM NEW.version OR payload->>'state' IS DISTINCT FROM NEW.state OR payload->>'previous_revision_id' IS DISTINCT FROM NEW.previous_revision_id::text OR payload->>'previous_sha256' IS DISTINCT FROM NEW.previous_sha256 OR (payload->>'created_at')::timestamptz IS DISTINCT FROM NEW.created_at OR payload->'identity' IS DISTINCT FROM jsonb_build_object('manufacturer', part.manufacturer, 'mpn', part.mpn, 'package', part.package) THEN
  RAISE EXCEPTION 'Specification record does not match its metadata' USING ERRCODE = '23514';
 END IF;
 IF (NEW.state = 'reviewed' AND (jsonb_typeof(payload->'review') IS DISTINCT FROM 'object' OR payload->'withdrawal_reason' IS DISTINCT FROM 'null'::jsonb)) OR (NEW.state = 'withdrawn' AND (payload->'review' IS DISTINCT FROM 'null'::jsonb OR jsonb_typeof(payload->'withdrawal_reason') IS DISTINCT FROM 'string')) THEN
  RAISE EXCEPTION 'Specification state does not match its claim body' USING ERRCODE = '23514';
 END IF;
 IF NEW.state = 'reviewed' AND (payload #> '{review,content,identity}' IS DISTINCT FROM payload->'identity' OR payload #> '{review,content,source_reviewed}' IS DISTINCT FROM 'true'::jsonb OR payload #>> '{review,interpretation}' IS DISTINCT FROM 'human_reviewed_source_claims' OR payload #>> '{review,units_version}' IS DISTINCT FROM 'catalog_units/1') THEN
  RAISE EXCEPTION 'Specification source review acknowledgement is missing' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER component_spec_revision_guard BEFORE INSERT OR UPDATE OR DELETE ON component_spec_revisions FOR EACH ROW EXECUTE FUNCTION component_spec_revision_guard();

CREATE FUNCTION component_spec_advance_head() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 UPDATE component_catalog_parts SET head_revision_id = NEW.revision_id, head_sha256 = NEW.record_sha256, state = NEW.state, version = NEW.version, review_count = review_count + CASE WHEN NEW.state = 'reviewed' THEN 1 ELSE 0 END, stored_bytes = stored_bytes + NEW.record_bytes, withdrawal_reserved_bytes = CASE WHEN NEW.state = 'reviewed' THEN 24576 ELSE 0 END, updated_at = NEW.created_at WHERE part_id = NEW.part_id;
 RETURN NULL;
END $$;
CREATE TRIGGER component_spec_advance_head AFTER INSERT ON component_spec_revisions FOR EACH ROW EXECUTE FUNCTION component_spec_advance_head();

CREATE FUNCTION component_spec_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent component_spec_revisions%ROWTYPE;
BEGIN
 IF TG_OP = 'UPDATE' THEN
  RAISE EXCEPTION 'Specification provenance is append only' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_spec_revisions r JOIN projects j ON j.project_id = r.project_id JOIN users u ON u.user_id = r.owner_user_id WHERE r.revision_id = OLD.revision_id) THEN
   RAISE EXCEPTION 'Specification provenance cannot be detached' USING ERRCODE = '23514';
  END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT parent FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 IF parent.state <> 'reviewed' OR NOT EXISTS(SELECT 1 FROM datasheet_jobs d JOIN datasheet_parse_jobs p ON p.document_id = d.document_id CROSS JOIN LATERAL jsonb_array_elements(parent.record_json::jsonb #> '{review,sources}') s WHERE d.document_id = NEW.document_id AND p.parse_id = NEW.parse_id AND d.project_id = parent.project_id AND p.project_id = parent.project_id AND d.owner_user_id = parent.owner_user_id AND p.owner_user_id = parent.owner_user_id AND d.status = 'completed' AND p.status = 'completed' AND s->>'document_id' = d.document_id::text AND s->>'parse_id' = p.parse_id::text AND s #>> '{receipt,sha256}' = d.sha256 AND p.pdf_sha256 = d.sha256) THEN
  RAISE EXCEPTION 'Specification provenance does not match its owned source' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER component_spec_source_guard BEFORE INSERT OR UPDATE OR DELETE ON component_spec_sources FOR EACH ROW EXECUTE FUNCTION component_spec_source_guard();

CREATE FUNCTION component_spec_complete_sources() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE current component_spec_revisions%ROWTYPE; expected integer; actual integer;
BEGIN
 SELECT * INTO current FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 IF NOT FOUND THEN RETURN NULL; END IF;
 expected := CASE WHEN current.state = 'reviewed' THEN jsonb_array_length(current.record_json::jsonb #> '{review,sources}') ELSE 0 END;
 SELECT count(*) INTO actual FROM component_spec_sources WHERE revision_id = NEW.revision_id;
 IF expected IS NULL OR expected <> actual OR (current.state = 'reviewed' AND expected NOT BETWEEN 1 AND 8) THEN
  RAISE EXCEPTION 'Specification source publication is incomplete' USING ERRCODE = '23514';
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER component_spec_complete_sources AFTER INSERT ON component_spec_revisions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION component_spec_complete_sources();

CREATE FUNCTION component_catalog_has_review() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM component_catalog_parts WHERE part_id = NEW.part_id AND version = 0) THEN
  RAISE EXCEPTION 'Catalog part publication is incomplete' USING ERRCODE = '23514';
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER component_catalog_has_review AFTER INSERT ON component_catalog_parts DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION component_catalog_has_review();
""")


def downgrade():
    op.drop_constraint("fk_component_catalog_head", "component_catalog_parts", type_="foreignkey")
    for table in ("component_spec_sources", "component_spec_revisions", "component_catalog_parts"):
        # Remove guards before dropping their tables. No engineering rows are
        # rewritten or individually deleted by a schema downgrade.
        for trigger in {"component_spec_sources": ["component_spec_source_guard"], "component_spec_revisions": ["component_spec_revision_guard", "component_spec_advance_head", "component_spec_complete_sources"], "component_catalog_parts": ["component_catalog_part_guard", "component_catalog_has_review"]}[table]:
            op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for function in ("component_catalog_has_review", "component_spec_complete_sources", "component_spec_source_guard", "component_spec_advance_head", "component_spec_revision_guard", "component_catalog_part_guard"):
        op.execute(f"DROP FUNCTION {function}()")
    for table in ("component_catalog_daily_usage", "component_spec_sources", "component_spec_revisions", "component_catalog_parts"):
        op.drop_table(table)
