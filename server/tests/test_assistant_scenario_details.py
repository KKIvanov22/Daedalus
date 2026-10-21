from dataclasses import replace
import json
import unittest
import uuid
from unittest.mock import patch

from server.assistant.context import BoardProjection
from server.assistant.dcp import envelope_adapter, packet
from server.assistant.engineering import ScenarioInput, scenario_digest
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.assistant.scenario_details import PAGE_BYTES
from test_assistant_spice import circuit_fixture


class ScenarioDetailTests(unittest.TestCase):
    def setUp(self):
        self.board, inputs = circuit_fixture()
        self.scenario = ScenarioInput(name="Explicit test", spice=inputs)
        self.key = str(uuid.uuid4())
        self.tools = ReadTools(BoardProjection(self.board), CursorCodec("scenario-detail-test"), {self.key: self.scenario})

    def read(self, section="overview", **kwargs):
        result = self.tools.execute(ReadRequest(expected_rev=self.board.revision, tool="get_scenario_inputs", scenario_id=self.key, scenario_section=section, **kwargs))
        envelope_adapter.validate_python(packet(result))
        return result

    def test_exact_sources_zero_values_polarity_and_canonical_net_identity(self):
        source = self.scenario.spice.elements[0]
        self.scenario.spice.elements[0] = source.model_copy(update={"waveform_v": source.waveform_v.model_copy(update={"value": 0})})
        first = self.board.terminals[0]
        self.board.terminals.append(replace(first, id=uuid.uuid4(), pad_id=uuid.uuid4()))
        self.tools.projection = BoardProjection(self.board)
        result = self.read("spice_models", sources_only=True)
        self.assertEqual(result.status, "ok")
        row, = result.data["rows"]
        self.assertEqual(row["waveform_v"], {"kind": "dc", "value": 0})
        self.assertEqual(row["ac_magnitude_v"], 0)
        self.assertEqual(row["positive_pin_id"], str(source.positive_pin_id))
        self.assertEqual(row["reference"], self.board.components[0].reference)
        self.assertEqual(row["connections"][0]["nets"], [{"net_id": str(first.net_id), "name": next(net.name for net in self.board.nets if net.id == first.net_id)}])
        self.assertEqual(result.data["input_sha256"], scenario_digest(self.scenario))
        self.assertEqual(result.data["input_provenance"], "user_supplied_unverified")

    def test_page_without_duplicates_and_cursor_binds_inputs_filters_and_revision(self):
        result = self.read("spice_models", limit=1)
        self.assertEqual(result.status, "partial")
        cursor = result.data["next_cursor"]
        second = self.read("spice_models", limit=1, cursor=cursor)
        self.assertEqual(second.status, "ok")
        self.assertNotEqual(result.data["rows"][0]["component_id"], second.data["rows"][0]["component_id"])
        for section, kwargs in [("spice_models", {"limit": 2}), ("spice_exclusions", {"limit": 1}), ("spice_models", {"limit": 1, "sources_only": True}), ("spice_models", {"limit": 1, "target": self.board.components[0].reference})]:
            self.assertEqual(self.read(section, cursor=cursor, **kwargs).status, "invalid_request")
        self.scenario.description = "Changed immutable snapshot identity"
        self.assertEqual(self.read("spice_models", limit=1, cursor=cursor).status, "invalid_request")
        with patch.object(self.tools, "_read") as execute:
            result = self.tools.execute(ReadRequest(expected_rev=999, tool="get_scenario_inputs", scenario_id=self.key))
            self.assertEqual(result.status, "stale_revision")
            execute.assert_not_called()

    def test_long_unicode_assumptions_are_exact_and_byte_bounded(self):
        self.scenario.description = "\U0001f9ea"*4000
        text, cursor = [], None
        while True:
            result = self.read(limit=10, cursor=cursor)
            self.assertLess(len(json.dumps(packet(result), separators=(",", ":")).encode()), 32000)
            text.extend(row["text"] for row in result.data["rows"])
            cursor = result.data["next_cursor"]
            if not cursor:
                break
        self.assertEqual("".join(text), self.scenario.description)
        for value in self.scenario.spice.elements:
            value.source_note = "\U0001f9ea"*1000
        result = self.read("spice_models", limit=10)
        self.assertEqual(result.status, "partial")
        self.assertEqual(len(result.data["rows"]), 1)
        self.assertLess(len(json.dumps(result.data, separators=(",", ":")).encode()), PAGE_BYTES+2048)
        self.assertEqual(self.read("spice_models", limit=10, cursor=result.data["next_cursor"]).data["rows"][0]["source_note"], "\U0001f9ea"*1000)

    def test_sections_filters_and_absent_models_do_not_invent_inputs(self):
        source = self.board.components[0]
        self.assertEqual(self.read("spice_models", target=source.reference).data["rows"][0]["component_id"], str(source.id))
        self.assertEqual(len(self.read("spice_scope").data["rows"]), len(self.board.components))
        self.assertEqual(len(self.read("spice_exclusions").data["rows"]), 1)
        observations = self.read("spice_observations").data["rows"]
        self.assertEqual({row["quantity"] for row in observations}, {"voltage", "source_current"})
        for section in ["components", "traces"]:
            self.assertEqual(self.read(section).data["rows"], [])
        self.assertEqual(self.read("overview", target=source.reference).status, "invalid_request")
        self.assertEqual(self.read("components", sources_only=True).status, "invalid_request")
        self.assertEqual(self.read("spice_models", target="nonexistent").status, "invalid_request")
        missing = self.tools.execute(ReadRequest(expected_rev=self.board.revision, tool="get_scenario_inputs", scenario_id=uuid.uuid4()))
        self.assertEqual(missing.status, "invalid_request")
        legacy = ScenarioInput(name="Calculator only", components=[{"component_id": source.id, "power": {"model": "specified_dissipation", "power_w": 0}, "source_note": "Explicit off state"}])
        self.tools.scenarios[self.key] = legacy
        self.assertEqual(self.read("spice_models").data["rows"], [])
        self.assertFalse(self.read().data["has_spice"])
        self.assertEqual(self.read("components").data["rows"][0]["power"]["power_w"], 0)


if __name__ == "__main__":
    unittest.main()
