import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch
from shapely.geometry import Point

from server.domain.board import Board, ComponentDefinition, ComponentInstance, Keepout, Layer, LayerKind, Net, NetClass, PadTerminal, PinDefinition, PinElectricalType, Trace, Via, ViaType, Zone
from server.domain.connectivity import analyze_connectivity, connectivity_payload
from server.domain.geometry import LineSegment, Point2D, Polygon
from server.domain.serialization import from_payload, to_payload
from server.domain.validation import ErcRule, evaluate_editor_board, validate_board
from server.domain.zone_fill import filled_zones


class ConnectivityValidationTests(unittest.TestCase):
    def board(self):
        self.layer = Layer(uuid.uuid4(), 0, "F.Cu", LayerKind.COPPER_SIGNAL)
        return Board(uuid.uuid4(), "test", Polygon((Point2D(0, 0), Point2D(10_000_000, 0), Point2D(10_000_000, 10_000_000), Point2D(0, 10_000_000))), [self.layer])

    def terminal(self, net_id, x):
        return PadTerminal(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), net_id, Point2D(x, 1_000_000), (self.layer.id,), 150_000)

    def test_detects_open_logical_net(self):
        board = self.board(); net = Net(uuid.uuid4(), "LED")
        left, right = self.terminal(net.id, 1_000_000), self.terminal(net.id, 5_000_000)
        board.nets = [Net(net.id, net.name, (left.id, right.id))]; board.terminals = [left, right]
        self.assertIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])

    def test_repeated_physical_pads_share_internal_pin_but_not_other_pins_or_components(self):
        board = self.board()
        signal = Net(uuid.uuid4(), "SIGNAL")
        left = self.terminal(signal.id, 1_000_000)
        right = replace(self.terminal(signal.id, 5_000_000), component_id=left.component_id, pin_id=left.pin_id)
        board.terminals = [left, right]
        board.nets = [replace(signal, terminal_ids=(left.id, right.id))]
        self.assertEqual(analyze_connectivity(board).issues, ())
        # The same pin ID on another instance must remain a separate circuit.
        board.terminals[1] = replace(right, component_id=uuid.uuid4())
        self.assertIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])
        board.terminals[1] = replace(right, pin_id=uuid.uuid4())
        self.assertIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])

    def test_different_nets_on_internally_connected_pads_report_a_short(self):
        board = self.board()
        ground, power = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        left = self.terminal(ground.id, 1_000_000)
        right = replace(self.terminal(power.id, 5_000_000), component_id=left.component_id, pin_id=left.pin_id)
        board.terminals = [left, right]
        board.nets = [replace(ground, terminal_ids=(left.id,)), replace(power, terminal_ids=(right.id,))]
        issues = analyze_connectivity(board).issues
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].code, "short_nets")
        self.assertEqual(set(issues[0].net_ids), {ground.id, power.id})

    def test_repeated_pad_output_is_one_driver_and_one_required_logical_pin(self):
        board = self.board()
        net = Net(uuid.uuid4(), "POWER")
        pin = PinDefinition(uuid.uuid4(), "1", electrical_type=PinElectricalType.POWER_OUT, required=True)
        definition = ComponentDefinition(uuid.uuid4(), "power-output", (pin,))
        component = ComponentInstance(uuid.uuid4(), definition.id, uuid.uuid4(), "U1", Point2D(1_000_000, 1_000_000))
        left = replace(self.terminal(net.id, 1_000_000), component_id=component.id, pin_id=pin.id)
        right = replace(self.terminal(net.id, 5_000_000), component_id=component.id, pin_id=pin.id)
        board.component_definitions, board.components = [definition], [component]
        board.nets, board.terminals = [replace(net, terminal_ids=(left.id, right.id))], [left, right]
        self.assertEqual(ErcRule().evaluate(board), [])
        board.terminals[1] = replace(right, net_id=None)
        self.assertEqual(ErcRule().evaluate(board), [])
        board.components.append(replace(component, id=uuid.uuid4(), reference="U2"))
        board.terminals.append(replace(right, id=uuid.uuid4(), component_id=board.components[1].id))
        self.assertIn("conflicting_power_outputs", [issue.message_code for issue in ErcRule().evaluate(board)])

    def test_copper_width_connects_pad_and_trace_without_centerline_overlap(self):
        board = self.board(); net = Net(uuid.uuid4(), "LED")
        left, right = self.terminal(net.id, 1_000_000), self.terminal(net.id, 2_000_000)
        board.nets = [Net(net.id, net.name, (left.id, right.id))]; board.terminals = [left, right]
        trace = Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(1_200_000, 1_000_000), Point2D(2_000_000, 1_000_000)),))
        board.traces = [trace]
        result = analyze_connectivity(board)
        self.assertNotIn("open_net", [issue.code for issue in result.issues])
        self.assertTrue(any({left.id, right.id, trace.id}.issubset(island) for island in result.islands))
        self.assertTrue(any({str(left.id), str(right.id), str(trace.id)}.issubset(set(island)) for island in connectivity_payload(board)["islands"]))

    def test_zone_fill_connects_same_net_pads_without_adding_false_shorts(self):
        board = self.board(); net, foreign = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        left, right = self.terminal(net.id, 2_000_000), self.terminal(net.id, 8_000_000)
        blocker = self.terminal(foreign.id, 5_000_000)
        board.nets = [Net(net.id, net.name, (left.id, right.id)), foreign]
        board.terminals = [left, right, blocker]
        board.zones = [Zone(uuid.uuid4(), net.id, (self.layer.id,), Polygon((Point2D(1_000_000, 500_000), Point2D(9_000_000, 500_000), Point2D(9_000_000, 2_000_000), Point2D(1_000_000, 2_000_000))))]
        result = analyze_connectivity(board)
        self.assertNotIn("open_net", [issue.code for issue in result.issues])
        self.assertNotIn("short_nets", [issue.code for issue in result.issues])
        self.assertTrue(any({left.id, right.id}.issubset(island) for island in result.islands))
        self.assertFalse(any({blocker.id, left.id}.issubset(island) for island in result.islands))

    def test_editor_evaluation_reuses_one_fill_for_issues_and_response(self):
        board = self.board(); ground, power = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        board.nets = [ground, power]
        board.zones = [Zone(uuid.uuid4(), ground.id, (self.layer.id,), Polygon((Point2D(1_000_000, 1_000_000), Point2D(9_000_000, 1_000_000), Point2D(9_000_000, 9_000_000), Point2D(1_000_000, 9_000_000))))]
        board.terminals = [replace(self.terminal(power.id, 5_000_000), position=Point2D(5_000_000, 5_000_000))]
        expected_report, expected_payload = validate_board(board), connectivity_payload(board)
        with patch("server.domain.validation.filled_zones", wraps=filled_zones) as fill:
            report, payload = evaluate_editor_board(board)
        self.assertEqual(fill.call_count, 1)
        self.assertEqual(report, expected_report)
        self.assertEqual(payload, expected_payload)

    def test_zone_hole_and_keepout_split_fill_into_distinct_islands(self):
        board = self.board(); net = Net(uuid.uuid4(), "GND")
        left, right = self.terminal(net.id, 2_000_000), self.terminal(net.id, 8_000_000)
        board.nets = [Net(net.id, net.name, (left.id, right.id))]; board.terminals = [left, right]
        board.zones = [Zone(uuid.uuid4(), net.id, (self.layer.id,), Polygon((Point2D(1_000_000, 500_000), Point2D(9_000_000, 500_000), Point2D(9_000_000, 1_500_000), Point2D(1_000_000, 1_500_000))))]
        wall = Polygon((Point2D(4_500_000, 400_000), Point2D(5_500_000, 400_000), Point2D(5_500_000, 1_600_000), Point2D(4_500_000, 1_600_000)))
        board.keepouts = [Keepout(uuid.uuid4(), (self.layer.id,), wall)]
        pieces = filled_zones(board)
        self.assertEqual(len(pieces), 2)
        self.assertIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])
        payload = connectivity_payload(board)
        self.assertEqual(len(payload["zone_fills"]), 2)
        self.assertEqual({fill["id"] for fill in payload["zone_fills"]}, {str(piece.id) for piece in pieces})
        self.assertEqual(payload, connectivity_payload(board), "Derived fill and island IDs must be deterministic")

    def test_zone_fill_observes_cutout_and_board_edge_clearance(self):
        board = self.board(); net = Net(uuid.uuid4(), "GND"); board.nets = [net]
        board.cutouts = [Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))]
        board.zones = [Zone(uuid.uuid4(), net.id, (self.layer.id,), Polygon((Point2D(100_000, 100_000), Point2D(9_900_000, 100_000), Point2D(9_900_000, 9_900_000), Point2D(100_000, 9_900_000))))]
        pieces = filled_zones(board)
        self.assertEqual(len(pieces), 1)
        self.assertGreaterEqual(pieces[0].geometry.bounds[0], 0.25)
        self.assertFalse(pieces[0].geometry.intersects(Point(5, 5)))

    def test_zone_spatial_query_includes_remote_copper_with_net_class_clearance(self):
        board = self.board()
        ground, power = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        high_clearance = NetClass(uuid.uuid4(), "High voltage", 200_000, 1_500_000, 700_000, 300_000)
        board.nets = [ground, replace(power, class_id=high_clearance.id)]
        board.net_classes = [high_clearance]
        board.terminals = [replace(self.terminal(power.id, 5_000_000), position=Point2D(5_000_000, 2_000_000), radius_nm=200_000)]
        board.zones = [Zone(uuid.uuid4(), ground.id, (self.layer.id,), Polygon((Point2D(1_000_000, 1_000_000), Point2D(4_000_000, 1_000_000), Point2D(4_000_000, 4_000_000), Point2D(1_000_000, 4_000_000))))]
        pieces = filled_zones(board)
        self.assertEqual(len(pieces), 1)
        self.assertFalse(pieces[0].geometry.covers(Point(3.5, 2)))
        self.assertTrue(pieces[0].geometry.covers(Point(3, 2)))

    def test_zone_priority_and_clearance_prevent_overlapping_foreign_pours(self):
        board = self.board(); ground, power = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        board.nets = [ground, power]
        outline = Polygon((Point2D(1_000_000, 1_000_000), Point2D(9_000_000, 1_000_000), Point2D(9_000_000, 9_000_000), Point2D(1_000_000, 9_000_000)))
        high = Zone(uuid.uuid4(), ground.id, (self.layer.id,), outline, priority=10)
        low = Zone(uuid.uuid4(), power.id, (self.layer.id,), outline, priority=0)
        board.zones = [low, high]
        pieces = filled_zones(board)
        self.assertEqual({piece.net_id for piece in pieces}, {ground.id})
        self.assertNotIn("short_nets", [issue.code for issue in analyze_connectivity(board).issues])
        board.zones = [replace(low, outline=Polygon((Point2D(8_000_000, 1_000_000), Point2D(9_000_000, 1_000_000), Point2D(9_000_000, 9_000_000), Point2D(8_000_000, 9_000_000)))), replace(high, outline=Polygon((Point2D(1_000_000, 1_000_000), Point2D(8_200_000, 1_000_000), Point2D(8_200_000, 9_000_000), Point2D(1_000_000, 9_000_000))))]
        pieces = filled_zones(board)
        self.assertEqual({piece.net_id for piece in pieces}, {ground.id, power.id})
        self.assertGreaterEqual(min(piece.geometry.distance(next(other.geometry for other in pieces if other.net_id == ground.id)) for piece in pieces if piece.net_id == power.id), board.constraints.min_clearance_nm / 1_000_000)

    def test_overlapping_zone_holes_and_non_copper_layers_are_structural_errors(self):
        board = self.board(); net = Net(uuid.uuid4(), "GND"); board.nets = [net]
        edge = Layer(uuid.uuid4(), 1, "Edge.Cuts", LayerKind.EDGE); board.layers.append(edge)
        outline = Polygon((Point2D(1_000_000, 1_000_000), Point2D(9_000_000, 1_000_000), Point2D(9_000_000, 9_000_000), Point2D(1_000_000, 9_000_000)))
        first = Polygon((Point2D(2_000_000, 2_000_000), Point2D(5_000_000, 2_000_000), Point2D(5_000_000, 5_000_000), Point2D(2_000_000, 5_000_000)))
        second = Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))
        board.zones = [Zone(uuid.uuid4(), net.id, (edge.id,), outline, (first, second))]
        codes = {issue.message_code for issue in validate_board(board).violations}
        self.assertIn("invalid_zone_layer_reference", codes)
        self.assertIn("invalid_zone_hole", codes)
        self.assertEqual(filled_zones(board), ())

    def test_multilayer_zone_only_connects_layers_through_a_via(self):
        board = self.board(); back = Layer(uuid.uuid4(), 1, "B.Cu", LayerKind.COPPER_SIGNAL); board.layers.append(back)
        net = Net(uuid.uuid4(), "GND")
        front_pad = self.terminal(net.id, 2_000_000)
        back_pad = replace(self.terminal(net.id, 8_000_000), layer_ids=(back.id,))
        board.nets = [Net(net.id, net.name, (front_pad.id, back_pad.id))]; board.terminals = [front_pad, back_pad]
        board.zones = [Zone(uuid.uuid4(), net.id, (self.layer.id, back.id), Polygon((Point2D(1_000_000, 500_000), Point2D(9_000_000, 500_000), Point2D(9_000_000, 1_500_000), Point2D(1_000_000, 1_500_000))))]
        self.assertIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 1_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, back.id)]
        self.assertNotIn("open_net", [issue.code for issue in analyze_connectivity(board).issues])

    def test_short_issue_references_canonical_zone_not_derived_piece(self):
        board = self.board(); ground, power = Net(uuid.uuid4(), "GND"), Net(uuid.uuid4(), "VCC")
        board.nets = [ground, power]
        zone = Zone(uuid.uuid4(), ground.id, (self.layer.id,), Polygon((Point2D(1_000_000, 500_000), Point2D(9_000_000, 500_000), Point2D(9_000_000, 1_500_000), Point2D(1_000_000, 1_500_000))))
        board.zones = [zone]
        board.traces = [Trace(uuid.uuid4(), ground.id, self.layer.id, 200_000, (LineSegment(Point2D(2_000_000, 1_000_000), Point2D(3_000_000, 1_000_000)),))]
        board.terminals = [replace(self.terminal(power.id, 2_100_000), position=Point2D(2_100_000, 1_000_000))]
        short = next(issue for issue in analyze_connectivity(board).issues if issue.code == "short_nets")
        self.assertIn(zone.id, short.entity_ids)
        self.assertFalse(set(short.entity_ids) & {piece.id for piece in filled_zones(board)})

    def test_detects_net_terminal_mapping_mismatch(self):
        board = self.board(); net = Net(uuid.uuid4(), "LED")
        terminal = self.terminal(net.id, 1_000_000)
        board.nets = [net]; board.terminals = [terminal]
        self.assertIn("net_terminal_mapping_mismatch", [item.message_code for item in validate_board(board).violations])

    def test_detects_short_and_clearance(self):
        board = self.board(); left, right = Net(uuid.uuid4(), "VCC"), Net(uuid.uuid4(), "GND")
        board.nets = [left, right]
        board.traces = [Trace(uuid.uuid4(), left.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 1_000_000), Point2D(5_000_000, 1_000_000)),)), Trace(uuid.uuid4(), right.id, self.layer.id, 200_000, (LineSegment(Point2D(3_000_000, 0), Point2D(3_000_000, 2_000_000)),))]
        report = validate_board(board)
        self.assertIn("short_nets", [item.message_code for item in report.violations])
        self.assertIn("copper_clearance_too_small", [item.message_code for item in report.violations])

    def test_detects_copper_to_edge_clearance(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.traces = [Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(100_000, 1_000_000), Point2D(2_000_000, 1_000_000)),))]
        self.assertIn("copper_to_edge_clearance_too_small", [item.message_code for item in validate_board(board).violations])

    def test_keepouts_detect_crossing_width_vias_and_pads_on_covered_layers(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        back = Layer(uuid.uuid4(), 1, "B.Cu", LayerKind.COPPER_SIGNAL); board.layers.append(back)
        polygon = Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))
        board.keepouts = [Keepout(uuid.uuid4(), (self.layer.id,), polygon)]
        crossing = Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(3_000_000, 5_000_000), Point2D(7_000_000, 5_000_000)),))
        near_edge = Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(3_000_000, 3_950_000), Point2D(7_000_000, 3_950_000)),))
        back_only = Trace(uuid.uuid4(), net.id, back.id, 200_000, crossing.segments)
        via = Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, back.id)
        pad = self.terminal(net.id, 5_000_000)
        pad = replace(pad, position=Point2D(5_000_000, 5_000_000))
        board.traces = [crossing, near_edge, back_only]; board.vias = [via]; board.terminals = [pad]
        offenders = {item.entity_ids[0] for item in validate_board(board).violations if item.message_code == "keepout_violation"}
        self.assertEqual(offenders, {crossing.id, near_edge.id, via.id, pad.id})

    def test_keepout_zone_hole_excludes_copper_fully_inside_it(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        outline = Polygon((Point2D(3_000_000, 3_000_000), Point2D(7_000_000, 3_000_000), Point2D(7_000_000, 7_000_000), Point2D(3_000_000, 7_000_000)))
        hole = Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))
        board.zones = [Zone(uuid.uuid4(), None, (self.layer.id,), outline, (hole,), keepout=True)]
        inside_hole = Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(4_500_000, 5_000_000), Point2D(5_500_000, 5_000_000)),))
        crossing_hole = Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(3_500_000, 5_000_000), Point2D(6_500_000, 5_000_000)),))
        board.traces = [inside_hole, crossing_hole]
        offenders = {item.entity_ids[0] for item in validate_board(board).violations if item.message_code == "keepout_violation"}
        self.assertEqual(offenders, {crossing_hole.id})

    def test_keepout_rejects_missing_or_non_copper_layers_and_invalid_geometry(self):
        board = self.board()
        edge = Layer(uuid.uuid4(), 1, "Edge.Cuts", LayerKind.EDGE); board.layers.append(edge)
        valid = Polygon((Point2D(2_000_000, 2_000_000), Point2D(3_000_000, 2_000_000), Point2D(3_000_000, 3_000_000), Point2D(2_000_000, 3_000_000)))
        outside = Polygon((Point2D(9_000_000, 2_000_000), Point2D(11_000_000, 2_000_000), Point2D(11_000_000, 3_000_000), Point2D(9_000_000, 3_000_000)))
        bowtie = Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000), Point2D(6_000_000, 4_000_000)))
        invalid_layers = Keepout(uuid.uuid4(), (self.layer.id, edge.id, uuid.uuid4()), valid)
        invalid_geometry = Keepout(uuid.uuid4(), (self.layer.id,), outside)
        self_intersecting = Keepout(uuid.uuid4(), (self.layer.id,), bowtie)
        board.keepouts = [invalid_layers, invalid_geometry, self_intersecting]
        issues = {(item.message_code, item.entity_ids[0]) for item in validate_board(board).violations}
        self.assertIn(("invalid_keepout_layer_reference", invalid_layers.id), issues)
        self.assertIn(("invalid_keepout_geometry", invalid_geometry.id), issues)
        self.assertIn(("invalid_keepout_geometry", self_intersecting.id), issues)

    def test_keepout_cannot_enclose_a_board_cutout(self):
        board = self.board()
        board.cutouts = [Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))]
        surrounding = Polygon((Point2D(3_000_000, 3_000_000), Point2D(7_000_000, 3_000_000), Point2D(7_000_000, 7_000_000), Point2D(3_000_000, 7_000_000)))
        board.keepouts = [Keepout(uuid.uuid4(), (self.layer.id,), surrounding)]
        self.assertIn("invalid_keepout_geometry", [item.message_code for item in validate_board(board).violations])

    def test_keepout_survives_canonical_round_trip(self):
        board = self.board()
        geometry = Polygon((Point2D(2_000_000, 2_000_000), Point2D(3_000_000, 2_000_000), Point2D(3_000_000, 3_000_000), Point2D(2_000_000, 3_000_000)))
        board.keepouts = [Keepout(uuid.uuid4(), (self.layer.id,), geometry)]
        restored = from_payload(to_payload(board))
        self.assertEqual(restored.keepouts, board.keepouts)
        self.assertNotIn("invalid_keepout_geometry", [item.message_code for item in validate_board(restored).violations])

    def test_detects_trace_on_non_copper_layer(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        edge = Layer(uuid.uuid4(), 1, "Edge.Cuts", LayerKind.EDGE); board.layers.append(edge)
        board.traces = [Trace(uuid.uuid4(), net.id, edge.id, 200_000, (LineSegment(Point2D(1_000_000, 1_000_000), Point2D(2_000_000, 1_000_000)),))]
        self.assertIn("invalid_trace_layer", [item.message_code for item in validate_board(board).violations])

    def test_detects_via_on_non_copper_layer(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        edge = Layer(uuid.uuid4(), 1, "Edge.Cuts", LayerKind.EDGE); board.layers.append(edge)
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, edge.id)]
        self.assertIn("invalid_via_layer", [item.message_code for item in validate_board(board).violations])

    def test_detects_same_layer_or_unsupported_via_span(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.BLIND, 700_000, 300_000, self.layer.id, self.layer.id)]
        self.assertIn("invalid_via_span", [item.message_code for item in validate_board(board).violations])

    def test_uses_net_class_width_for_trace_drc(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); net_class = NetClass(uuid.uuid4(), "Power", 500_000, 250_000, 700_000, 300_000)
        board.nets = [replace(net, class_id=net_class.id)]; board.net_classes = [net_class]
        board.traces = [Trace(uuid.uuid4(), net.id, self.layer.id, 250_000, (LineSegment(Point2D(1_000_000, 1_000_000), Point2D(2_000_000, 1_000_000)),))]
        issue = next(item for item in validate_board(board).violations if item.message_code == "trace_too_thin")
        self.assertEqual(issue.required_value_nm, 500_000)

    def test_uses_net_class_clearance_for_trace_drc(self):
        board = self.board(); left, right = Net(uuid.uuid4(), "VCC"), Net(uuid.uuid4(), "GND"); net_class = NetClass(uuid.uuid4(), "HighVoltage", 250_000, 1_000_000, 700_000, 300_000)
        board.nets = [replace(left, class_id=net_class.id), right]; board.net_classes = [net_class]
        board.traces = [Trace(uuid.uuid4(), left.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 1_000_000), Point2D(5_000_000, 1_000_000)),)), Trace(uuid.uuid4(), right.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 1_500_000), Point2D(5_000_000, 1_500_000)),))]
        issue = next(item for item in validate_board(board).violations if item.message_code == "copper_clearance_too_small")
        self.assertEqual(issue.required_value_nm, 1_000_000)

    def test_trace_clearance_covers_different_and_unassigned_pads(self):
        board = self.board(); signal, other = Net(uuid.uuid4(), "SIGNAL"), Net(uuid.uuid4(), "OTHER")
        board.nets = [signal, other]
        foreign = self.terminal(other.id, 2_000_000)
        unassigned = self.terminal(None, 4_000_000)
        same_net = self.terminal(signal.id, 6_000_000)
        board.terminals = [foreign, unassigned, same_net]
        board.traces = [Trace(uuid.uuid4(), signal.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 1_300_000), Point2D(7_000_000, 1_300_000)),))]
        conflicts = [item for item in validate_board(board).violations if item.human_message.startswith("Trace-to-pad")]
        self.assertEqual({item.entity_ids[1] for item in conflicts}, {foreign.id, unassigned.id})

    def test_pad_to_pad_clearance_covers_unassigned_copper(self):
        board = self.board(); signal = Net(uuid.uuid4(), "SIGNAL"); board.nets = [signal]
        first = self.terminal(signal.id, 2_000_000)
        second = self.terminal(None, 2_300_000)
        board.terminals = [first, second]
        self.assertTrue(any(item.human_message.startswith("Pad-to-pad") for item in validate_board(board).violations))

    def test_pad_clearance_respects_net_class_rule(self):
        board = self.board(); signal, other = Net(uuid.uuid4(), "SIGNAL"), Net(uuid.uuid4(), "OTHER")
        net_class = NetClass(uuid.uuid4(), "HighVoltage", 200_000, 1_000_000, 700_000, 300_000)
        board.nets = [replace(signal, class_id=net_class.id), other]; board.net_classes = [net_class]
        board.terminals = [self.terminal(other.id, 2_000_000)]
        board.traces = [Trace(uuid.uuid4(), signal.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 2_000_000), Point2D(3_000_000, 2_000_000)),))]
        conflict = next(item for item in validate_board(board).violations if item.human_message.startswith("Trace-to-pad"))
        self.assertEqual(conflict.required_value_nm, 1_000_000)

    def test_via_clearance_covers_pads_and_other_vias(self):
        board = self.board(); back = Layer(uuid.uuid4(), 1, "B.Cu", LayerKind.COPPER_SIGNAL); board.layers.append(back)
        signal, other = Net(uuid.uuid4(), "SIGNAL"), Net(uuid.uuid4(), "OTHER"); board.nets = [signal, other]
        terminal = self.terminal(other.id, 5_500_000); board.terminals = [terminal]
        board.vias = [Via(uuid.uuid4(), signal.id, Point2D(5_000_000, 1_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, back.id), Via(uuid.uuid4(), other.id, Point2D(5_600_000, 1_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, back.id)]
        messages = {item.human_message for item in validate_board(board).violations}
        self.assertTrue(any(message.startswith("Via-to-pad") for message in messages))
        self.assertTrue(any(message.startswith("Via-to-via") for message in messages))

    def test_uses_net_class_via_dimensions_for_drc(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); net_class = NetClass(uuid.uuid4(), "Power", 250_000, 250_000, 800_000, 400_000)
        board.nets = [replace(net, class_id=net_class.id)]; board.net_classes = [net_class]
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, self.layer.id)]
        issues = {item.message_code: item for item in validate_board(board).violations}
        self.assertEqual(issues["via_diameter_too_small"].required_value_nm, 800_000)
        self.assertEqual(issues["via_drill_too_small"].required_value_nm, 400_000)

    def test_detects_copper_in_board_cutout(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.cutouts = [Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))]
        board.traces = [Trace(uuid.uuid4(), net.id, self.layer.id, 200_000, (LineSegment(Point2D(3_000_000, 5_000_000), Point2D(7_000_000, 5_000_000)),))]
        self.assertIn("copper_in_cutout", [item.message_code for item in validate_board(board).violations])

    def test_detects_via_in_board_cutout(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.cutouts = [Polygon((Point2D(4_000_000, 4_000_000), Point2D(6_000_000, 4_000_000), Point2D(6_000_000, 6_000_000), Point2D(4_000_000, 6_000_000)))]
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, self.layer.id)]
        self.assertIn("via_in_cutout", [item.message_code for item in validate_board(board).violations])

    def test_detects_cutout_touching_board_edge(self):
        board = self.board()
        board.cutouts = [Polygon((Point2D(0, 4_000_000), Point2D(2_000_000, 4_000_000), Point2D(2_000_000, 6_000_000), Point2D(0, 6_000_000)))]
        self.assertIn("cutout_outside_outline", [item.message_code for item in validate_board(board).violations])

    def test_detects_zone_with_missing_net(self):
        board = self.board()
        board.zones = [Zone(uuid.uuid4(), uuid.uuid4(), (self.layer.id,), Polygon((Point2D(1_000_000, 1_000_000), Point2D(3_000_000, 1_000_000), Point2D(3_000_000, 3_000_000), Point2D(1_000_000, 3_000_000))))]
        self.assertIn("invalid_zone_net_reference", [item.message_code for item in validate_board(board).violations])

    def test_detects_broken_component_terminal_mapping(self):
        board = self.board(); terminal = self.terminal(None, 1_000_000); board.terminals = [terminal]
        self.assertIn("invalid_pad_mapping", [item.message_code for item in validate_board(board).violations])

    def test_detects_invalid_pad_geometry(self):
        board = self.board(); terminal = self.terminal(None, 1_000_000)
        board.terminals = [replace(terminal, radius_nm=0, layer_ids=())]
        self.assertIn("invalid_pad_geometry", [item.message_code for item in validate_board(board).violations])

    def test_detects_component_outside_board(self):
        board = self.board()
        from server.domain.templates import rectangular_two_layer_board
        native = rectangular_two_layer_board("native", 10_000_000, 10_000_000)
        from server.domain.commands import apply_operations
        definition, footprint = native.component_definitions[0], native.footprint_definitions[0]
        native = apply_operations(native, [{"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 2_000_000, "y": 2_000_000}}}])
        native.components[0] = replace(native.components[0], position=Point2D(20_000_000, 20_000_000))
        self.assertIn("component_outside_board", [item.message_code for item in validate_board(native).violations])

    def test_detects_component_courtyard_overlap(self):
        from server.domain.commands import apply_operations
        from server.domain.templates import rectangular_two_layer_board
        native = rectangular_two_layer_board("native", 20_000_000, 20_000_000)
        definition, footprint = native.component_definitions[0], native.footprint_definitions[0]
        courtyard = Polygon((Point2D(-1_000_000, -1_000_000), Point2D(1_000_000, -1_000_000), Point2D(1_000_000, 1_000_000), Point2D(-1_000_000, 1_000_000)))
        native.footprint_definitions[0] = replace(footprint, courtyard=courtyard)
        operations = [{"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 5_000_000, "y": 5_000_000}}}, {"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R2", "position": {"x": 5_500_000, "y": 5_000_000}}}]
        native = apply_operations(native, operations)
        self.assertIn("courtyard_overlap", [item.message_code for item in validate_board(native).violations])

    def test_detects_duplicate_component_references(self):
        board = self.board(); from server.domain.templates import rectangular_two_layer_board
        native = rectangular_two_layer_board("native", 10_000_000, 10_000_000)
        from server.domain.commands import apply_operations
        definition, footprint = native.component_definitions[0], native.footprint_definitions[0]
        native = apply_operations(native, [{"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 2_000_000, "y": 2_000_000}}}])
        native.components.append(replace(native.components[0], id=uuid.uuid4()))
        self.assertIn("duplicate_component_reference", [item.message_code for item in validate_board(native).violations])

    def test_detects_insufficient_via_annular_ring(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 500_000, 350_000, self.layer.id, self.layer.id)]
        self.assertIn("annular_ring_too_small", [item.message_code for item in validate_board(board).violations])

    def test_detects_hole_to_hole_clearance(self):
        board = self.board(); net = Net(uuid.uuid4(), "VCC"); board.nets = [net]
        board.vias = [Via(uuid.uuid4(), net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, self.layer.id), Via(uuid.uuid4(), net.id, Point2D(5_500_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, self.layer.id)]
        self.assertIn("hole_to_hole_clearance_too_small", [item.message_code for item in validate_board(board).violations])

    def test_detects_via_to_track_clearance(self):
        board = self.board(); via_net, trace_net = Net(uuid.uuid4(), "VCC"), Net(uuid.uuid4(), "GND"); board.nets = [via_net, trace_net]
        board.vias = [Via(uuid.uuid4(), via_net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, self.layer.id)]
        board.traces = [Trace(uuid.uuid4(), trace_net.id, self.layer.id, 200_000, (LineSegment(Point2D(1_000_000, 5_400_000), Point2D(9_000_000, 5_400_000)),))]
        self.assertIn("copper_clearance_too_small", [item.message_code for item in validate_board(board).violations])

    def test_detects_via_to_track_clearance_on_inner_copper(self):
        board = self.board(); inner, back = Layer(uuid.uuid4(), 1, "In1.Cu", LayerKind.COPPER_SIGNAL), Layer(uuid.uuid4(), 2, "B.Cu", LayerKind.COPPER_SIGNAL)
        board.layers.extend([inner, back]); via_net, trace_net = Net(uuid.uuid4(), "VCC"), Net(uuid.uuid4(), "GND"); board.nets = [via_net, trace_net]
        board.vias = [Via(uuid.uuid4(), via_net.id, Point2D(5_000_000, 5_000_000), ViaType.THROUGH, 700_000, 300_000, self.layer.id, back.id)]
        board.traces = [Trace(uuid.uuid4(), trace_net.id, inner.id, 200_000, (LineSegment(Point2D(1_000_000, 5_400_000), Point2D(9_000_000, 5_400_000)),))]
        self.assertIn("copper_clearance_too_small", [item.message_code for item in validate_board(board).violations])
