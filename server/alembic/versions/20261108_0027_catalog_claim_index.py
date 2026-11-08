"""Atomic, immutable derived catalog claim index; frozen catalog_units/1."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261108_0027"
down_revision = "20261107_0026"
branch_labels = None
depends_on = None

# Frozen migration data, not a runtime import from an evolving application.
UNIT_ROWS = """  ('1','ratio',1::numeric,0::numeric),
  ('%','ratio',0.01::numeric,0::numeric),
  ('V','voltage',1::numeric,0::numeric),
  ('uV','voltage',0.000001::numeric,0::numeric),
  ('mV','voltage',0.001::numeric,0::numeric),
  ('kV','voltage',1000::numeric,0::numeric),
  ('A','current',1::numeric,0::numeric),
  ('pA','current',1E-12::numeric,0::numeric),
  ('nA','current',1E-9::numeric,0::numeric),
  ('uA','current',0.000001::numeric,0::numeric),
  ('mA','current',0.001::numeric,0::numeric),
  ('W','power',1::numeric,0::numeric),
  ('uW','power',0.000001::numeric,0::numeric),
  ('mW','power',0.001::numeric,0::numeric),
  ('kW','power',1000::numeric,0::numeric),
  ('Ohm','resistance',1::numeric,0::numeric),
  ('uOhm','resistance',0.000001::numeric,0::numeric),
  ('mOhm','resistance',0.001::numeric,0::numeric),
  ('kOhm','resistance',1000::numeric,0::numeric),
  ('MOhm','resistance',1000000::numeric,0::numeric),
  ('F','capacitance',1::numeric,0::numeric),
  ('pF','capacitance',1E-12::numeric,0::numeric),
  ('nF','capacitance',1E-9::numeric,0::numeric),
  ('uF','capacitance',0.000001::numeric,0::numeric),
  ('mF','capacitance',0.001::numeric,0::numeric),
  ('H','inductance',1::numeric,0::numeric),
  ('nH','inductance',1E-9::numeric,0::numeric),
  ('uH','inductance',0.000001::numeric,0::numeric),
  ('mH','inductance',0.001::numeric,0::numeric),
  ('Hz','frequency',1::numeric,0::numeric),
  ('kHz','frequency',1000::numeric,0::numeric),
  ('MHz','frequency',1000000::numeric,0::numeric),
  ('GHz','frequency',1000000000::numeric,0::numeric),
  ('s','time',1::numeric,0::numeric),
  ('ps','time',1E-12::numeric,0::numeric),
  ('ns','time',1E-9::numeric,0::numeric),
  ('us','time',0.000001::numeric,0::numeric),
  ('ms','time',0.001::numeric,0::numeric),
  ('m','length',1::numeric,0::numeric),
  ('nm','length',1E-9::numeric,0::numeric),
  ('um','length',0.000001::numeric,0::numeric),
  ('mm','length',0.001::numeric,0::numeric),
  ('cm','length',0.01::numeric,0::numeric),
  ('delta_K','temperature_difference',1::numeric,0::numeric),
  ('delta_degC','temperature_difference',1::numeric,0::numeric),
  ('K/W','thermal_resistance',1::numeric,0::numeric),
  ('degC/W','thermal_resistance',1::numeric,0::numeric),
  ('J','energy',1::numeric,0::numeric),
  ('nJ','energy',1E-9::numeric,0::numeric),
  ('uJ','energy',0.000001::numeric,0::numeric),
  ('mJ','energy',0.001::numeric,0::numeric),
  ('C','charge',1::numeric,0::numeric),
  ('pC','charge',1E-12::numeric,0::numeric),
  ('nC','charge',1E-9::numeric,0::numeric),
  ('uC','charge',0.000001::numeric,0::numeric),
  ('mC','charge',0.001::numeric,0::numeric),
  ('dB','logarithmic_ratio',1::numeric,0::numeric),
  ('K','temperature',1::numeric,0::numeric),
  ('degC','temperature',1::numeric,273.15::numeric)"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("LOCK TABLE component_spec_revisions IN SHARE ROW EXCLUSIVE MODE")
    op.create_table("component_spec_claims",
        sa.Column("revision_id", pg.UUID(as_uuid=True), sa.ForeignKey("component_spec_revisions.revision_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("attribute_index", sa.Integer(), primary_key=True),
        sa.Column("part_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", pg.UUID(as_uuid=True), nullable=False),
        *[sa.Column(name, sa.String(size, collation="C"), nullable=False) for name,size in [("field_key",64),("kind",16),("rating_kind",32),("value_bound",16),("condition_sha256",64),("dimension",64)]],
        sa.Column("numeric_value", sa.Numeric()),
        sa.Column("text_value", sa.Text(collation="C")),
        sa.Column("text_sha256", sa.String(64,collation="C")),
        sa.CheckConstraint("attribute_index BETWEEN 0 AND 63",name="ck_spec_claim_position"),
        sa.CheckConstraint("(kind = 'quantity' AND numeric_value IS NOT NULL AND numeric_value BETWEEN -1e40 AND 1e40 AND text_value IS NULL AND text_sha256 IS NULL) OR (kind = 'text' AND numeric_value IS NULL AND text_value IS NOT NULL AND text_sha256 IS NOT NULL AND dimension = 'text' AND value_bound = '')",name="ck_spec_claim_value"),
    )
    op.create_index("ix_spec_claim_scope","component_spec_claims",["revision_id","field_key","rating_kind","value_bound","condition_sha256"])
    op.create_index("ix_spec_claim_quantity","component_spec_claims",["project_id","field_key","rating_kind","value_bound","condition_sha256","dimension","numeric_value","revision_id"],postgresql_where=sa.text("kind = 'quantity'"))
    op.create_index("ix_spec_claim_text","component_spec_claims",["project_id","field_key","rating_kind","condition_sha256","text_sha256","revision_id"],postgresql_where=sa.text("kind = 'text'"))
    op.execute(r"""
CREATE FUNCTION component_catalog_number_v1(value numeric) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
 SELECT CASE WHEN value = 0 THEN '0' WHEN position('.' IN value::text) = 0 THEN value::text ELSE rtrim(rtrim(value::text,'0'),'.') END
$$;
CREATE FUNCTION component_catalog_quantity_v1(value text, unit text) RETURNS TABLE(dimension text, amount numeric) LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE factor numeric; shift numeric;
BEGIN
 IF length(value) > 38 OR value !~ '^-?(0|[1-9][0-9]{0,17})(\.[0-9]{1,18})?$' THEN
  RAISE EXCEPTION 'Invalid catalog_units/1 decimal' USING ERRCODE = '22023';
 END IF;
 SELECT units.dimension, units.scale, units.bias INTO dimension,factor,shift FROM (VALUES
__UNIT_VALUES__
 ) units(name,dimension,scale,bias) WHERE units.name COLLATE "C" = unit COLLATE "C";
 IF NOT FOUND THEN RAISE EXCEPTION 'Unsupported catalog_units/1 unit' USING ERRCODE = '22023'; END IF;
 amount := value::numeric*factor+shift;
 IF dimension = 'temperature' AND amount < 0 THEN RAISE EXCEPTION 'Invalid absolute quantity' USING ERRCODE = '22023'; END IF;
 RETURN NEXT;
END $$;
CREATE FUNCTION component_catalog_scope_v1(scope jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE item jsonb; normalized jsonb := '[]'::jsonb; dim text; amount numeric; ordered jsonb;
BEGIN
 IF scope->>'status' IS NULL OR scope->>'status' NOT IN ('complete','partial','unspecified','not_applicable') OR jsonb_typeof(scope->'conditions') IS DISTINCT FROM 'array' OR jsonb_array_length(scope->'conditions') > 16 THEN
  RAISE EXCEPTION 'Invalid catalog condition scope' USING ERRCODE = '22023';
 END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(scope->'conditions') LOOP
  IF item->>'kind' = 'quantity' THEN
   SELECT q.dimension,q.amount INTO STRICT dim,amount FROM component_catalog_quantity_v1(item->>'value',item->>'unit') q;
   normalized := normalized || jsonb_build_array(jsonb_build_object('kind','quantity','key',item->>'key','relation',item->>'relation','dimension',dim,'value',component_catalog_number_v1(amount)));
  ELSIF item->>'kind' = 'text' THEN
   normalized := normalized || jsonb_build_array(jsonb_build_object('kind','text','key',item->>'key','value',item->>'value'));
  ELSE RAISE EXCEPTION 'Invalid catalog condition kind' USING ERRCODE = '22023'; END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(value ORDER BY value::text COLLATE "C"),'[]'::jsonb) INTO ordered FROM jsonb_array_elements(normalized);
 RETURN encode(pg_catalog.sha256(convert_to(jsonb_build_object('status',scope->>'status','conditions',ordered)::text,'UTF8')),'hex');
END $$;
CREATE FUNCTION component_catalog_claim_v1(doc jsonb, pos integer) RETURNS TABLE(field_key text,kind text,rating_kind text,value_bound text,condition_sha256 text,dimension text,numeric_value numeric,text_value text,text_sha256 text) LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE item jsonb;
BEGIN
 item := doc #> ARRAY['review','content','attributes',pos::text];
 IF pos NOT BETWEEN 0 AND 63 OR item IS NULL OR doc->>'state' <> 'reviewed' THEN RAISE EXCEPTION 'Invalid catalog claim index position' USING ERRCODE = '22023'; END IF;
 field_key := item->>'key'; kind := item->>'kind'; rating_kind := item->>'rating_kind'; value_bound := coalesce(item->>'bound','');
 condition_sha256 := component_catalog_scope_v1(jsonb_build_object('status',item->>'conditions_status','conditions',item->'conditions'));
 IF kind = 'quantity' THEN
  SELECT q.dimension,q.amount INTO STRICT dimension,numeric_value FROM component_catalog_quantity_v1(item->>'value',item->>'unit') q;
 ELSIF kind = 'text' THEN
  dimension := 'text'; text_value := item->>'value'; text_sha256 := encode(pg_catalog.sha256(convert_to(text_value,'UTF8')),'hex');
 ELSE RAISE EXCEPTION 'Invalid catalog claim kind' USING ERRCODE = '22023'; END IF;
 RETURN NEXT;
END $$;
CREATE FUNCTION component_spec_claim_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent component_spec_revisions%ROWTYPE; derived record;
BEGIN
 IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'Catalog claim index is derived and immutable' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_spec_revisions r JOIN projects p ON p.project_id = r.project_id JOIN users u ON u.user_id = r.owner_user_id WHERE r.revision_id = OLD.revision_id) THEN
   RAISE EXCEPTION 'Catalog claim index cannot be detached' USING ERRCODE = '23514';
  END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT parent FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 SELECT * INTO STRICT derived FROM component_catalog_claim_v1(parent.record_json::jsonb,NEW.attribute_index);
 IF ROW(NEW.part_id,NEW.project_id,NEW.owner_user_id) IS DISTINCT FROM ROW(parent.part_id,parent.project_id,parent.owner_user_id)
 OR ROW(NEW.field_key,NEW.kind,NEW.rating_kind,NEW.value_bound,NEW.condition_sha256,NEW.dimension,NEW.numeric_value,NEW.text_value,NEW.text_sha256)
 IS DISTINCT FROM ROW(derived.field_key COLLATE "C",derived.kind COLLATE "C",derived.rating_kind COLLATE "C",derived.value_bound COLLATE "C",derived.condition_sha256 COLLATE "C",derived.dimension COLLATE "C",derived.numeric_value,derived.text_value COLLATE "C",derived.text_sha256 COLLATE "C") THEN
  RAISE EXCEPTION 'Catalog claim index does not match its canonical revision' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER component_spec_claim_guard BEFORE INSERT OR UPDATE OR DELETE ON component_spec_claims FOR EACH ROW EXECUTE FUNCTION component_spec_claim_guard();
CREATE FUNCTION component_spec_index_claims() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.state = 'reviewed' THEN
  INSERT INTO component_spec_claims SELECT NEW.revision_id,position::integer,NEW.part_id,NEW.project_id,NEW.owner_user_id,claim.*
  FROM generate_series(0,jsonb_array_length(NEW.record_json::jsonb #> '{review,content,attributes}')-1) position
  CROSS JOIN LATERAL component_catalog_claim_v1(NEW.record_json::jsonb,position) claim;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER component_spec_index_claims AFTER INSERT ON component_spec_revisions FOR EACH ROW EXECUTE FUNCTION component_spec_index_claims();
INSERT INTO component_spec_claims SELECT r.revision_id,position::integer,r.part_id,r.project_id,r.owner_user_id,claim.*
 FROM component_spec_revisions r CROSS JOIN LATERAL generate_series(0,CASE WHEN r.state = 'reviewed' THEN jsonb_array_length(r.record_json::jsonb #> '{review,content,attributes}') ELSE 0 END-1) position
 CROSS JOIN LATERAL component_catalog_claim_v1(r.record_json::jsonb,position) claim;
CREATE FUNCTION component_spec_claims_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent component_spec_revisions%ROWTYPE; expected integer; actual integer;
BEGIN
 SELECT * INTO parent FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 IF NOT FOUND THEN RETURN NULL; END IF;
 expected := CASE WHEN parent.state = 'reviewed' THEN jsonb_array_length(parent.record_json::jsonb #> '{review,content,attributes}') ELSE 0 END;
 SELECT count(*) INTO actual FROM component_spec_claims WHERE revision_id = NEW.revision_id;
 IF expected IS NULL OR expected <> actual THEN RAISE EXCEPTION 'Catalog claim index is incomplete' USING ERRCODE = '23514'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER component_spec_claims_complete AFTER INSERT ON component_spec_revisions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION component_spec_claims_complete();
""".replace("__UNIT_VALUES__",UNIT_ROWS))


def downgrade():
    op.execute("DROP TRIGGER component_spec_claims_complete ON component_spec_revisions")
    op.execute("DROP TRIGGER component_spec_index_claims ON component_spec_revisions")
    op.drop_table("component_spec_claims")
    for signature in ["component_spec_claims_complete()","component_spec_index_claims()","component_spec_claim_guard()","component_catalog_claim_v1(jsonb,integer)","component_catalog_scope_v1(jsonb)","component_catalog_quantity_v1(text,text)","component_catalog_number_v1(numeric)"]:
        op.execute("DROP FUNCTION "+signature)
