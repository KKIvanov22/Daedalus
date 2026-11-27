from dataclasses import replace
from copy import deepcopy
import unittest
from unittest.mock import patch
import uuid

from pydantic import ValidationError

from server.assistant.engineering import ScenarioInput, scenario_digest
from server.assistant.proposal_analysis_contracts import AnalysisEvaluation, AnalysisSource, ProposalAnalysisRequest
from server.assistant.proposal_analysis_engine import evaluate_analysis, evaluate_post_commit
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.proposal_operations import ProposalIntent
from server.domain.board import Layer, LayerKind, Trace
from server.domain.board_changes import content_hash
from server.domain.geometry import LineSegment, Point2D
from server.domain.serialization import to_payload
from test_assistant_context import fixture


class ProposalAnalysisEngineTests(unittest.TestCase):
    def setUp(self):
        self.board=fixture();self.target=self.board.components[0].id
        self.inputs=ScenarioInput(name="Explicit regulator scenario",components=[{"component_id":self.target,"source_note":"User assumptions, not verified ratings",
            "power":{"model":"linear_regulator","input_v":12,"output_v":5,"output_current_a":.2,"ground_current_a":.005},
            "thermal":{"ambient_c":40,"theta_ja_c_per_w":60,"junction_threshold_c":125,"conditions":"Explicit assumed board/airflow"}}])

    def source(self,inputs=None):
        inputs=inputs or self.inputs
        return AnalysisSource(reference={"scenario_id":uuid.uuid4(),"board_id":self.board.id,"source_revision_id":uuid.uuid4(),"source_revision":1,"author_user_id":uuid.uuid4(),"input_sha256":scenario_digest(inputs),"name":inputs.name},inputs=inputs)

    def request(self,source,kind="thermal",targets=None):
        return ProposalAnalysisRequest(analysis=kind,scenario_id=source.reference.scenario_id,target_ids=targets or [self.target])

    def test_exact_snapshot_binding_and_unchanged_assumptions_do_not_invent_a_thermal_improvement(self):
        source=self.source();request=self.request(source)
        first=evaluate_analysis(self.board,source,request,"baseline")
        moved=deepcopy(self.board);moved.components[0]=replace(moved.components[0],position=Point2D(123456789,987654321))
        second=evaluate_analysis(moved,source,request,"proposed")
        self.assertEqual(first.board_sha256,content_hash(to_payload(self.board)));self.assertNotEqual(first.board_sha256,second.board_sha256)
        for value in [first,second]:
            self.assertTrue(value.complete)
            row=value.results[0].component
            self.assertAlmostEqual(row.dissipation_w,1.46);self.assertAlmostEqual(row.junction_estimate_c,127.6)
            self.assertEqual(row.thermal_limit_status,"not_evaluated");self.assertEqual(row.scenario_threshold_status,"exceeded")
            self.assertIn("user assertions",value.limitations[-1])
        self.assertEqual(first.results,second.results)
        committed=deepcopy(moved);committed.revision=2
        actual=evaluate_post_commit(committed,[request],[source])[0]
        self.assertEqual(actual.evaluation.phase,"post_commit");self.assertNotEqual(actual.evaluation.board_sha256,second.board_sha256)

    def test_missing_inputs_removed_targets_and_zero_operating_values_remain_distinct(self):
        source=self.source(ScenarioInput(name="Unknown",components=[{"component_id":self.target,"source_note":"No measured operating point"}]))
        request=self.request(source)
        result=evaluate_analysis(self.board,source,request,"baseline")
        self.assertFalse(result.complete);self.assertEqual(result.results[0].status,"insufficient_inputs");self.assertIsNone(result.results[0].component.junction_estimate_c)
        removed=deepcopy(self.board);removed.components=removed.components[1:]
        result=evaluate_analysis(removed,source,request,"proposed")
        self.assertEqual(result.results[0].status,"not_applicable");self.assertIsNone(result.results[0].component)
        source=self.source(ScenarioInput(name="Off",components=[{"component_id":self.target,"source_note":"Explicit zero operating point", "power":{"model":"specified_dissipation","power_w":0},"thermal":{"ambient_c":0,"theta_ja_c_per_w":1,"conditions":"Explicit test"}}]))
        result=evaluate_analysis(self.board,source,self.request(source),"baseline")
        self.assertTrue(result.complete);self.assertEqual(result.results[0].component.junction_estimate_c,0)

    def test_trace_uses_exact_nm_changed_geometry_and_signed_current(self):
        layer=Layer(uuid.uuid4(),0,"Top",LayerKind.COPPER_SIGNAL,copper_thickness_nm=35000);self.board.layers.append(layer)
        trace=Trace(uuid.uuid4(),self.board.nets[0].id,layer.id,500001,(LineSegment(Point2D(0,0),Point2D(30000001,40000003)),));self.board.traces.append(trace)
        source=self.source(ScenarioInput(name="Trace current",traces=[{"trace_id":trace.id,"current_a":-2,"resistivity_ohm_m":1.724e-8,"conductor_temperature_c":20,"source_note":"Explicit material assumptions"}]))
        request=self.request(source,"trace",[trace.id]);first=evaluate_analysis(self.board,source,request,"baseline")
        changed=deepcopy(self.board);changed.traces[-1]=replace(trace,width_nm=trace.width_nm*2)
        second=evaluate_analysis(changed,source,request,"proposed")
        self.assertAlmostEqual(second.results[0].trace.resistance_ohm,first.results[0].trace.resistance_ohm/2)
        self.assertLess(second.results[0].trace.voltage_drop_v,0)
        self.assertEqual(second.results[0].trace.current_capacity_status,"not_evaluated")
        changed.layers[-1]=replace(layer,copper_thickness_nm=None)
        missing=evaluate_analysis(changed,source,request,"proposed")
        self.assertFalse(missing.complete);self.assertIsNone(missing.results[0].trace.copper_thickness_nm)
        self.assertEqual(AnalysisEvaluation.model_validate_json(missing.model_dump_json()),missing)

    def test_source_tampering_and_result_schema_failures_are_never_missing_input_results(self):
        source=self.source();request=self.request(source)
        source.inputs.components[0].power.output_current_a=.5
        with self.assertRaises(ValidationError):evaluate_analysis(self.board,source,request,"baseline")
        source=self.source()
        with patch("server.assistant.proposal_analysis_engine._analyze_components_validated",return_value={"results":[{"component_id":str(self.target),"unexpected":"bad result"}],"limitations":[]}):
            with self.assertRaises(ValidationError):evaluate_analysis(self.board,source,self.request(source),"baseline")
        for fields in [{"target_ids":[self.target,self.target]},{"analysis":"arbitrary_code"},{"owner_user_id":str(uuid.uuid4())}]:
            with self.assertRaises(ValidationError):ProposalAnalysisRequest.model_validate({**request.model_dump(mode="python"),**fields})

    def test_wire_extension_preserves_legacy_omission_and_explicit_requests(self):
        contract=proposal_wire_contract(["set_rule"])
        intent={"rationale":"Inspect checks","expected_benefit":"Claimed only","risks":[],"operations":[{"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":0}}]}
        wire=contract.encode(intent);self.assertEqual(wire["analysis_requests"],{"present":False})
        legacy={key:value for key,value in wire.items() if key!="analysis_requests"}
        self.assertEqual(contract.decode(legacy).model_dump(mode="json",exclude_unset=True),intent)
        self.assertEqual(contract.decode(wire).model_dump(mode="json",exclude_unset=True),intent)
        requested={**intent,"analysis_requests":[self.request(self.source()).model_dump(mode="json")]}
        wire=contract.encode(requested);self.assertTrue(wire["analysis_requests"]["present"])
        self.assertEqual(contract.decode(wire).model_dump(mode="json",exclude_unset=True),requested)
        with self.assertRaises(ValidationError):ProposalIntent.model_validate({**requested,"analysis_requests":requested["analysis_requests"]*2})
