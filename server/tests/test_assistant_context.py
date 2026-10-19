import json
from pathlib import Path
import unittest
import uuid

from pydantic import ValidationError
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaValidationError

from server.assistant.context import BoardProjection, um
from server.assistant.dcp import Context, envelope_adapter, packet
from server.domain.board import Board, ComponentDefinition, ComponentInstance, FootprintDefinition, Net, PadTerminal, PinDefinition
from server.domain.geometry import Point2D, Polygon


def fixture(count=3):
    pin = PinDefinition(uuid.uuid4(), "1", "Power")
    definition = ComponentDefinition(uuid.uuid4(), "passive", (pin,))
    footprint = FootprintDefinition(uuid.uuid4(), "test", ())
    board = Board(uuid.uuid4(), "test", Polygon((Point2D(0, 0), Point2D(1000000, 0), Point2D(0, 1000000))), [], component_definitions=[definition], footprint_definitions=[footprint])
    net = Net(uuid.uuid4(), "shared")
    board.nets.append(net)
    for i in range(count):
        component = ComponentInstance(uuid.uuid4(), definition.id, footprint.id, f"U{i+1}", Point2D(i * 1000, -1500))
        board.components.append(component)
        board.terminals.append(PadTerminal(uuid.uuid4(), component.id, pin.id, uuid.uuid4(), net.id, component.position, (), 1000))
    return board


class AssistantContextTests(unittest.TestCase):
    def test_companion_example_validates_and_roundtrips(self):
        path = Path(__file__).resolve().parents[2] / "docs/assistant/dcp_context_example.json"
        example = json.loads(path.read_text(encoding="utf-8"))
        context = Context.model_validate(example)
        self.assertEqual(Context.model_validate(packet(context)), context)
        self.assertEqual(envelope_adapter.validate_python(example), context)
        self.assertEqual(context.nets[-1].nominal_v, 0)
        self.assertEqual(context.board.bbox_um, (0, 0, 60000, 40000))
        self.assertEqual(context.components[0].pos_um, (23000, 12000))

    def test_all_envelopes_validate_against_companion_schemas(self):
        from server.assistant.dcp import AssistantResponse, GeometrySlice, ProposedEdit, RevisionDelta, ToolResult
        root = Path(__file__).resolve().parents[2] / "docs/assistant"
        validator = Draft202012Validator(json.loads((root / "dcp_envelopes.schema.json").read_text(encoding="utf-8")))
        context = BoardProjection(fixture()).context(request_id="r", session_id="s", text="q", selected=["U1"], level="L1")
        payloads = [context,
            ToolResult(call_id="c", tool="overview", board_id="b", rev=1, status="ok", data={}, evidence=[], warnings=[]),
            GeometrySlice(board_id="b", rev=1, area_um=(0, 0, 10, 10), layers=[], segments=[], vias=[], zones=[], complete=True, next_cursor=None),
            RevisionDelta(board_id="b", base_rev=1, new_rev=2, changes=[], invalidates=[], electrical_netlist_changed=False),
            AssistantResponse(board_id="b", rev=1, answer_markdown="No evidence", certainty="insufficient_evidence", evidence_ids=[], highlights=[], actions=[], limitations=[], proposal_id=None),
            ProposedEdit(board_id="b", base_rev=1, rationale="test", operations=[], proposal_id=None)]
        for model in payloads:
            with self.subTest(kind=model.kind):
                validator.validate(packet(model))
                self.assertEqual(envelope_adapter.validate_python(packet(model)), model)
        Draft202012Validator(json.loads((root / "dcp_context.schema.json").read_text(encoding="utf-8"))).validate(packet(context))

    def test_companion_action_schema_requires_each_action_target(self):
        root = Path(__file__).resolve().parents[2] / "docs/assistant"
        schema = json.loads((root / "dcp_envelopes.schema.json").read_text(encoding="utf-8"))
        validator = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/action"})
        for kind in ("focus_entity", "request_analysis", "show_proposal"):
            with self.subTest(kind=kind), self.assertRaises(SchemaValidationError):
                validator.validate({"type": kind})
        validator.validate({"type": "focus_entity", "entity_type": "component", "id": "uid"})

    def test_initial_context_does_not_dump_board(self):
        projection = BoardProjection(fixture())
        context = projection.context(request_id="r", session_id="s", text="hello", selected=["U1"])
        self.assertEqual(context.components, [])
        self.assertEqual(context.nets, [])
        self.assertIn("electrical_neighborhood", context.scope.omitted)
        self.assertEqual(packet(context)["schema"], "dcp/1.0")

    def test_one_hop_includes_electrical_neighbors(self):
        projection = BoardProjection(fixture())
        graph = projection.graph(["U1"])
        self.assertEqual(len(graph.component_ids), 3)
        self.assertEqual(len(graph.net_ids), 1)
        self.assertTrue(graph.complete)
        self.assertEqual(projection.net("shared").nominal_v, None)

    def test_pad_selection_uses_electrical_identity_and_l0_preserves_uid(self):
        board = fixture()
        terminal_id = str(board.terminals[0].id)
        projection = BoardProjection(board)
        context = projection.context(request_id="r", session_id="s", text="inspect", selected=[terminal_id])
        self.assertEqual(context.query.selected, [terminal_id])
        self.assertEqual(len(projection.graph([terminal_id]).component_ids), 3)

    def test_high_fanout_is_bounded_and_explicit(self):
        projection = BoardProjection(fixture(10000))
        graph = projection.graph(["U1"], max_nodes=25)
        self.assertEqual(len(graph.component_ids) + len(graph.net_ids), 25)
        self.assertFalse(graph.complete)
        self.assertIn("graph_node_limit", graph.omitted)

    def test_snapshot_isolated_from_editor_mutation(self):
        board = fixture()
        projection = BoardProjection(board)
        board.components.clear()
        board.revision = 20
        self.assertEqual(len(projection.graph(["U1"]).component_ids), 3)
        self.assertEqual(projection.rev, 1)

    def test_pin_and_multiple_physical_pad_identities_preserved(self):
        board = fixture()
        original = board.terminals[0]
        extra = PadTerminal(uuid.uuid4(), original.component_id, original.pin_id, uuid.uuid4(), original.net_id, original.position, (), 1000)
        board.terminals.append(extra)
        component = BoardProjection(board).component("U1")
        self.assertEqual(len(component.pins), 2)
        self.assertEqual({pin.pad_id for pin in component.pins}, {str(original.id), str(extra.id)})

    def test_unknown_and_ambiguous_ids_rejected(self):
        board = fixture()
        board.nets.append(Net(uuid.uuid4(), "U1"))
        projection = BoardProjection(board)
        for key in ("U1", "missing"):
            with self.assertRaises(ValueError):
                projection.resolve(key)
        self.assertEqual(projection.resolve(str(board.components[0].id))[0], "component")

    def test_units_and_strict_geometry(self):
        self.assertEqual([um(n) for n in (-1500, -500, -499, 0, 499, 500, 1500)], [-2, -1, 0, 0, 0, 1, 2])
        projection = BoardProjection(fixture())
        context = packet(projection.context(request_id="r", session_id="s", text="q", selected=["U1"], level="L1"))
        context["components"][0]["pos_um"][0] = 1.5
        with self.assertRaises(ValidationError):
            Context.model_validate(context)

    def test_invalid_scope_and_external_selections_rejected(self):
        projection = BoardProjection(fixture())
        for kwargs in ({"hops": 9}, {"max_nodes": 0}, {"max_nodes": True}):
            with self.assertRaises(ValueError):
                projection.graph(["U1"], **kwargs)
        with self.assertRaises(ValueError):
            projection.context(request_id="r", session_id="s", text="q", selected=["outside-board"])


if __name__ == "__main__":
    unittest.main()
