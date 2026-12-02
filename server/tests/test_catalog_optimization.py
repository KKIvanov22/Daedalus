import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from server.assistant.catalog_lookup import project_fields
from server.assistant.catalog_optimization import OptimizationRequest, optimize_specs
from server.assistant.catalog_compare import CatalogComparisonRequest, compare_specs
from server.assistant.catalog_tools import record_references
from test_assistant_catalog_tools import saved_store
from test_catalog_lookup import record
from test_spec_contracts import attribute, content


PROJECT = uuid.UUID("11111111-1111-4111-8111-111111111111")
BOARD = uuid.UUID("22222222-2222-4222-8222-222222222222")
USER = uuid.UUID("33333333-3333-4333-8333-333333333333")
CASE_1 = [{"kind":"quantity","key":"input_voltage","relation":"eq","value":"5","unit":"V"}]
CASE_2 = [{"kind":"quantity","key":"input_voltage","relation":"eq","value":"3.3","unit":"V"}]


def objective(key, preference="lower", target_unit=None):
    return {"key":key,"rating_kind":"guaranteed","bound":"minimum","preference":preference,**({"target_unit":target_unit} if target_unit else {})}


def constraint(value="3", unit="V"):
    return {"kind":"quantity","key":"fixture_voltage","rating_kind":"guaranteed","bound":"minimum","relation":"ge","value":value,"unit":unit}


def scenario(number, conditions, constraints=None, objectives=None):
    return {
        "scenario_id":f"case-{number}","label":f"QA case {number}",
        "condition_scope":{"status":"complete","conditions":conditions},
        "constraints":constraints or [constraint()],
        "objectives":objectives or [objective("fixture_cost","lower","USD"),objective("fixture_area","lower","mm2")],
    }


def product(cost_1, area_1, cost_2, area_2, *, missing_case_2_area=False, voltage_1="5", voltage_2="3.3"):
    attributes = []
    for conditions, cost, area, voltage, case in [
        (CASE_1,cost_1,area_1,voltage_1,1),(CASE_2,cost_2,area_2,voltage_2,2),
    ]:
        scoped = {"conditions_status":"complete","conditions":conditions}
        attributes.append(attribute(key="fixture_cost",value=cost,unit="USD",**scoped))
        if not (case == 2 and missing_case_2_area):
            attributes.append(attribute(key="fixture_area",value=area,unit="mm2",**scoped))
        attributes.append(attribute(key="fixture_voltage",value=voltage,unit="V",**scoped))
    saved = record(content(attributes=attributes))
    return saved.model_copy(update={"project_id":PROJECT})


def request_for(saved, *, case_2=CASE_2, constraints=None, objectives=None):
    pins = [{"part_id":item.part_id,"revision_id":item.revision_id,"expected_head_revision_id":item.revision_id,
             "role":"baseline" if index == 0 else "alternative"} for index,item in enumerate(saved)]
    return OptimizationRequest(candidates=pins,scenarios=[scenario(1,CASE_1,constraints,objectives),scenario(2,case_2,constraints,objectives)])


def mock_catalog(saved):
    store = Mock()
    store.documents.board_project.return_value = SimpleNamespace(project_id=PROJECT)
    by_id = {item.part_id:item for item in saved}

    def read(_store, _board, _user, query):
        source = by_id[query.selector.part_id]
        _fixture_store, result = saved_store(source)
        attributes, fields, missing, provenance = project_fields(source, query.field_filter)
        result.attributes, result.fields = attributes, fields
        result.declared_missing, result.provenance = missing, provenance
        return result

    return store, read


def run(saved, request):
    store, read = mock_catalog(saved)

    with patch("server.assistant.catalog_optimization.lookup_specs", side_effect=read):
        return optimize_specs(store,BOARD,USER,request)


def compare_v1(saved, request):
    """The matched A07 baseline: one exact scope, explicit objectives, no constraints."""
    store, read = mock_catalog(saved)
    candidates = [{"part_id":item.part_id,"revision_id":item.revision_id,"expected_head_revision_id":item.revision_id} for item in saved]
    baseline = CatalogComparisonRequest(candidates=candidates,fields=request.scenarios[0].comparison_fields())
    with patch("server.assistant.catalog_compare.lookup_specs",side_effect=read):
        return compare_specs(store,BOARD,USER,baseline)


class CatalogOptimizationTests(unittest.TestCase):
    def test_matched_a07_single_case_baseline_cannot_filter_other_case_constraints(self):
        saved = [
            product("2", "4", "1", "4", voltage_2="2.5"),
            product("1", "5", "1.5", "3"),
            product("3", "3", "2", "2", voltage_1="4", voltage_2="4"),
        ]
        request = request_for(saved)
        baseline = compare_v1(saved, request)
        optimized = run(saved, request)
        self.assertEqual(baseline.preferred_frontier, [0, 1, 2])
        self.assertEqual(optimized.scenarios[0].source_frontier, [0, 1, 2])
        self.assertEqual(optimized.scenarios[1].source_frontier, [1, 2])
        self.assertEqual(optimized.robust_source_frontier, [1, 2])
        self.assertEqual(optimized.status, "complete")

    def test_exact_current_pins_unique_cases_and_equivalent_axes_are_required(self):
        saved = [product("2","4","3","3"),product("1","5","3","2")]
        request = request_for(saved)
        self.assertEqual(len(request.candidates),2)
        self.assertEqual(len(request.scenarios),2)
        variants = [
            {"candidates":[request.candidates[0],{**request.candidates[1].model_dump(),"expected_head_revision_id":uuid.uuid4()}],"scenarios":request.scenarios},
            {"candidates":[request.candidates[0],request.candidates[0]],"scenarios":request.scenarios},
            {"candidates":request.candidates,"scenarios":[request.scenarios[0],scenario(2,CASE_1)]},
        ]
        for value in variants:
            with self.subTest(value=value),self.assertRaises(ValidationError):OptimizationRequest.model_validate(value)
        duplicate_constraints=[constraint("1000","mV"),constraint("1","V")]
        with self.assertRaises(ValidationError):
            OptimizationRequest(candidates=request.candidates,scenarios=[scenario(1,CASE_1,duplicate_constraints),scenario(2,CASE_2)])
        duplicate_objectives=[objective("fixture_cost"),objective("fixture_cost","higher")]
        with self.assertRaises(ValidationError):
            OptimizationRequest(candidates=request.candidates,scenarios=[scenario(1,CASE_1,objectives=duplicate_objectives),scenario(2,CASE_2)])
        with self.assertRaises(ValidationError):
            OptimizationRequest(candidates=request.candidates,scenarios=[scenario(1,CASE_1),scenario(2,CASE_2,objectives=[objective("fixture_cost"),objective("fixture_area"),objective("fixture_area")])])

    def test_multicase_constraints_pareto_frontier_and_baseline_tradeoffs(self):
        saved=[product("2","4","3","3"),product("1","5","3","2"),product("4","4","5","4")]
        result=run(saved,request_for(saved))
        self.assertEqual(result.status,"complete")
        self.assertEqual(result.scenarios[0].source_frontier,[0,1])
        self.assertEqual(result.scenarios[1].source_frontier,[1])
        self.assertEqual(result.robust_source_frontier,[1])
        self.assertEqual(len(result.scenarios[0].pairs),3)
        self.assertEqual(result.scenarios[0].evaluations[1].constraint_status,"passes")
        self.assertEqual(result.scenarios[0].pairs[0].preference_result,"tradeoff")
        self.assertTrue(all(pair.preference_result != "insufficient_evidence" for pair in result.scenarios[0].pairs))
        references=record_references(result.model_dump(mode="json",by_alias=True))
        self.assertEqual({item["revision_id"] for item in references},{str(item.revision_id) for item in saved})

    def test_unknown_objective_and_constraint_failure_never_join_a_frontier(self):
        saved=[product("2","4","3","3"),product("1","5","3","2",missing_case_2_area=True),product("4","4","5","4",voltage_2="2")]
        result=run(saved,request_for(saved))
        self.assertEqual(result.status,"insufficient_evidence")
        self.assertIsNone(result.robust_source_frontier)
        self.assertIsNone(result.scenarios[1].source_frontier)
        self.assertEqual(result.scenarios[1].evaluations[1].objective_cells[1].status,"scope_not_reviewed")
        self.assertEqual(result.scenarios[1].evaluations[2].constraint_status,"fails")
        self.assertEqual(result.scenarios[1].evaluations[2].constraint_checks[0].status,"not_met")
        # Every candidate remains visible in baseline pair output even when its
        # objective is unknown; evidence loss cannot hide an alternative.
        self.assertEqual(len(result.scenarios[1].pairs),3)

    def test_incompatible_currency_units_remain_unknown_and_schemas_match(self):
        saved=[product("2","4","3","3"),product("1","5","3","2")]
        request=request_for(saved,objectives=[objective("fixture_cost","lower","EUR")])
        result=run(saved,request)
        self.assertEqual(result.status,"insufficient_evidence")
        self.assertTrue(all(cell.status=="incompatible_target_unit" for row in result.scenarios[0].evaluations for cell in row.objective_cells))
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model,value,mode in [
            ("component_alternative_optimization_request",OptimizationRequest,request,"validation"),
            ("component_alternative_optimization_result",type(result),result,"serialization"),
        ]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema(mode=mode,by_alias=True)})
            Draft202012Validator(schema,format_checker=FormatChecker()).validate(value.model_dump(mode="json",by_alias=True))


if __name__ == "__main__":
    unittest.main()
