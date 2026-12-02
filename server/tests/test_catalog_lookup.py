from datetime import datetime, timezone
from decimal import getcontext, Inexact, Rounded
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from sqlalchemy import Column, Index, MetaData, String, Table, create_engine, event, select, text
import unicodedata
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from server.assistant.catalog_lookup import ConditionFilter, MpnSelector, SpecFieldFilter, SpecLookupRequest, SpecLookupResult, exact_catalog_text, lookup_specs, project_fields
from server.assistant.spec_binding import bind_review
from server.assistant.spec_models import ReviewContent, SpecRevision
from server.assistant.spec_units import convert_quantity
from test_spec_contracts import attribute, content, Resolver


def record(values=None):
    review = bind_review(ReviewContent.model_validate(content() if values is None else values), Resolver())
    return SpecRevision(**{"schema":"component_spec/1","revision_id":uuid.uuid4(),"part_id":uuid.uuid4(),"project_id":uuid.uuid4(),"reviewed_by_user_id":uuid.uuid4(),"created_at":datetime.now(timezone.utc),"version":1,"previous_revision_id":None,"previous_sha256":None,"identity":review.content.identity,"state":"reviewed","review":review,"withdrawal_reason":None})


class CatalogLookupTests(unittest.TestCase):
    def test_provenance_reports_the_frozen_unit_registry_of_each_saved_review(self):
        current=record()
        self.assertEqual(project_fields(current,[])[3].units_version,"catalog_units/2")
        legacy=current.model_copy(update={"review":current.review.model_copy(update={"units_version":"catalog_units/1"})})
        self.assertEqual(project_fields(legacy,[])[3].units_version,"catalog_units/1")

    def test_case_accent_folding_defaults_cannot_merge_exact_identities(self):
        engine = create_engine("sqlite://")
        def compare(a,b): return (a>b)-(a<b)
        def fold(value): return "".join(char for char in unicodedata.normalize("NFD",value) if not unicodedata.combining(char)).casefold()
        @event.listens_for(engine,"connect")
        def collations(connection,_record):
            connection.create_collation("QA_LOOSE",lambda a,b:compare(fold(a),fold(b)))
            connection.create_collation("C",compare)
        metadata = MetaData()
        table = Table("lookup_qa",metadata,Column("mpn",String(collation="QA_LOOSE"),nullable=False),Index("ix_lookup_qa","mpn"))
        try:
            metadata.create_all(engine)
            with engine.begin() as connection:
                connection.execute(table.insert(),[{"mpn":value} for value in ["QA","qa","QÁ"]])
                self.assertEqual(len(list(connection.scalars(select(table.c.mpn).where(table.c.mpn == "QA")))),3)
                query = select(table.c.mpn).where(exact_catalog_text(table.c.mpn,"QA"))
                self.assertEqual(list(connection.scalars(query)),["QA"])
                plan = connection.execute(text("EXPLAIN QUERY PLAN "+str(query.compile(engine,compile_kwargs={"literal_binds":True})))).all()
                self.assertTrue(any("SEARCH" in row[3] and "ix_lookup_qa" in row[3] for row in plan))
        finally:
            engine.dispose()
    def test_conversion_is_exact_under_hostile_context_and_preserves_dimensions(self):
        ctx = getcontext(); saved = ctx.copy()
        try:
            ctx.prec = 2; ctx.traps[Inexact] = True; ctx.traps[Rounded] = True
            self.assertEqual(convert_quantity("25","degC","K")["value"],"298.15")
            self.assertEqual(convert_quantity("0","K","degC")["value"],"-273.15")
            self.assertEqual(convert_quantity("1.234567890123456789","V","uV")["value"],"1234567.890123456789")
            self.assertEqual(convert_quantity("-40","delta_K","delta_degC")["value"],"-40")
            for source,target in [("K","delta_K"),("dB","1"),("V","A")]:
                with self.subTest(source=source,target=target), self.assertRaises(ValueError): convert_quantity("1",source,target)
        finally:
            from decimal import setcontext
            setcontext(saved)

    def test_filters_share_exact_condition_validation_and_reject_equivalent_duplicates(self):
        a = {"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1","unit":"V"}]}
        b = {"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1000","unit":"mV"}]}
        self.assertEqual(ConditionFilter(**a).digest(),ConditionFilter(**b).digest())
        with self.assertRaises(ValidationError): SpecLookupRequest(selector={"kind":"mpn","mpn":"QA"},field_filter=[{"key":"qa","condition_scope":a},{"key":"qa","condition_scope":b}])
        for scope in [{"status":"complete","conditions":[]},{"status":"unspecified","conditions":a["conditions"]},{"status":"complete","conditions":[*a["conditions"],{**a["conditions"][0],"value":"2"}]}]:
            with self.subTest(scope=scope), self.assertRaises(ValidationError): ConditionFilter(**scope)
        with self.assertRaises(ValidationError): SpecFieldFilter(key="qa",rating_kind="typical",bound="maximum")
        with self.assertRaises(ValidationError): MpnSelector(kind="mpn",mpn=" QA")
        conditions = [{"kind":"text","key":f"condition_{i}","value":"\U0001f9ea"*500} for i in range(16)]
        with self.assertRaises(ValidationError):
            SpecLookupRequest(selector={"kind":"mpn","mpn":"QA"},field_filter=[{"key":f"field_{i}","condition_scope":{"status":"complete","conditions":conditions}} for i in range(16)])

    def test_projection_distinguishes_declared_missing_absent_and_unreviewed_scopes(self):
        saved = record()
        key = saved.review.content.attributes[0].key
        fields = [SpecFieldFilter(key=key,target_unit="mV"),SpecFieldFilter(key=key,rating_kind="typical"),SpecFieldFilter(key="unreviewed_fixture_field"),SpecFieldFilter(key="never_reviewed")]
        original = saved.model_dump_json(by_alias=True)
        attributes,results,missing,proof = project_fields(saved,fields)
        self.assertEqual([item.status for item in results],["matched","scope_not_reviewed","declared_missing","not_reviewed"])
        self.assertEqual(attributes[0].attribute.value,saved.review.content.attributes[0].value)
        self.assertEqual(results[0].conversions[0].value,convert_quantity(attributes[0].attribute.value,attributes[0].attribute.unit,"mV")["value"])
        self.assertEqual(results[2].declared_missing_index,0)
        self.assertEqual(missing[0].reason,"not_reviewed")
        self.assertEqual(proof.sources[0].receipt.status,"unparsed")
        self.assertEqual(saved.model_dump_json(by_alias=True),original)

    def test_canonical_condition_equivalence_does_not_erase_scope_status_or_rating(self):
        conditions = [{"kind":"quantity","key":"supply","relation":"eq","value":"1","unit":"V"}]
        values = content(attributes=[attribute(conditions_status="complete",conditions=conditions)])
        saved = record(values); key = saved.review.content.attributes[0].key
        attributes,fields,_missing,_proof = project_fields(saved,[SpecFieldFilter(key=key,condition_scope={"status":"complete","conditions":[{**conditions[0],"value":"1000","unit":"mV"}]}),SpecFieldFilter(key=key,condition_scope={"status":"partial","conditions":conditions})])
        self.assertEqual(len(attributes),1)
        self.assertEqual([item.status for item in fields],["matched","scope_not_reviewed"])
        self.assertEqual(fields[0].attribute_indices,[0])

    def test_incompatible_targets_and_text_do_not_invent_numeric_values(self):
        numeric = attribute(); text = {"kind":"text","key":"document_text","label":"Explicit QA","value":"123","rating_kind":"informational","conditions_status":"not_applicable","conditions":[],"citations":numeric["citations"]}
        saved = record(content(attributes=[numeric,text]))
        attributes,fields,_missing,_proof = project_fields(saved,[SpecFieldFilter(key=numeric["key"],target_unit="A"),SpecFieldFilter(key=text["key"],target_unit="V")])
        self.assertEqual([field.conversions[0].reason for field in fields],["incompatible_dimension","not_quantity"])
        self.assertTrue(all(field.conversions[0].value is None for field in fields))
        self.assertIsNone(attributes[1].canonical)

    def test_withdrawal_never_falls_back_to_historical_claims(self):
        prior = record()
        withdrawn = SpecRevision(**{**prior.model_dump(by_alias=True),"revision_id":uuid.uuid4(),"version":2,"previous_revision_id":prior.revision_id,"previous_sha256":"a"*64,"state":"withdrawn","review":None,"withdrawal_reason":"Explicit QA withdrawal."})
        attributes,fields,missing,proof = project_fields(withdrawn,[SpecFieldFilter(key="qa_voltage")])
        self.assertEqual(attributes,[]); self.assertEqual(missing,[]); self.assertIsNone(proof)
        self.assertEqual(fields[0].status,"withdrawn")

    def test_owned_project_scope_is_checked_before_record_materialization(self):
        store = Mock(); store.documents.board_project.return_value = SimpleNamespace(project_id=uuid.uuid4())
        store.owned.return_value = SimpleNamespace(project_id=uuid.uuid4())
        with self.assertRaises(HTTPException) as caught: lookup_specs(store,uuid.uuid4(),uuid.uuid4(),SpecLookupRequest(selector={"kind":"part","part_id":uuid.uuid4()}))
        self.assertEqual(caught.exception.status_code,404); store.record.assert_not_called()

    def test_candidate_creation_race_cannot_silently_select_one_part(self):
        project = uuid.uuid4(); saved = record(); store = Mock()
        store.documents.board_project.return_value = SimpleNamespace(project_id=project)
        store.db.scalar.return_value = 1
        parts = [SimpleNamespace(part_id=uuid.uuid4(),head_revision_id=uuid.uuid4(),head_sha256="a"*64,version=1,state="reviewed",**saved.identity.model_dump()) for _ in range(2)]
        store.db.scalars.return_value = parts
        result = lookup_specs(store,uuid.uuid4(),uuid.uuid4(),SpecLookupRequest(selector={"kind":"mpn","mpn":saved.identity.mpn},limit=1))
        self.assertEqual(result.status,"ambiguous"); self.assertEqual(result.candidate_count,2)
        self.assertEqual(len(result.candidates),1); self.assertEqual(result.next_cursor,parts[0].part_id)
        self.assertEqual(result.attributes,[]); store.record.assert_not_called()

    def test_changed_head_blocks_default_reads_but_explicit_history_stays_pinned(self):
        saved = record(); store = Mock()
        store.documents.board_project.return_value = SimpleNamespace(project_id=saved.project_id)
        part = SimpleNamespace(part_id=saved.part_id,project_id=saved.project_id,head_revision_id=saved.revision_id,head_sha256="a"*64,version=1,state="reviewed",**saved.identity.model_dump())
        store.owned.return_value = part
        new_head = uuid.uuid4()
        metadata = {"part":{"head_revision_id":str(new_head),"head_sha256":"b"*64,"version":2,"state":"withdrawn","identity":saved.identity.model_dump()},"revision":{"record_sha256":"a"*64,"record_bytes":len(saved.model_dump_json(by_alias=True).encode())},"is_current":False}
        store.record.return_value = (b"",saved,metadata)
        result = lookup_specs(store,uuid.uuid4(),saved.reviewed_by_user_id,SpecLookupRequest(selector={"kind":"part","part_id":saved.part_id}))
        self.assertEqual(result.status,"head_changed"); self.assertIsNone(result.record); self.assertIsNone(result.provenance); self.assertEqual(result.attributes,[])
        result = lookup_specs(store,uuid.uuid4(),saved.reviewed_by_user_id,SpecLookupRequest(selector={"kind":"part","part_id":saved.part_id,"revision_id":saved.revision_id}))
        self.assertEqual(result.status,"matched"); self.assertEqual(result.selection,"pinned_revision"); self.assertFalse(result.is_current)
        self.assertEqual(result.record.revision_id,saved.revision_id); self.assertEqual(result.current_head.state,"withdrawn")

    def test_expected_head_fence_runs_before_private_record_reads(self):
        saved = record(); store = Mock()
        store.documents.board_project.return_value = SimpleNamespace(project_id=saved.project_id)
        store.owned.return_value = SimpleNamespace(part_id=saved.part_id,project_id=saved.project_id,head_revision_id=saved.revision_id,head_sha256="a"*64,version=1,state="reviewed",**saved.identity.model_dump())
        result = lookup_specs(store,uuid.uuid4(),saved.reviewed_by_user_id,SpecLookupRequest(selector={"kind":"part","part_id":saved.part_id},expected_head_revision_id=uuid.uuid4()))
        self.assertEqual(result.status,"head_changed"); store.record.assert_not_called()

    def test_published_lookup_schemas_match_the_models(self):
        request = SpecLookupRequest(selector={"kind":"mpn","mpn":"EXPLICIT-QA"},field_filter=[{"key":"qa_voltage","target_unit":"mV"}])
        response = SpecLookupResult(project_id=uuid.uuid4(),selector=request.selector,status="not_found",candidate_count=0)
        for name,model,value,mode in [("component_spec_lookup_request",SpecLookupRequest,request,"validation"),("component_spec_lookup_result",SpecLookupResult,response,"serialization")]:
            schema = json.loads((Path(__file__).resolve().parents[2]/"docs/assistant"/(name+".schema.json")).read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(schema)
            self.assertEqual({k:v for k,v in schema.items() if k not in {"$schema","$id"}},model.model_json_schema(by_alias=True,mode=mode))
            serialized = value.model_dump_json(by_alias=True)
            Draft202012Validator(schema,format_checker=FormatChecker()).validate(json.loads(serialized))
            self.assertEqual(model.model_validate_json(serialized),value)
