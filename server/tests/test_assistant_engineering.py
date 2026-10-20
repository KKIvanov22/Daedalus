from dataclasses import replace
import math
import unittest
import uuid

from pydantic import ValidationError

from server.assistant.context import BoardProjection
from server.assistant.engineering import ScenarioInput, analyze_components, analyze_trace, scenario_digest, validate_targets
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.domain.board import Layer, LayerKind, Trace
from server.domain.geometry import Point2D, LineSegment
from test_assistant_context import fixture


class EngineeringTests(unittest.TestCase):
    def test_optional_spice_extension_preserves_existing_scenario_hashes(self):
        scenario = ScenarioInput(name="Legacy", components=[{"component_id": "00000000-0000-0000-0000-000000000001", "power": {"model": "specified_dissipation", "power_w": 0}, "source_note": "User supplied"}])
        # Captured from the deployed calculator schema before adding spice/1.
        self.assertEqual(scenario_digest(scenario), "7360e57e23adb725df36c01c3f29a0df4918fe2da62cba344f245c19515e73c1")

    def setUp(self):
        self.board = fixture()
        self.uid = str(self.board.components[0].id)
        self.point = {"component_id": self.uid, "source_note": "User test operating point; not measured",
                      "power": {"model": "linear_regulator", "input_v": 12, "output_v": 5, "output_current_a": 0.2, "ground_current_a": 0.005},
                      "thermal": {"ambient_c": 40, "theta_ja_c_per_w": 60, "junction_threshold_c": 125, "conditions": "Assumed board and still air"}}
        self.scenario = ScenarioInput(name="Worst case", components=[self.point])

    def test_linear_regulator_includes_ground_current_and_threshold_is_not_rating(self):
        data = analyze_components(self.board, self.scenario, [self.uid], thermal=True)
        row = data["results"][0]
        self.assertAlmostEqual(row["dissipation_w"], 1.46)
        self.assertAlmostEqual(row["junction_estimate_c"], 127.6)
        self.assertEqual(row["thermal_limit_status"], "not_evaluated")
        self.assertEqual(row["scenario_threshold_status"], "exceeded")
        self.assertEqual(data["input_provenance"], "user_supplied_unverified")
        self.assertIn("not a complete board power budget", data["limitations"][0])

    def test_zero_is_an_operating_value_not_missing(self):
        point = {**self.point, "power": {"model": "specified_dissipation", "power_w": 0}, "thermal": {"ambient_c": 0, "theta_ja_c_per_w": 1, "conditions": "explicit test"}}
        row = analyze_components(self.board, ScenarioInput(name="Off", components=[point]), [self.uid], thermal=True)["results"][0]
        self.assertEqual(row["junction_estimate_c"], 0)
        self.assertEqual(row["status"], "estimated")
        self.assertEqual(row["scenario_threshold_status"], "not_evaluated")

    def test_missing_inputs_are_returned_without_thermal_result(self):
        scenario = ScenarioInput(name="No input", components=[{"component_id": self.uid, "source_note": "unknown"}])
        data = analyze_components(self.board, scenario, [self.uid], thermal=True)
        self.assertFalse(data["complete"])
        self.assertEqual(len(data["results"][0]["missing_inputs"]), 2)
        self.assertNotIn("junction_estimate_c", data["results"][0])
        unknown = str(self.board.components[1].id)
        self.assertEqual(analyze_components(self.board, self.scenario, [unknown])["results"][0]["status"], "insufficient_inputs")

    def test_bad_units_nonfinite_duplicates_and_out_of_region_are_rejected(self):
        for patch in ({"input_v": 4}, {"output_current_a": -1}, {"ground_current_a": math.nan}, {"input_v": math.inf}, {"output_v": -5}):
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                ScenarioInput(name="Bad", components=[{**self.point, "power": {**self.point["power"], **patch}}])
        for rows in ([self.point, self.point], []):
            with self.assertRaises(ValidationError):
                ScenarioInput(name="Bad", components=rows)
        with self.assertRaises(ValidationError):
            ScenarioInput(name="Bad", components=[{**self.point, "thermal": {**self.point["thermal"], "ambient_c": -274}}])

    def test_foreign_and_unfitted_targets_rejected(self):
        foreign = ScenarioInput(name="Foreign", components=[{**self.point, "component_id": uuid.uuid4()}])
        with self.assertRaises(ValueError):
            validate_targets(self.board, foreign)
        self.board.components[0] = replace(self.board.components[0], fitted=False)
        with self.assertRaises(ValueError):
            validate_targets(self.board, self.scenario)

    def trace_scenario(self, *, thickness=None):
        layer = Layer(uuid.uuid4(), 0, "Top", LayerKind.COPPER_SIGNAL, copper_thickness_nm=thickness)
        self.board.layers.append(layer)
        trace = Trace(uuid.uuid4(), self.board.nets[0].id, layer.id, 500_000, (LineSegment(Point2D(0, 0), Point2D(30_000_000, 40_000_000)),))
        self.board.traces.append(trace)
        return trace, ScenarioInput(name="Trace", traces=[{"trace_id": trace.id, "current_a": -2, "resistivity_ohm_m": 1.724e-8, "conductor_temperature_c": 20, "source_note": "Test supplied material value"}])

    def test_trace_uses_canonical_nm_diagonal_length_and_signed_current(self):
        trace, scenario = self.trace_scenario(thickness=35_000)
        data = analyze_trace(self.board, scenario, str(trace.id))
        self.assertAlmostEqual(data["length_m"], .05)
        resistance = 1.724e-8*.05/(.0005*.000035)
        self.assertAlmostEqual(data["resistance_ohm"], resistance)
        self.assertAlmostEqual(data["voltage_drop_v"], -2*resistance)
        self.assertAlmostEqual(data["dissipation_w"], 4*resistance)
        self.assertEqual(data["thickness_source"], "saved_stackup")
        self.assertEqual(data["impedance_status"], "not_evaluated")

    def test_trace_missing_thickness_and_explicit_override(self):
        trace, scenario = self.trace_scenario()
        self.assertEqual(analyze_trace(self.board, scenario, str(trace.id))["status"], "insufficient_inputs")
        override = scenario.model_copy(update={"traces": [scenario.traces[0].model_copy(update={"copper_thickness_nm": 70_000})]})
        data = analyze_trace(self.board, override, str(trace.id))
        self.assertEqual(data["status"], "estimated")
        self.assertEqual(data["thickness_source"], "scenario")

    def test_disconnected_trace_is_not_treated_as_a_series_conductor(self):
        trace, scenario = self.trace_scenario(thickness=35_000)
        self.board.traces[0] = replace(trace, segments=(*trace.segments, LineSegment(Point2D(60_000_000, 0), Point2D(70_000_000, 0))))
        data = analyze_trace(self.board, scenario, str(trace.id))
        self.assertEqual(data["status"], "insufficient_inputs")
        self.assertNotIn("resistance_ohm", data)
        self.assertIn("continuous non-self-intersecting ordered trace path", data["missing_inputs"])

    def test_read_tools_only_accept_scenarios_supplied_by_authorized_store(self):
        sid = str(uuid.uuid4())
        tools = ReadTools(BoardProjection(self.board), CursorCodec("secret"), {sid: self.scenario})
        result = tools.execute(ReadRequest(expected_rev=1, tool="analyze_thermal", scenario_id=sid, anchors=["U1"]))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["results"][0]["component_id"], self.uid)
        unknown = tools.execute(ReadRequest(expected_rev=1, tool="analyze_thermal", scenario_id=uuid.uuid4(), anchors=["U1"]))
        self.assertEqual(unknown.status, "invalid_request")
        stale = tools.execute(ReadRequest(expected_rev=2, tool="analyze_power", scenario_id=sid, anchors=["U1"]))
        self.assertEqual(stale.status, "stale_revision")
        self.assertEqual(len(scenario_digest(self.scenario)), 64)
        self.assertNotIn("power", tools.execute(ReadRequest(expected_rev=1, tool="get_scenarios")).data["scenarios"][0])

    def test_resistor_loss(self):
        point = {**self.point, "power": {"model": "resistor", "resistance_ohm": 100, "current_a": -.2}}
        row = analyze_components(self.board, ScenarioInput(name="Resistor", components=[point]), [self.uid])["results"][0]
        self.assertAlmostEqual(row["dissipation_w"], 4)

    def test_scenario_inventory_is_bounded_and_cursor_scoped(self):
        scenarios = {str(uuid.uuid4()): self.scenario.model_copy(update={"name": "Case "+str(index)}) for index in range(30)}
        tools = ReadTools(BoardProjection(self.board), CursorCodec("secret"), scenarios)
        first = tools.execute(ReadRequest(expected_rev=1, tool="get_scenarios", limit=100))
        self.assertEqual(first.status, "partial")
        self.assertEqual(len(first.data["scenarios"]), 20)
        second = tools.execute(ReadRequest(expected_rev=1, tool="get_scenarios", limit=100, cursor=first.data["next_cursor"]))
        self.assertEqual(second.status, "ok")
        self.assertEqual(len(second.data["scenarios"]), 10)
        bad = tools.execute(ReadRequest(expected_rev=1, tool="get_scenarios", limit=10, cursor=first.data["next_cursor"]))
        self.assertEqual(bad.status, "invalid_request")
