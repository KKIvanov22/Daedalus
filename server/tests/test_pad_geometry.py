import unittest
import uuid
from dataclasses import replace

from server.domain.board import ComponentDefinition, ComponentInstance, FootprintDefinition, Net, PadDefinition, PadTerminal, PinDefinition, Trace
from server.domain.connectivity import analyze_connectivity
from server.domain.geometry import LineSegment, Point2D
from server.domain.pad_geometry import terminal_shapes
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import DrcRule
from server.domain.zone_fill import filled_zones


class PadGeometryTests(unittest.TestCase):
    def setUp(self):
        self.board = rectangular_two_layer_board("geometry", 30_000_000, 30_000_000)
        self.layer = self.board.layers[0].id
        self.net, self.other_net = uuid.uuid4(), uuid.uuid4()
        self.definition, self.footprint, self.component, self.pin, self.pad, self.terminal = (uuid.uuid4() for _ in range(6))
        self.board.component_definitions = [ComponentDefinition(self.definition, "test", (PinDefinition(self.pin, "1"),))]
        self.board.footprint_definitions = [FootprintDefinition(self.footprint, "test", (PadDefinition(self.pad, "1", Point2D(0, 0), 4_000_000, 1_000_000, (self.layer,), shape="rect"),))]
        self.board.components = [ComponentInstance(self.component, self.definition, self.footprint, "U1", Point2D(10_000_000, 10_000_000))]
        self.board.terminals = [PadTerminal(self.terminal, self.component, self.pin, self.pad, self.net, Point2D(10_000_000, 10_000_000), (self.layer,), 2_000_000)]
        self.board.nets = [Net(self.net, "A", (self.terminal,)), Net(self.other_net, "B")]

    def trace(self, x0, y0, x1, y1, *, same_net=False):
        track = Trace(uuid.uuid4(), self.net if same_net else self.other_net, self.layer, 200_000, (LineSegment(Point2D(x0, y0), Point2D(x1, y1)),))
        self.board.traces = [track]
        return track

    def test_does_not_connect_or_flag_clearance_in_empty_circle_envelope(self):
        trace = self.trace(9_000_000, 11_000_000, 11_000_000, 11_000_000)
        analysis = analyze_connectivity(self.board)
        self.assertFalse(any(self.terminal in island and trace.id in island for island in analysis.islands))
        self.assertFalse(any(item.message_code == "copper_clearance_too_small" for item in DrcRule().evaluate(self.board)))

    def test_flipping_an_smd_component_updates_its_copper_side(self):
        from server.domain.commands import apply_operation
        operation = {"type": "flip_component", "payload": {"component_id": str(self.component)}}
        flipped = apply_operation(self.board, operation)
        self.assertEqual(flipped.terminals[0].layer_ids, (next(layer.id for layer in self.board.layers if layer.name == "B.Cu"),))
        self.assertEqual(apply_operation(flipped, operation).terminals[0].layer_ids, (self.layer,))

    def test_connects_at_rectangle_corner_outside_old_circle(self):
        footprint = self.board.footprint_definitions[0]
        self.board.footprint_definitions = [replace(footprint, pads=(replace(footprint.pads[0], size_y_nm=4_000_000),))]
        trace = self.trace(11_800_000, 11_800_000, 14_000_000, 14_000_000, same_net=True)
        self.assertTrue(any(self.terminal in island and trace.id in island for island in analyze_connectivity(self.board).islands))

    def test_rotated_oval_uses_actual_extent_for_clearance(self):
        footprint = self.board.footprint_definitions[0]
        self.board.footprint_definitions = [replace(footprint, pads=(replace(footprint.pads[0], shape="oval", rotation_degrees=90),))]
        self.trace(10_650_000, 9_000_000, 10_650_000, 11_000_000)
        findings = DrcRule().evaluate(self.board)
        self.assertTrue(any(item.message_code == "copper_clearance_too_small" for item in findings))
        self.assertEqual(terminal_shapes(self.board)[self.terminal].bounds, (9.5, 8.0, 10.5, 12.0))

    def test_bottom_flip_changes_pad_angle_before_component_rotation(self):
        footprint = self.board.footprint_definitions[0]
        self.board.footprint_definitions = [replace(footprint, pads=(replace(footprint.pads[0], rotation_degrees=30),))]
        component = self.board.components[0]
        self.board.components = [replace(component, rotation_degrees=30)]
        top = terminal_shapes(self.board)[self.terminal].bounds
        self.board.components = [replace(component, rotation_degrees=30, side="bottom")]
        bottom = terminal_shapes(self.board)[self.terminal].bounds
        self.assertGreater(top[3] - top[1], 3)
        self.assertAlmostEqual(bottom[3] - bottom[1], 1)

    def test_zone_clearance_uses_rectangle_instead_of_terminal_radius(self):
        from server.domain.board import Zone
        from server.domain.geometry import Polygon
        outline = Polygon((Point2D(5_000_000, 5_000_000), Point2D(15_000_000, 5_000_000), Point2D(15_000_000, 15_000_000), Point2D(5_000_000, 15_000_000)))
        self.board.zones = [Zone(uuid.uuid4(), self.other_net, (self.layer,), outline)]
        from shapely.geometry import Point
        pieces = filled_zones(self.board)
        self.assertTrue(any(piece.geometry.contains(Point(10, 11)) for piece in pieces))
        self.assertFalse(any(piece.geometry.contains(Point(11.9, 10)) for piece in pieces))


if __name__ == "__main__":
    unittest.main()
