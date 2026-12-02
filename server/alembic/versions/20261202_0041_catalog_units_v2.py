"""Versioned geometry and currency catalog units for source optimization.

Revision ID: 20261202_0041
Revises: 20261130_0040
"""
from alembic import op
import sqlalchemy as sa

revision = "20261202_0041"
down_revision = "20261130_0040"
branch_labels = None
depends_on = None

# Frozen database conversion table. catalog_units/1 remains supported by its
# original immutable functions; these rows add explicit size and currency units.
UNIT_ROWS = """  ('1','ratio',1::numeric,0::numeric),
  ('%','ratio',0.01::numeric,0::numeric),
  ('V','voltage',1::numeric,0::numeric),('uV','voltage',0.000001::numeric,0::numeric),('mV','voltage',0.001::numeric,0::numeric),('kV','voltage',1000::numeric,0::numeric),
  ('A','current',1::numeric,0::numeric),('pA','current',1E-12::numeric,0::numeric),('nA','current',1E-9::numeric,0::numeric),('uA','current',0.000001::numeric,0::numeric),('mA','current',0.001::numeric,0::numeric),
  ('W','power',1::numeric,0::numeric),('uW','power',0.000001::numeric,0::numeric),('mW','power',0.001::numeric,0::numeric),('kW','power',1000::numeric,0::numeric),
  ('Ohm','resistance',1::numeric,0::numeric),('uOhm','resistance',0.000001::numeric,0::numeric),('mOhm','resistance',0.001::numeric,0::numeric),('kOhm','resistance',1000::numeric,0::numeric),('MOhm','resistance',1000000::numeric,0::numeric),
  ('F','capacitance',1::numeric,0::numeric),('pF','capacitance',1E-12::numeric,0::numeric),('nF','capacitance',1E-9::numeric,0::numeric),('uF','capacitance',0.000001::numeric,0::numeric),('mF','capacitance',0.001::numeric,0::numeric),
  ('H','inductance',1::numeric,0::numeric),('nH','inductance',1E-9::numeric,0::numeric),('uH','inductance',0.000001::numeric,0::numeric),('mH','inductance',0.001::numeric,0::numeric),
  ('Hz','frequency',1::numeric,0::numeric),('kHz','frequency',1000::numeric,0::numeric),('MHz','frequency',1000000::numeric,0::numeric),('GHz','frequency',1000000000::numeric,0::numeric),
  ('s','time',1::numeric,0::numeric),('ps','time',1E-12::numeric,0::numeric),('ns','time',1E-9::numeric,0::numeric),('us','time',0.000001::numeric,0::numeric),('ms','time',0.001::numeric,0::numeric),
  ('m','length',1::numeric,0::numeric),('nm','length',1E-9::numeric,0::numeric),('um','length',0.000001::numeric,0::numeric),('mm','length',0.001::numeric,0::numeric),('cm','length',0.01::numeric,0::numeric),('in','length',0.0254::numeric,0::numeric),('mil','length',0.0000254::numeric,0::numeric),
  ('m2','area',1::numeric,0::numeric),('cm2','area',0.0001::numeric,0::numeric),('mm2','area',0.000001::numeric,0::numeric),('um2','area',1E-12::numeric,0::numeric),('in2','area',0.00064516::numeric,0::numeric),('mil2','area',6.4516E-10::numeric,0::numeric),
  ('m3','volume',1::numeric,0::numeric),('cm3','volume',1E-6::numeric,0::numeric),('mm3','volume',1E-9::numeric,0::numeric),('um3','volume',1E-18::numeric,0::numeric),('in3','volume',0.000016387064::numeric,0::numeric),('mil3','volume',1.6387064E-14::numeric,0::numeric),
  ('K','temperature',1::numeric,0::numeric),('degC','temperature',1::numeric,273.15::numeric),
  ('delta_K','temperature_difference',1::numeric,0::numeric),('delta_degC','temperature_difference',1::numeric,0::numeric),
  ('K/W','thermal_resistance',1::numeric,0::numeric),('degC/W','thermal_resistance',1::numeric,0::numeric),
  ('J','energy',1::numeric,0::numeric),('nJ','energy',1E-9::numeric,0::numeric),('uJ','energy',0.000001::numeric,0::numeric),('mJ','energy',0.001::numeric,0::numeric),
  ('C','charge',1::numeric,0::numeric),('pC','charge',1E-12::numeric,0::numeric),('nC','charge',1E-9::numeric,0::numeric),('uC','charge',0.000001::numeric,0::numeric),('mC','charge',0.001::numeric,0::numeric),
  ('USD','currency_USD',1::numeric,0::numeric),('EUR','currency_EUR',1::numeric,0::numeric),('GBP','currency_GBP',1::numeric,0::numeric),('JPY','currency_JPY',1::numeric,0::numeric),('CAD','currency_CAD',1::numeric,0::numeric),('AUD','currency_AUD',1::numeric,0::numeric),('CHF','currency_CHF',1::numeric,0::numeric),('CNY','currency_CNY',1::numeric,0::numeric),
  ('dB','logarithmic_ratio',1::numeric,0::numeric)"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute(r"""
CREATE FUNCTION component_catalog_quantity_v2(value text, unit text) RETURNS TABLE(dimension text, amount numeric) LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE factor numeric; shift numeric;
BEGIN
 IF length(value) > 38 OR value !~ '^-?(0|[1-9][0-9]{0,17})(\.[0-9]{1,18})?$' THEN
  RAISE EXCEPTION 'Invalid catalog_units/2 decimal' USING ERRCODE = '22023';
 END IF;
 SELECT units.dimension, units.scale, units.bias INTO dimension,factor,shift FROM (VALUES
__UNIT_VALUES__
 ) units(name,dimension,scale,bias) WHERE units.name COLLATE "C" = unit COLLATE "C";
 IF NOT FOUND THEN RAISE EXCEPTION 'Unsupported catalog_units/2 unit' USING ERRCODE = '22023'; END IF;
 amount := value::numeric*factor+shift;
 IF dimension = 'temperature' AND amount < 0 THEN RAISE EXCEPTION 'Invalid absolute quantity' USING ERRCODE = '22023'; END IF;
 RETURN NEXT;
END $$;

CREATE FUNCTION component_catalog_scope_v2(scope jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE item jsonb; normalized jsonb := '[]'::jsonb; dim text; amount numeric; ordered jsonb;
BEGIN
 IF scope->>'status' IS NULL OR scope->>'status' NOT IN ('complete','partial','unspecified','not_applicable') OR jsonb_typeof(scope->'conditions') IS DISTINCT FROM 'array' OR jsonb_array_length(scope->'conditions') > 16 THEN
  RAISE EXCEPTION 'Invalid catalog condition scope' USING ERRCODE = '22023';
 END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(scope->'conditions') LOOP
  IF item->>'kind' = 'quantity' THEN
   SELECT q.dimension,q.amount INTO STRICT dim,amount FROM component_catalog_quantity_v2(item->>'value',item->>'unit') q;
   normalized := normalized || jsonb_build_array(jsonb_build_object('kind','quantity','key',item->>'key','relation',item->>'relation','dimension',dim,'value',component_catalog_number_v1(amount)));
  ELSIF item->>'kind' = 'text' THEN
   normalized := normalized || jsonb_build_array(jsonb_build_object('kind','text','key',item->>'key','value',item->>'value'));
  ELSE RAISE EXCEPTION 'Invalid catalog condition kind' USING ERRCODE = '22023'; END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(value ORDER BY value::text COLLATE "C"),'[]'::jsonb) INTO ordered FROM jsonb_array_elements(normalized);
 RETURN encode(pg_catalog.sha256(convert_to(jsonb_build_object('status',scope->>'status','conditions',ordered)::text,'UTF8')),'hex');
END $$;

CREATE FUNCTION component_catalog_claim_v2(doc jsonb, pos integer) RETURNS TABLE(field_key text,kind text,rating_kind text,value_bound text,condition_sha256 text,dimension text,numeric_value numeric,text_value text,text_sha256 text) LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE item jsonb;
BEGIN
 item := doc #> ARRAY['review','content','attributes',pos::text];
 IF pos NOT BETWEEN 0 AND 63 OR item IS NULL OR doc->>'state' <> 'reviewed' OR doc #>> '{review,units_version}' <> 'catalog_units/2' THEN RAISE EXCEPTION 'Invalid catalog_units/2 claim index position' USING ERRCODE = '22023'; END IF;
 field_key := item->>'key'; kind := item->>'kind'; rating_kind := item->>'rating_kind'; value_bound := coalesce(item->>'bound','');
 condition_sha256 := component_catalog_scope_v2(jsonb_build_object('status',item->>'conditions_status','conditions',item->'conditions'));
 IF kind = 'quantity' THEN
  SELECT q.dimension,q.amount INTO STRICT dimension,numeric_value FROM component_catalog_quantity_v2(item->>'value',item->>'unit') q;
 ELSIF kind = 'text' THEN
  dimension := 'text'; text_value := item->>'value'; text_sha256 := encode(pg_catalog.sha256(convert_to(text_value,'UTF8')),'hex');
 ELSE RAISE EXCEPTION 'Invalid catalog claim kind' USING ERRCODE = '22023'; END IF;
 RETURN NEXT;
END $$;

CREATE OR REPLACE FUNCTION component_spec_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE part component_catalog_parts%ROWTYPE; payload jsonb;
BEGIN
 IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'Specification revisions are append only' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_catalog_parts p JOIN projects j ON j.project_id = p.project_id JOIN users u ON u.user_id = p.owner_user_id WHERE p.part_id = OLD.part_id) THEN RAISE EXCEPTION 'Specification history is removed only with its project or owner' USING ERRCODE = '23514'; END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT part FROM component_catalog_parts WHERE part_id = NEW.part_id FOR UPDATE;
 payload := NEW.record_json::jsonb;
 IF NEW.project_id <> part.project_id OR NEW.owner_user_id <> part.owner_user_id OR NEW.reviewed_by_user_id <> part.owner_user_id OR NEW.version <> part.version + 1 OR NEW.previous_revision_id IS DISTINCT FROM part.head_revision_id OR NEW.previous_sha256 IS DISTINCT FROM part.head_sha256 OR (NEW.state = 'withdrawn' AND part.state IS DISTINCT FROM 'reviewed') OR NOT EXISTS(SELECT 1 FROM projects WHERE project_id = NEW.project_id AND owner_user_id = NEW.owner_user_id) THEN
  RAISE EXCEPTION 'Specification ownership or revision lineage mismatch' USING ERRCODE = '23514';
 END IF;
 IF payload->>'schema' IS DISTINCT FROM 'component_spec/1' OR payload->>'revision_id' IS DISTINCT FROM NEW.revision_id::text OR payload->>'part_id' IS DISTINCT FROM NEW.part_id::text OR payload->>'project_id' IS DISTINCT FROM NEW.project_id::text OR payload->>'reviewed_by_user_id' IS DISTINCT FROM NEW.reviewed_by_user_id::text OR (payload->>'version')::integer IS DISTINCT FROM NEW.version OR payload->>'state' IS DISTINCT FROM NEW.state OR payload->>'previous_revision_id' IS DISTINCT FROM NEW.previous_revision_id::text OR payload->>'previous_sha256' IS DISTINCT FROM NEW.previous_sha256 OR (payload->>'created_at')::timestamptz IS DISTINCT FROM NEW.created_at OR payload->'identity' IS DISTINCT FROM jsonb_build_object('manufacturer',part.manufacturer,'mpn',part.mpn,'package',part.package) THEN
  RAISE EXCEPTION 'Specification record does not match its metadata' USING ERRCODE = '23514';
 END IF;
 IF (NEW.state = 'reviewed' AND (jsonb_typeof(payload->'review') IS DISTINCT FROM 'object' OR payload->'withdrawal_reason' IS DISTINCT FROM 'null'::jsonb)) OR (NEW.state = 'withdrawn' AND (payload->'review' IS DISTINCT FROM 'null'::jsonb OR jsonb_typeof(payload->'withdrawal_reason') IS DISTINCT FROM 'string')) THEN
  RAISE EXCEPTION 'Specification state does not match its claim body' USING ERRCODE = '23514';
 END IF;
 IF NEW.state = 'reviewed' AND (payload #> '{review,content,identity}' IS DISTINCT FROM payload->'identity' OR payload #> '{review,content,source_reviewed}' IS DISTINCT FROM 'true'::jsonb OR payload #>> '{review,interpretation}' IS DISTINCT FROM 'human_reviewed_source_claims' OR coalesce(payload #>> '{review,units_version}','') NOT IN ('catalog_units/1','catalog_units/2')) THEN
  RAISE EXCEPTION 'Specification source review acknowledgement or unit registry version is missing' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION component_spec_claim_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent component_spec_revisions%ROWTYPE; derived record; payload jsonb;
BEGIN
 IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'Catalog claim index is derived and immutable' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_spec_revisions r JOIN projects p ON p.project_id = r.project_id JOIN users u ON u.user_id = r.owner_user_id WHERE r.revision_id = OLD.revision_id) THEN RAISE EXCEPTION 'Catalog claim index cannot be detached' USING ERRCODE = '23514'; END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT parent FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 payload := parent.record_json::jsonb;
 IF payload #>> '{review,units_version}' = 'catalog_units/2' THEN
  SELECT * INTO STRICT derived FROM component_catalog_claim_v2(payload,NEW.attribute_index);
 ELSIF payload #>> '{review,units_version}' = 'catalog_units/1' THEN
  SELECT * INTO STRICT derived FROM component_catalog_claim_v1(payload,NEW.attribute_index);
 ELSE RAISE EXCEPTION 'Unsupported catalog units version' USING ERRCODE = '23514';
 END IF;
 IF ROW(NEW.part_id,NEW.project_id,NEW.owner_user_id) IS DISTINCT FROM ROW(parent.part_id,parent.project_id,parent.owner_user_id)
 OR ROW(NEW.field_key,NEW.kind,NEW.rating_kind,NEW.value_bound,NEW.condition_sha256,NEW.dimension,NEW.numeric_value,NEW.text_value,NEW.text_sha256)
 IS DISTINCT FROM ROW(derived.field_key COLLATE "C",derived.kind COLLATE "C",derived.rating_kind COLLATE "C",derived.value_bound COLLATE "C",derived.condition_sha256 COLLATE "C",derived.dimension COLLATE "C",derived.numeric_value,derived.text_value COLLATE "C",derived.text_sha256 COLLATE "C") THEN
  RAISE EXCEPTION 'Catalog claim index does not match its canonical revision' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION component_spec_index_claims() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE units_version text;
BEGIN
 IF NEW.state = 'reviewed' THEN
  units_version := NEW.record_json::jsonb #>> '{review,units_version}';
  IF units_version = 'catalog_units/1' THEN
   INSERT INTO component_spec_claims SELECT NEW.revision_id,position::integer,NEW.part_id,NEW.project_id,NEW.owner_user_id,claim.* FROM generate_series(0,jsonb_array_length(NEW.record_json::jsonb #> '{review,content,attributes}')-1) position CROSS JOIN LATERAL component_catalog_claim_v1(NEW.record_json::jsonb,position) claim;
  ELSIF units_version = 'catalog_units/2' THEN
   INSERT INTO component_spec_claims SELECT NEW.revision_id,position::integer,NEW.part_id,NEW.project_id,NEW.owner_user_id,claim.* FROM generate_series(0,jsonb_array_length(NEW.record_json::jsonb #> '{review,content,attributes}')-1) position CROSS JOIN LATERAL component_catalog_claim_v2(NEW.record_json::jsonb,position) claim;
  ELSE RAISE EXCEPTION 'Unsupported catalog units version' USING ERRCODE = '23514';
  END IF;
 END IF;
 RETURN NULL;
END $$;
""".replace("__UNIT_VALUES__", UNIT_ROWS))

    # Verify that v2 preserves v1 conversion and normalized scope semantics for
    # every unit frozen in v1 before queries begin using the v2 scope digest.
    op.execute(r"""
DO $$
DECLARE item record; old_dim text; new_dim text; old_value numeric; new_value numeric; scope jsonb;
BEGIN
 FOR item IN SELECT * FROM (VALUES
  ('1','1'),('%','100'),('V','1'),('uV','1'),('mV','1'),('kV','1'),('A','1'),('pA','1'),('nA','1'),('uA','1'),('mA','1'),('W','1'),('uW','1'),('mW','1'),('kW','1'),
  ('Ohm','1'),('uOhm','1'),('mOhm','1'),('kOhm','1'),('MOhm','1'),('F','1'),('pF','1'),('nF','1'),('uF','1'),('mF','1'),('H','1'),('nH','1'),('uH','1'),('mH','1'),
  ('Hz','1'),('kHz','1'),('MHz','1'),('GHz','1'),('s','1'),('ps','1'),('ns','1'),('us','1'),('ms','1'),('m','1'),('nm','1'),('um','1'),('mm','1'),('cm','1'),('K','1'),('degC','1'),
  ('delta_K','1'),('delta_degC','1'),('K/W','1'),('degC/W','1'),('J','1'),('nJ','1'),('uJ','1'),('mJ','1'),('C','1'),('pC','1'),('nC','1'),('uC','1'),('mC','1'),('dB','1')
 ) AS v(unit,value) LOOP
  SELECT q.dimension,q.amount INTO STRICT old_dim,old_value FROM component_catalog_quantity_v1(item.value,item.unit) q;
  SELECT q.dimension,q.amount INTO STRICT new_dim,new_value FROM component_catalog_quantity_v2(item.value,item.unit) q;
  IF ROW(old_dim,old_value) IS DISTINCT FROM ROW(new_dim,new_value) THEN RAISE EXCEPTION 'catalog_units/2 changed frozen catalog_units/1 conversion for %',item.unit; END IF;
  scope := jsonb_build_object('status','complete','conditions',jsonb_build_array(jsonb_build_object('kind','quantity','key','frozen_unit','relation','eq','value',item.value,'unit',item.unit)));
  IF component_catalog_scope_v1(scope) IS DISTINCT FROM component_catalog_scope_v2(scope) THEN RAISE EXCEPTION 'catalog_units/2 changed catalog_units/1 condition scope digest for %',item.unit; END IF;
 END LOOP;
 IF component_catalog_scope_v1('{"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1000","unit":"mV"}]}'::jsonb)
    IS DISTINCT FROM component_catalog_scope_v2('{"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1","unit":"V"}]}'::jsonb) THEN
  RAISE EXCEPTION 'catalog_units/2 condition normalization differs from catalog_units/1';
 END IF;
 IF component_catalog_scope_v1('{"status":"complete","conditions":[{"kind":"text","key":"order","value":"LM317KCS"},{"kind":"text","key":"package","value":"TO-220 (KCS)"}]}'::jsonb)
    IS DISTINCT FROM component_catalog_scope_v2('{"status":"complete","conditions":[{"kind":"text","key":"package","value":"TO-220 (KCS)"},{"kind":"text","key":"order","value":"LM317KCS"}]}'::jsonb)
 OR component_catalog_scope_v1('{"status":"unspecified","conditions":[]}'::jsonb)
    IS DISTINCT FROM component_catalog_scope_v2('{"status":"unspecified","conditions":[]}'::jsonb) THEN
  RAISE EXCEPTION 'catalog_units/2 changed text, ordering or empty scope normalization from catalog_units/1';
 END IF;
END $$;
""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM component_spec_revisions WHERE record_json::jsonb #>> '{review,units_version}' = 'catalog_units/2')")):
        raise RuntimeError("Cannot downgrade catalog units while catalog_units/2 reviews exist")
    op.execute("DROP FUNCTION component_catalog_claim_v2(jsonb,integer)")
    op.execute("DROP FUNCTION component_catalog_scope_v2(jsonb)")
    op.execute("DROP FUNCTION component_catalog_quantity_v2(text,text)")
    op.execute(r"""
CREATE OR REPLACE FUNCTION component_spec_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE part component_catalog_parts%ROWTYPE; payload jsonb;
BEGIN
 IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'Specification revisions are append only' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_catalog_parts p JOIN projects j ON j.project_id = p.project_id JOIN users u ON u.user_id = p.owner_user_id WHERE p.part_id = OLD.part_id) THEN RAISE EXCEPTION 'Specification history is removed only with its project or owner' USING ERRCODE = '23514'; END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT part FROM component_catalog_parts WHERE part_id = NEW.part_id FOR UPDATE;
 payload := NEW.record_json::jsonb;
 IF NEW.project_id <> part.project_id OR NEW.owner_user_id <> part.owner_user_id OR NEW.reviewed_by_user_id <> part.owner_user_id OR NEW.version <> part.version + 1 OR NEW.previous_revision_id IS DISTINCT FROM part.head_revision_id OR NEW.previous_sha256 IS DISTINCT FROM part.head_sha256 OR (NEW.state = 'withdrawn' AND part.state IS DISTINCT FROM 'reviewed') OR NOT EXISTS(SELECT 1 FROM projects WHERE project_id = NEW.project_id AND owner_user_id = NEW.owner_user_id) THEN RAISE EXCEPTION 'Specification ownership or revision lineage mismatch' USING ERRCODE = '23514'; END IF;
 IF payload->>'schema' IS DISTINCT FROM 'component_spec/1' OR payload->>'revision_id' IS DISTINCT FROM NEW.revision_id::text OR payload->>'part_id' IS DISTINCT FROM NEW.part_id::text OR payload->>'project_id' IS DISTINCT FROM NEW.project_id::text OR payload->>'reviewed_by_user_id' IS DISTINCT FROM NEW.reviewed_by_user_id::text OR (payload->>'version')::integer IS DISTINCT FROM NEW.version OR payload->>'state' IS DISTINCT FROM NEW.state OR payload->>'previous_revision_id' IS DISTINCT FROM NEW.previous_revision_id::text OR payload->>'previous_sha256' IS DISTINCT FROM NEW.previous_sha256 OR (payload->>'created_at')::timestamptz IS DISTINCT FROM NEW.created_at OR payload->'identity' IS DISTINCT FROM jsonb_build_object('manufacturer',part.manufacturer,'mpn',part.mpn,'package',part.package) THEN RAISE EXCEPTION 'Specification record does not match its metadata' USING ERRCODE = '23514'; END IF;
 IF (NEW.state = 'reviewed' AND (jsonb_typeof(payload->'review') IS DISTINCT FROM 'object' OR payload->'withdrawal_reason' IS DISTINCT FROM 'null'::jsonb)) OR (NEW.state = 'withdrawn' AND (payload->'review' IS DISTINCT FROM 'null'::jsonb OR jsonb_typeof(payload->'withdrawal_reason') IS DISTINCT FROM 'string')) THEN RAISE EXCEPTION 'Specification state does not match its claim body' USING ERRCODE = '23514'; END IF;
 IF NEW.state = 'reviewed' AND (payload #> '{review,content,identity}' IS DISTINCT FROM payload->'identity' OR payload #> '{review,content,source_reviewed}' IS DISTINCT FROM 'true'::jsonb OR payload #>> '{review,interpretation}' IS DISTINCT FROM 'human_reviewed_source_claims' OR payload #>> '{review,units_version}' IS DISTINCT FROM 'catalog_units/1') THEN RAISE EXCEPTION 'Specification source review acknowledgement is missing' USING ERRCODE = '23514'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION component_spec_claim_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent component_spec_revisions%ROWTYPE; derived record;
BEGIN
 IF TG_OP = 'UPDATE' THEN RAISE EXCEPTION 'Catalog claim index is derived and immutable' USING ERRCODE = '23514';
 ELSIF TG_OP = 'DELETE' THEN
  IF EXISTS(SELECT 1 FROM component_spec_revisions r JOIN projects p ON p.project_id = r.project_id JOIN users u ON u.user_id = r.owner_user_id WHERE r.revision_id = OLD.revision_id) THEN RAISE EXCEPTION 'Catalog claim index cannot be detached' USING ERRCODE = '23514'; END IF;
  RETURN OLD;
 END IF;
 SELECT * INTO STRICT parent FROM component_spec_revisions WHERE revision_id = NEW.revision_id;
 SELECT * INTO STRICT derived FROM component_catalog_claim_v1(parent.record_json::jsonb,NEW.attribute_index);
 IF ROW(NEW.part_id,NEW.project_id,NEW.owner_user_id) IS DISTINCT FROM ROW(parent.part_id,parent.project_id,parent.owner_user_id) OR ROW(NEW.field_key,NEW.kind,NEW.rating_kind,NEW.value_bound,NEW.condition_sha256,NEW.dimension,NEW.numeric_value,NEW.text_value,NEW.text_sha256) IS DISTINCT FROM ROW(derived.field_key COLLATE "C",derived.kind COLLATE "C",derived.rating_kind COLLATE "C",derived.value_bound COLLATE "C",derived.condition_sha256 COLLATE "C",derived.dimension COLLATE "C",derived.numeric_value,derived.text_value COLLATE "C",derived.text_sha256 COLLATE "C") THEN RAISE EXCEPTION 'Catalog claim index does not match its canonical revision' USING ERRCODE = '23514'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION component_spec_index_claims() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.state = 'reviewed' THEN INSERT INTO component_spec_claims SELECT NEW.revision_id,position::integer,NEW.part_id,NEW.project_id,NEW.owner_user_id,claim.* FROM generate_series(0,jsonb_array_length(NEW.record_json::jsonb #> '{review,content,attributes}')-1) position CROSS JOIN LATERAL component_catalog_claim_v1(NEW.record_json::jsonb,position) claim; END IF;
 RETURN NULL;
END $$;
""")
