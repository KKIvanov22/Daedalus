from decimal import Inexact, Rounded, localcontext
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from server.assistant.catalog_compare import CatalogComparisonRequest, CatalogComparisonResult, ComparisonCandidate, ComparedCandidate, QuantityComparisonField, TextComparisonField, compare_candidates, compare_specs, comparison_cells, lookup_filter
from test_assistant_catalog_tools import saved_store
from test_catalog_lookup import record
from test_spec_contracts import attribute, content
from server.assistant.catalog_lookup import project_fields


def field(**change):
    return {"kind":"quantity","key":"fixture_voltage","rating_kind":"guaranteed","bound":"minimum","condition_scope":{"status":"not_applicable","conditions":[]},"preference":"none",**change}


def candidate(saved,fields):
    _store,lookup=saved_store(saved)
    values,reads,missing,provenance=project_fields(saved,[lookup_filter(item) for item in fields])
    lookup.attributes,lookup.fields,lookup.declared_missing,lookup.provenance=values,reads,missing,provenance
    return ComparedCandidate(requested=ComparisonCandidate(part_id=saved.part_id,revision_id=saved.revision_id),status=lookup.status,record=lookup.record,current_head=lookup.current_head,is_current=True,cells=comparison_cells(lookup,fields))


class CatalogComparisonTests(unittest.TestCase):
    def test_explicit_pins_qualifications_and_duplicate_axes(self):
        pins=[{"part_id":uuid.uuid4(),"revision_id":uuid.uuid4()} for _ in range(2)]
        request=CatalogComparisonRequest(candidates=pins,fields=[field()])
        self.assertEqual(len(request.candidates),2)
        for values in [[pins[0],pins[0]],[{"part_id":uuid.uuid4()},pins[0]]]:
            with self.assertRaises(ValidationError):CatalogComparisonRequest(candidates=values,fields=[field()])
        with self.assertRaises(ValidationError):CatalogComparisonRequest(candidates=pins,fields=[field(target_unit="V"),field(target_unit="mV",preference="higher")])
        for key in ["bound","rating_kind","condition_scope"]:
            with self.assertRaises(ValidationError):QuantityComparisonField(**{k:v for k,v in field().items() if k!=key})
        with self.assertRaises(ValidationError):QuantityComparisonField(**field(rating_kind="typical"))
        with self.assertRaises(ValidationError):TextComparisonField(kind="text",key="label",rating_kind="informational",condition_scope=field()["condition_scope"],preference="lower")
        # Different versions of one physical identity are explicit, valid pins.
        CatalogComparisonRequest(candidates=[pins[0],{**pins[0],"revision_id":uuid.uuid4()}],fields=[field()])

    def test_exact_units_delta_and_explicit_preference_under_hostile_context(self):
        fields=[QuantityComparisonField(**field(target_unit="mV",preference="lower"))]
        a=record(content(attributes=[attribute(value="1.25",unit="V")]))
        b=record(content(attributes=[attribute(value="1300",unit="mV")]))
        with localcontext() as context:
            context.prec=1;context.traps[Inexact]=True;context.traps[Rounded]=True
            left,right=candidate(a,fields),candidate(b,fields)
            pairs,frontier,status=compare_candidates([left,right],fields)
        self.assertEqual(left.cells[0].converted_value,"1250")
        self.assertEqual(left.cells[0].observation.value,"1.25")
        self.assertEqual(pairs[0].fields[0].left_minus_right.value,"-0.05")
        self.assertEqual(pairs[0].fields[0].left_minus_right.unit,"V")
        self.assertEqual(pairs[0].preference_result,"left_dominates")
        self.assertEqual(frontier,[0]);self.assertEqual(status,"complete_for_requested_preferences")

    def test_absolute_temperature_delta_and_dimensions_do_not_collapse(self):
        fields=[QuantityComparisonField(**field(preference="higher"))]
        a=record(content(attributes=[attribute(value="25",unit="degC")]))
        b=record(content(attributes=[attribute(value="300",unit="K")]))
        pairs,_frontier,_status=compare_candidates([candidate(a,fields),candidate(b,fields)],fields)
        delta=pairs[0].fields[0].left_minus_right
        self.assertEqual((delta.dimension,delta.unit,delta.value),("temperature_difference","delta_K","-1.85"))
        b=record(content(attributes=[attribute(value="25",unit="delta_K")]))
        pairs,frontier,status=compare_candidates([candidate(a,fields),candidate(b,fields)],fields)
        self.assertEqual(pairs[0].fields[0].reason,"incompatible_dimension")
        self.assertIsNone(frontier);self.assertEqual(status,"insufficient_evidence")

    def test_qualified_absence_withdrawal_and_target_units_block_dominance(self):
        fields=[QuantityComparisonField(**field(preference="higher",target_unit="A"))]
        a=record();b=record()
        left,right=candidate(a,fields),candidate(b,fields)
        self.assertEqual(left.cells[0].status,"incompatible_target_unit")
        pairs,frontier,status=compare_candidates([left,right],fields)
        self.assertEqual(pairs[0].fields[0].reason,"incompatible_target_unit");self.assertIsNone(frontier)
        fields=[QuantityComparisonField(**field(preference="higher",rating_kind="typical",bound="typical"))]
        left,right=candidate(a,fields),candidate(b,fields)
        self.assertEqual(left.cells[0].status,"scope_not_reviewed")
        self.assertEqual(compare_candidates([left,right],fields)[2],"insufficient_evidence")
        fields=[QuantityComparisonField(**field(preference="higher"))]
        _store,lookup=saved_store(a);lookup.status="withdrawn";lookup.attributes=[]
        cells=comparison_cells(lookup,fields)
        self.assertEqual(cells[0].status,"withdrawn");self.assertIsNone(cells[0].observation)
        lookup.status="head_changed"
        self.assertEqual(comparison_cells(lookup,fields)[0].status,"head_changed")

    def test_pareto_tradeoffs_and_unknown_preferences_never_invent_a_winner(self):
        fields=[QuantityComparisonField(**field(preference="lower")),QuantityComparisonField(**field(key="fixture_power",preference="lower"))]
        def device(voltage,power):return record(content(attributes=[attribute(value=voltage),attribute(key="fixture_power",value=power,unit="W")]))
        candidates=[candidate(device("1","2"),fields),candidate(device("2","1"),fields),candidate(device("3","3"),fields)]
        pairs,frontier,status=compare_candidates(candidates,fields)
        self.assertEqual([item.preference_result for item in pairs],["tradeoff","left_dominates","left_dominates"])
        self.assertEqual(frontier,[0,1])
        candidates[1].cells[0].status="not_reviewed";candidates[1].cells[0].observation=None
        self.assertEqual(compare_candidates(candidates,fields)[1:],(None,"insufficient_evidence"))
        unranked=[QuantityComparisonField(**field())]
        self.assertEqual(compare_candidates([candidate(record(),unranked),candidate(record(),unranked)],unranked)[1:],(None,"not_requested"))

    def test_text_stays_literal_and_numeric_looking_strings_are_not_ranked(self):
        def text_device(value):
            raw=attribute(kind="text",rating_kind="informational",value=value);raw.pop("bound");raw.pop("unit")
            return record(content(attributes=[raw]))
        fields=[TextComparisonField(kind="text",key="fixture_voltage",rating_kind="informational",condition_scope=field()["condition_scope"])]
        pairs,frontier,status=compare_candidates([candidate(text_device("1.25"),fields),candidate(text_device("1.250"),fields)],fields)
        self.assertEqual(pairs[0].fields[0].relation,"different")
        self.assertIsNone(pairs[0].fields[0].left_minus_right)
        self.assertEqual(status,"not_requested")

    def test_owned_project_fences_are_used_for_every_requested_pin(self):
        saved=[record(),record()]
        fields=[QuantityComparisonField(**field())]
        request=CatalogComparisonRequest(candidates=[{"part_id":value.part_id,"revision_id":value.revision_id,"expected_head_revision_id":value.revision_id} for value in saved],fields=fields)
        store=Mock();store.documents.board_project.return_value=SimpleNamespace(project_id=saved[0].project_id)
        lookups=[]
        for value in saved:
            _store,lookup=saved_store(value)
            lookup.attributes,lookup.fields,lookup.declared_missing,lookup.provenance=project_fields(value,[lookup_filter(fields[0])])
            lookups.append(lookup)
        with patch("server.assistant.catalog_compare.lookup_specs",side_effect=lookups) as read:
            result=compare_specs(store,uuid.uuid4(),uuid.uuid4(),request)
        self.assertEqual(len(result.candidates),2)
        self.assertEqual([call.args[3].expected_head_revision_id for call in read.call_args_list],[value.revision_id for value in saved])
        with patch("server.assistant.catalog_compare.lookup_specs",side_effect=HTTPException(404,"foreign")),self.assertRaises(HTTPException):compare_specs(store,uuid.uuid4(),uuid.uuid4(),request)
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model,value,mode in [("component_spec_comparison_request",CatalogComparisonRequest,request,"validation"),("component_spec_comparison_result",CatalogComparisonResult,result,"serialization")]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema(mode=mode,by_alias=True)})
            Draft202012Validator(schema,format_checker=FormatChecker()).validate(value.model_dump(mode="json",by_alias=True))


if __name__=="__main__":unittest.main()
