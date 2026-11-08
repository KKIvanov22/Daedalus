from datetime import datetime, timezone
from decimal import localcontext
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from itsdangerous import URLSafeTimedSerializer
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from server.assistant.catalog_lookup import SpecFieldFilter, SpecLookupResult, project_fields
from server.assistant.catalog_search import CatalogSearchRequest, CatalogSearchResult, QuantityConstraint, TextConstraint, evaluate_constraint, search_catalog, search_binding, search_position
from test_catalog_lookup import record
from test_spec_contracts import attribute, content


def quantity(**change):
    return {"kind":"quantity","key":"supply_voltage","rating_kind":"guaranteed","bound":"maximum","condition_scope":{"status":"not_applicable","conditions":[]},"relation":"le","value":"3300","unit":"mV",**change}


def projection(saved,constraints):
    fields = [SpecFieldFilter(key=item.key,rating_kind=item.rating_kind,condition_scope=item.condition_scope,**({"bound":item.bound} if isinstance(item,QuantityConstraint) else {})) for item in constraints]
    attrs, reads, missing, provenance = project_fields(saved,fields)
    return SpecLookupResult(project_id=saved.project_id,selector={"kind":"part","part_id":saved.part_id},status="withdrawn" if saved.review is None else "matched",candidate_count=1,attributes=attrs,fields=reads,declared_missing=missing,provenance=provenance)


class CatalogSearchTests(unittest.TestCase):
    def test_qualification_required_and_duplicate_equivalent_predicates_rejected(self):
        base = quantity()
        for field in ["rating_kind","bound","condition_scope","unit"]:
            with self.subTest(field=field),self.assertRaises(ValidationError):
                CatalogSearchRequest(constraints=[{key:value for key,value in base.items() if key != field}])
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[base,{**base,"value":"3.3","unit":"V"}])
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[quantity(rating_kind="typical")])
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[quantity(unit="K",value="-1")])
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[quantity()]*9)
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[quantity()],limit=True)
        large_scope={"status":"complete","conditions":[{"kind":"text","key":f"condition_{i}","value":"\U0001f9ea"*500} for i in range(16)]}
        with self.assertRaises(ValidationError): CatalogSearchRequest(constraints=[quantity(key=f"field_{i}",condition_scope=large_scope) for i in range(8)])
        with self.assertRaises(ValidationError): TextConstraint(kind="text",key="label",rating_kind="informational",condition_scope=base["condition_scope"],relation="eq",value=" e\u0301")

    def test_exact_source_predicates_do_not_infer_a_guaranteed_scope(self):
        saved = record()
        source = saved.review.content.attributes[0]
        predicates = [QuantityConstraint(**quantity(key=source.key,rating_kind=source.rating_kind,bound=source.bound,value=source.value,unit=source.unit,relation=relation)) for relation in ["eq","le","lt","ge","gt"]]
        lookup = projection(saved,predicates)
        with localcontext() as context:
            context.prec = 1
            self.assertEqual([evaluate_constraint(index,item,lookup).status for index,item in enumerate(predicates)],["met","met","not_met","met","not_met"])
        wrong = QuantityConstraint(**quantity(key=source.key,rating_kind="typical",bound="typical"))
        self.assertEqual(evaluate_constraint(0,wrong,projection(saved,[wrong])).reason,"scope_not_reviewed")

    def test_absent_withdrawn_and_dimensions_are_unknown(self):
        saved = record()
        source = saved.review.content.attributes[0]
        constraints = [QuantityConstraint(**quantity(key="never_reviewed")),QuantityConstraint(**quantity(key="unreviewed_fixture_field")),QuantityConstraint(**quantity(key=source.key,rating_kind=source.rating_kind,bound=source.bound,unit="A"))]
        lookup = projection(saved,constraints)
        self.assertEqual([evaluate_constraint(index,item,lookup).reason for index,item in enumerate(constraints)],["not_reviewed","declared_missing","incompatible_dimension"])
        self.assertTrue(all(evaluate_constraint(index,item,lookup).status == "unknown" for index,item in enumerate(constraints)))
        lookup.status="withdrawn";lookup.attributes=[]
        self.assertTrue(all(evaluate_constraint(index,item,lookup).reason == "withdrawn" for index,item in enumerate(constraints)))
        lookup.status="head_changed";lookup.fields=[]
        self.assertEqual(evaluate_constraint(0,constraints[0],lookup).reason,"head_changed")

    def test_text_is_literal_and_never_coerced_into_a_quantity(self):
        raw = attribute(); raw.update(kind="text",rating_kind="informational",value="3.3")
        raw.pop("unit");raw.pop("bound")
        saved = record(content(attributes=[raw]))
        equal = TextConstraint(kind="text",key=raw["key"],rating_kind="informational",condition_scope={"status":"not_applicable","conditions":[]},relation="eq",value="3.3")
        unequal = equal.model_copy(update={"value":"3.30"})
        lookup = projection(saved,[equal,unequal])
        self.assertEqual(evaluate_constraint(0,equal,lookup).status,"met")
        self.assertEqual(evaluate_constraint(1,unequal,lookup).status,"not_met")
        numeric = QuantityConstraint(**quantity(key=raw["key"],rating_kind="informational",bound="exact"))
        # A text claim has no quantity bound: it never supplies that scope.
        self.assertEqual(evaluate_constraint(0,numeric,projection(saved,[numeric])).reason,"scope_not_reviewed")
        raw = attribute();raw.update(rating_kind="informational",bound="exact")
        saved = record(content(attributes=[raw]))
        self.assertEqual(evaluate_constraint(0,equal,projection(saved,[equal])).reason,"incompatible_type")

    def test_signed_keyset_cursor_binds_owner_board_query_and_limit(self):
        request=CatalogSearchRequest(constraints=[quantity()])
        project,board,user,part=[uuid.uuid4() for _ in range(4)]
        binding=search_binding(request,project,board,user)
        signer=URLSafeTimedSerializer("explicit-test-secret",salt="component-catalog-search-v1")
        created=datetime.now(timezone.utc)
        token=signer.dumps({"binding":binding,"created_at":created.isoformat(),"part_id":str(part)})
        self.assertEqual(search_position(token,binding,signer),(created,part))
        for scope in [{**binding,"board":str(uuid.uuid4())},{**binding,"user":str(uuid.uuid4())},search_binding(request.model_copy(update={"limit":1}),project,board,user)]:
            with self.assertRaises(HTTPException) as error: search_position(token,scope,signer)
            self.assertEqual(error.exception.status_code,400)
        with self.assertRaises(HTTPException): search_position(token+"tampered",binding,signer)
        with patch("itsdangerous.timed.TimestampSigner.get_timestamp",return_value=0):
            expired=signer.dumps({"binding":binding,"created_at":created.isoformat(),"part_id":str(part)})
        with self.assertRaises(HTTPException): search_position(expired,binding,signer)

    def test_scan_keeps_nonmatches_unknowns_and_deduplicates_canonical_scopes(self):
        saved=record();source=saved.review.content.attributes[0]
        scope={"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1","unit":"V"}]}
        equivalent={"status":"complete","conditions":[{"kind":"quantity","key":"supply","relation":"eq","value":"1000","unit":"mV"}]}
        request=CatalogSearchRequest(constraints=[quantity(key=source.key,condition_scope=scope),quantity(key=source.key,relation="ge",condition_scope=equivalent)])
        part=SimpleNamespace(part_id=saved.part_id,head_revision_id=saved.revision_id,created_at=saved.created_at)
        store=Mock();store.documents.board_project.return_value=SimpleNamespace(project_id=saved.project_id)
        store.db.execute.side_effect=[Mock(all=Mock(return_value=[("unknown",2)])),Mock(all=Mock(return_value=[(part,"unknown"),(SimpleNamespace(part_id=uuid.uuid4(),created_at=saved.created_at),"unknown")]))]
        request.limit=1
        lookup=projection(saved,request.constraints[:1])
        from server.assistant.catalog_review_check import ReviewHead
        lookup.current_head=ReviewHead(part_id=saved.part_id,revision_id=saved.revision_id,sha256="a"*64,version=1,state="reviewed",identity=saved.identity)
        with patch("server.assistant.catalog_search.lookup_specs",return_value=lookup) as read:
            result=search_catalog(store,uuid.uuid4(),uuid.uuid4(),request,"explicit-test-secret")
        self.assertEqual(len(read.call_args.args[3].field_filter),1)
        self.assertEqual(result.candidates[0].status,"unknown")
        self.assertEqual(len(result.candidates[0].checks),2)
        self.assertEqual(result.scanned,1);self.assertFalse(result.complete);self.assertIsNotNone(result.next_cursor)
        store.documents.board_project.side_effect=HTTPException(404,"foreign")
        with self.assertRaises(HTTPException): search_catalog(store,uuid.uuid4(),uuid.uuid4(),request,"explicit-test-secret")

    def test_public_schemas_round_trip(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        query=CatalogSearchRequest(constraints=[quantity()])
        result=CatalogSearchResult(project_id=uuid.uuid4(),query=query)
        for name,model,value,mode in [("component_catalog_search_request",CatalogSearchRequest,query,"validation"),("component_catalog_search_result",CatalogSearchResult,result,"serialization")]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            expected={"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema(by_alias=True,mode=mode)}
            self.assertEqual(schema,expected)
            Draft202012Validator(schema,format_checker=FormatChecker()).validate(value.model_dump(mode="json",by_alias=True))

    def test_selected_head_race_withholds_values_and_index_disagreement_fails_closed(self):
        from server.assistant.catalog_review_check import ReviewHead
        saved=record();source=saved.review.content.attributes[0]
        request=CatalogSearchRequest(constraints=[quantity(key=source.key,rating_kind=source.rating_kind,bound=source.bound)],outcome="met")
        head=ReviewHead(part_id=saved.part_id,revision_id=saved.revision_id,sha256="a"*64,version=1,state="reviewed",identity=saved.identity)
        part=SimpleNamespace(part_id=saved.part_id,head_revision_id=saved.revision_id,created_at=saved.created_at)
        def store(indexed_status):
            value=Mock();value.documents.board_project.return_value=SimpleNamespace(project_id=saved.project_id)
            value.db.execute.side_effect=[Mock(all=Mock(return_value=[(indexed_status,1)])),Mock(all=Mock(return_value=[(part,indexed_status)]))]
            return value
        raced=SpecLookupResult(project_id=saved.project_id,selector={"kind":"part","part_id":saved.part_id},status="head_changed",candidate_count=1,current_head=head)
        with patch("server.assistant.catalog_search.lookup_specs",return_value=raced):
            result=search_catalog(store("met"),uuid.uuid4(),uuid.uuid4(),request,"explicit-test-secret")
        self.assertEqual(result.classification_counts.met,1)
        self.assertEqual(result.candidates[0].status,"unknown")
        self.assertIsNone(result.candidates[0].record)
        self.assertEqual(result.candidates[0].checks[0].reason,"head_changed")
        actual=projection(saved,request.constraints);actual.current_head=head
        with patch("server.assistant.catalog_search.lookup_specs",return_value=actual),self.assertRaises(HTTPException) as error:
            search_catalog(store("not_met"),uuid.uuid4(),uuid.uuid4(),request,"explicit-test-secret")
        self.assertEqual(error.exception.status_code,500)
        self.assertIn("disagrees",error.exception.detail)


if __name__ == "__main__": unittest.main()
