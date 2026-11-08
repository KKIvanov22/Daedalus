"""Read-only canonical/index audit and opt-in unpublished temporary capacity probe."""
import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import time
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import undefer

from server.database import SessionLocal
from server.models import ComponentCatalogPart, ComponentSpecClaim, ComponentSpecRevision
from server.assistant.catalog_lookup import ConditionFilter
from server.assistant.spec_models import QuantityAttribute, SpecRevision
from server.assistant.spec_units import UNITS, canonical_quantity


def benchmark(size):
    """Unpublished temporary rows only; never create source/catalog reviews."""
    from sqlalchemy.dialects import postgresql
    from server.models import ComponentCatalogPart
    from server.assistant.catalog_search import CatalogSearchRequest, indexed_classification
    project,user=uuid.uuid4(),uuid.uuid4()
    with SessionLocal() as db:
        db.execute(text("SET LOCAL statement_timeout = '60s'"))
        for table in ["component_catalog_parts","component_spec_claims"]:
            db.execute(text(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES) ON COMMIT DROP"))
        db.execute(text("SET LOCAL search_path = pg_temp,public"))
        db.execute(text("""INSERT INTO component_catalog_parts(part_id,project_id,owner_user_id,identity_sha256,manufacturer,mpn,package,head_revision_id,head_sha256,state,version,review_count,stored_bytes,withdrawal_reserved_bytes)
         SELECT gen_random_uuid(),CAST(:project AS uuid),CAST(:owner AS uuid),encode(pg_catalog.sha256(convert_to(n::text,'UTF8')),'hex'),'Unpublished capacity probe','probe_'||n,'Unpublished',gen_random_uuid(),repeat('b',64),'reviewed',1,1,8192,24576
         FROM generate_series(1,:size) n"""),{"project":str(project),"owner":str(user),"size":size})
        # Sixty-four attributes per identity, including eight searchable keys;
        # unrelated rows cannot require a canonical body scan. Missing-field
        # cases omit just the requested field rather than inventing a value.
        db.execute(text("""INSERT INTO component_spec_claims
         SELECT head_revision_id,k,part_id,project_id,owner_user_id,'probe_field_'||k,'quantity','guaranteed','maximum',
         component_catalog_scope_v1('{"status":"not_applicable","conditions":[]}'::jsonb),'voltage',
         CASE WHEN substring(mpn FROM 7)::integer % 50 = 1 THEN 2 ELSE 1 END,NULL,NULL
         FROM component_catalog_parts CROSS JOIN generate_series(0,63) k
         WHERE NOT (k BETWEEN 0 AND 7 AND substring(mpn FROM 7)::integer % 10 = 0)"""))
        db.execute(text("ANALYZE component_catalog_parts"));db.execute(text("ANALYZE component_spec_claims"))
        predicates=[{"kind":"quantity","key":f"probe_field_{i}","rating_kind":"guaranteed","bound":"maximum","condition_scope":{"status":"not_applicable","conditions":[]},"relation":"ge","value":"2","unit":"V"} for i in range(8)]
        request=CatalogSearchRequest(constraints=predicates,outcome="met",limit=10)
        classification,selected=indexed_classification(request,project,user)
        scope=[ComponentCatalogPart.project_id==project,ComponentCatalogPart.owner_user_id==user,ComponentCatalogPart.version>0]
        count_query=select(classification,func.count()).where(*scope).group_by(classification)
        counts={"met":0,"not_met":0,"unknown":0,**dict(db.execute(count_query).all())}
        assert counts=={"met":(size+49)//50,"not_met":size-size//10-(size+49)//50,"unknown":size//10},counts
        query=select(ComponentCatalogPart.part_id).where(*scope,selected).order_by(ComponentCatalogPart.created_at.desc(),ComponentCatalogPart.part_id.desc()).limit(10)
        count_sql=str(count_query.compile(dialect=postgresql.dialect(),compile_kwargs={"literal_binds":True}))
        count_plan=db.execute(text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "+count_sql)).scalar_one()[0]
        assert count_plan["Execution Time"]<2000,count_plan["Execution Time"]
        compiled=str(query.compile(dialect=postgresql.dialect(),compile_kwargs={"literal_binds":True}))
        plan=db.execute(text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "+compiled)).scalar_one()[0]
        nodes=[]
        def walk(node):
            nodes.append(node)
            for child in node.get("Plans",[]): walk(child)
        walk(plan["Plan"])
        indexes=sorted({node["Index Name"] for node in nodes if "Index Name" in node})
        assert indexes,"Capacity probe must exercise claim/identity indexes"
        assert plan["Plan"]["Actual Rows"]==min(10,counts["met"])
        # A generous deployment gate detects pathological plans; this is
        # PostgreSQL execution time, separately from network round trips.
        assert plan["Execution Time"]<2000,plan["Execution Time"]
        claims=db.scalar(select(func.count()).select_from(ComponentSpecClaim))
        result={"identities":size,"temporary_claims":claims,"constraints":8,"classification_counts":counts,"selected_rows":plan["Plan"]["Actual Rows"],"selection_execution_ms":plan["Execution Time"],"classification_execution_ms":count_plan["Execution Time"],"indexes_used":indexes,"canonical_bodies_loaded":0,"published_records_created":0}
        db.rollback()
    return result


def scalar_scopes(db, scopes):
    values=[{"id":str(index),"scope":scope} for index,scope in enumerate(scopes)]
    rows=db.execute(text("SELECT v.id,component_catalog_scope_v1(v.scope) FROM jsonb_to_recordset(CAST(:values AS jsonb)) v(id text,scope jsonb)"),{"values":json.dumps(values)}).all()
    result={int(key):value for key,value in rows}
    return [result[index] for index in range(len(scopes))]


def verify_units(db):
    vectors=[]
    expected={}
    for unit in UNITS:
        for value in ["0","1.2300","-0.000000000000000001","999999999999999999.999999999999999999"]:
            try:
                canonical=canonical_quantity(value,unit)
            except ValueError:
                continue
            vectors.append({"unit":unit,"value":value})
            expected[unit,value]=(canonical["dimension"],Decimal(canonical["value"]))
    rows=db.execute(text("SELECT v.unit,v.value,q.dimension,q.amount FROM jsonb_to_recordset(CAST(:vectors AS jsonb)) v(unit text,value text) CROSS JOIN LATERAL component_catalog_quantity_v1(v.value,v.unit) q"),{"vectors":json.dumps(vectors)}).all()
    assert len(rows)==len(vectors)
    for unit,value,dimension,amount in rows:
        assert (dimension,amount)==expected[unit,value], (unit,value)
    scopes=[]
    for status in ["complete","partial"]:
        for value,unit in [("1","V"),("1000.000","mV"),("25","degC"),("298.15","K"),("1","delta_K"),("1","K"),("-0","V"),("0.000","mV")]:
            items=[{"kind":"quantity","key":"value","relation":"eq","value":value,"unit":unit},{"kind":"text","key":"label","value":"Exact NFC \u00e9 \U0001f9ea"}]
            scopes.extend([{"status":status,"conditions":items},{"status":status,"conditions":list(reversed(items))}])
    scopes.extend({"status":status,"conditions":[]} for status in ["unspecified","not_applicable"])
    hashes=scalar_scopes(db,scopes)
    groups=defaultdict(set)
    for scope,value in zip(scopes,hashes):
        groups[ConditionFilter.model_validate(scope).digest()].add(value)
    assert all(len(values)==1 for values in groups.values())
    assert len({next(iter(values)) for values in groups.values()})==len(groups)
    return {"quantity_vectors":len(rows),"condition_vectors":len(scopes),"condition_equivalence_groups":len(groups)}


def audit(db):
    total,attributes=0,0
    before=None
    while True:
        query=select(ComponentSpecRevision).options(undefer(ComponentSpecRevision.record_json)).order_by(ComponentSpecRevision.revision_id).limit(50)
        if before is not None: query=query.where(ComponentSpecRevision.revision_id>before)
        # Bodies are bounded by the existing 288 KiB record contract. No
        # network retrieval, catalog mutation or quota admission is performed.
        rows=list(db.scalars(query))
        if not rows: break
        parts={part.part_id:part for part in db.scalars(select(ComponentCatalogPart).where(ComponentCatalogPart.part_id.in_({row.part_id for row in rows})))}
        records=[]
        for row in rows:
            raw=row.record_json.encode()
            assert len(raw)==row.record_bytes and hashlib.sha256(raw).hexdigest()==row.record_sha256
            record=SpecRevision.model_validate_json(raw)
            assert record.revision_id==row.revision_id and record.part_id==row.part_id and record.project_id==row.project_id
            assert (record.reviewed_by_user_id,record.version,record.state,record.created_at,record.previous_revision_id,record.previous_sha256)==(row.reviewed_by_user_id,row.version,row.state,row.created_at,row.previous_revision_id,row.previous_sha256)
            part=parts[row.part_id]
            assert (part.project_id,part.owner_user_id)==(row.project_id,row.owner_user_id)
            assert row.reviewed_by_user_id==row.owner_user_id
            assert record.identity.model_dump()=={"manufacturer":part.manufacturer,"mpn":part.mpn,"package":part.package}
            assert record.identity.digest()==part.identity_sha256
            records.append((row,record))
        claims=list(db.scalars(select(ComponentSpecClaim).where(ComponentSpecClaim.revision_id.in_([row.revision_id for row in rows]))))
        by_position={(claim.revision_id,claim.attribute_index):claim for claim in claims}
        scopes,expected=[],[]
        for row,record in records:
            for index,item in enumerate(record.review.content.attributes if record.review else []):
                expected.append((row,index,item))
                scopes.append({"status":item.conditions_status,"conditions":[value.model_dump(mode="json") for value in item.conditions]})
        hashes=scalar_scopes(db,scopes) if scopes else []
        assert len(claims)==len(expected)
        for (row,index,item),scope_hash in zip(expected,hashes):
            claim=by_position[row.revision_id,index]
            assert (claim.part_id,claim.project_id,claim.owner_user_id)==(row.part_id,row.project_id,row.owner_user_id)
            assert (claim.field_key,claim.kind,claim.rating_kind,claim.value_bound,claim.condition_sha256)==(item.key,item.kind,item.rating_kind,getattr(item,"bound",""),scope_hash)
            if isinstance(item,QuantityAttribute):
                quantity=canonical_quantity(item.value,item.unit)
                assert (claim.dimension,claim.numeric_value,claim.text_value,claim.text_sha256)==(quantity["dimension"],Decimal(quantity["value"]),None,None)
            else:
                assert (claim.dimension,claim.numeric_value,claim.text_value,claim.text_sha256)==("text",None,item.value,hashlib.sha256(item.value.encode()).hexdigest())
        total+=len(rows);attributes+=len(claims);before=rows[-1].revision_id
        # Evict only loaded ORM objects, keeping process memory bounded over
        # the full append-only revision history.
        db.expunge_all()
    assert db.scalar(select(func.count()).select_from(ComponentSpecClaim))==attributes
    return {"canonical_revisions":total,"indexed_claims":attributes,"index_matches_canonical":True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark",action="store_true",help="Explicit rollback-only temporary capacity probe; no publisher/catalog writes")
    args=parser.parse_args()
    started=time.monotonic()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        result={**verify_units(db),**audit(db)}
    if args.benchmark:
        from server.assistant.catalog_config import CatalogSettings
        result["capacity_probe"]=benchmark(CatalogSettings.from_environment().project_parts)
    print(json.dumps({"verification":"passed",**result,"seconds":round(time.monotonic()-started,3),"inference_used":False},indent=2))


if __name__ == "__main__": main()
