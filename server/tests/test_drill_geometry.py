import unittest
import uuid
from dataclasses import replace

from shapely.geometry import Point

from server.domain.board import ComponentDefinition, ComponentInstance, FootprintDefinition, Net, NetClass, PadDefinition, PinDefinition, Trace, Via, ViaType, Zone
from server.domain.commands import _component_terminals
from server.domain.drill_geometry import board_drills
from server.domain.geometry import LineSegment, Point2D, Polygon
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import DrillRule
from server.domain.zone_fill import filled_zones


class DrillGeometryTests(unittest.TestCase):
    def setUp(self):
        self.board = rectangular_two_layer_board("drills", 30_000_000, 30_000_000)
        self.copper = tuple(layer.id for layer in self.board.layers if layer.name.endswith(".Cu"))

    def pad(self, number="", x=0, y=0, drill=1_000_000, size=2_000_000, plated=False):
        return PadDefinition(uuid.uuid4(), number, Point2D(x, y), size, size, self.copper if plated else (), drill, number, plated=plated)

    def package(self, pads, *, side="top", rotation=0, position=Point2D(10_000_000, 10_000_000)):
        definition = ComponentDefinition(uuid.uuid4(), "drill-fixture", tuple(PinDefinition(uuid.uuid4(), number) for number in sorted({pad.number for pad in pads if pad.copper_layer_ids})))
        footprint = FootprintDefinition(uuid.uuid4(), "drill-fixture", tuple(pads))
        component = ComponentInstance(uuid.uuid4(), definition.id, footprint.id, "H1", position, rotation, side)
        self.board.component_definitions.append(definition); self.board.footprint_definitions.append(footprint); self.board.components.append(component)
        self.board.terminals.extend(_component_terminals(self.board, component))
        return component

    def test_non_plated_hole_has_no_terminal_but_follows_bottom_side_and_rotation(self):
        component = self.package([self.pad(x=2_000_000, y=1_000_000)], side="bottom", rotation=90)
        drill, = board_drills(self.board)
        self.assertEqual(drill.position, Point2D(9_000_000, 8_000_000))
        self.assertEqual(drill.owner_id, component.id)
        self.assertEqual(drill.layer_ids, self.copper)
        self.assertEqual(self.board.terminals, [])

    def test_package_minimum_drill_and_actual_custom_annulus_are_checked(self):
        custom = replace(self.pad("2", x=3_000_000, drill=500_000, plated=True), shape="custom", custom_outline=(Point2D(-300_000, -1_000_000), Point2D(300_000, -1_000_000), Point2D(300_000, 1_000_000), Point2D(-300_000, 1_000_000)))
        self.package([self.pad("1", drill=100_000, plated=True), custom])
        findings = DrillRule().evaluate(self.board)
        self.assertIn("drill_too_small", [item.message_code for item in findings])
        ring = next(item for item in findings if item.message_code == "annular_ring_too_small")
        self.assertEqual(ring.measured_value_nm, 50_000)
        self.assertEqual(ring.required_value_nm, 100_000)

    def test_component_holes_and_vias_participate_in_one_hole_clearance_check(self):
        component = self.package([self.pad(), self.pad(x=1_100_000)])
        net = Net(uuid.uuid4(), "SIGNAL"); self.board.nets = [net]
        via = Via(uuid.uuid4(), net.id, Point2D(11_100_000, 10_900_000), ViaType.THROUGH, 900_000, 600_000, *self.copper)
        self.board.vias = [via]
        findings = [item for item in DrillRule().evaluate(self.board) if item.message_code == "hole_to_hole_clearance_too_small"]
        self.assertTrue(any(item.entity_ids == (component.id,) for item in findings))
        self.assertTrue(any(via.id in item.entity_ids and component.id in item.entity_ids for item in findings))

    def test_non_plated_holes_check_tracks_pads_and_vias_on_both_copper_sides(self):
        self.package([self.pad(drill=2_000_000), self.pad("1", x=1_500_000, size=1_400_000, drill=600_000, plated=True)])
        net = Net(uuid.uuid4(), "SIGNAL"); self.board.nets = [net]
        track = Trace(uuid.uuid4(), net.id, self.copper[1], 200_000, (LineSegment(Point2D(9_000_000, 10_000_000), Point2D(11_000_000, 10_000_000)),))
        via = Via(uuid.uuid4(), net.id, Point2D(8_500_000, 10_000_000), ViaType.THROUGH, 900_000, 600_000, *self.copper)
        self.board.traces, self.board.vias = [track], [via]
        findings = [item for item in DrillRule().evaluate(self.board) if item.message_code == "copper_to_hole_clearance_too_small"]
        self.assertEqual({item.entity_ids[0] for item in findings}, {track.id, via.id, self.board.terminals[0].id})

    def test_non_plated_clearance_uses_the_copper_net_class(self):
        self.package([self.pad(drill=2_000_000)])
        net_class = NetClass(uuid.uuid4(), "Wide clearance", 200_000, 1_000_000, 900_000, 400_000)
        net = Net(uuid.uuid4(), "POWER", class_id=net_class.id)
        self.board.nets, self.board.net_classes = [net], [net_class]
        self.board.traces = [Trace(uuid.uuid4(), net.id, self.copper[0], 200_000, (LineSegment(Point2D(12_000_000, 9_000_000), Point2D(12_000_000, 11_000_000)),))]
        finding = next(item for item in DrillRule().evaluate(self.board) if item.message_code == "copper_to_hole_clearance_too_small")
        self.assertEqual(finding.required_value_nm, 1_000_000)
        self.assertEqual(finding.measured_value_nm, 900_000)

    def test_copper_pours_clear_mechanical_holes_on_every_copper_layer(self):
        self.package([self.pad(drill=2_000_000)])
        net_class = NetClass(uuid.uuid4(), "Wide clearance", 200_000, 800_000, 900_000, 400_000)
        net = Net(uuid.uuid4(), "GND", class_id=net_class.id)
        self.board.nets, self.board.net_classes = [net], [net_class]
        outline = Polygon((Point2D(2_000_000, 2_000_000), Point2D(28_000_000, 2_000_000), Point2D(28_000_000, 28_000_000), Point2D(2_000_000, 28_000_000)))
        self.board.zones = [Zone(uuid.uuid4(), net.id, self.copper, outline, clearance_nm=200_000)]
        pieces = filled_zones(self.board)
        self.assertEqual(len(pieces), 2)
        for piece in pieces:
            self.assertFalse(piece.geometry.covers(Point(10, 10)))
            self.assertGreater(piece.geometry.distance(Point(10, 10)), 1.799)
            self.assertTrue(piece.geometry.covers(Point(12, 10)))

    def test_mechanical_drill_extent_is_checked_against_edges_and_cutouts(self):
        self.package([self.pad(drill=3_000_000)], position=Point2D(1_000_000, 10_000_000))
        self.assertIn("drill_outside_board", [item.message_code for item in DrillRule().evaluate(self.board)])
        self.board.components.clear()
        self.package([self.pad()])
        self.board.cutouts = [Polygon((Point2D(9_000_000, 9_000_000), Point2D(11_000_000, 9_000_000), Point2D(11_000_000, 11_000_000), Point2D(9_000_000, 11_000_000)))]
        self.assertIn("drill_outside_board", [item.message_code for item in DrillRule().evaluate(self.board)])

    def test_coincident_identical_pad_drills_describe_one_physical_hole(self):
        self.package([self.pad(), self.pad()])
        self.assertNotIn("hole_to_hole_clearance_too_small", [item.message_code for item in DrillRule().evaluate(self.board)])

    def test_every_bundled_physical_package_passes_default_drill_constraints(self):
        self.board = rectangular_two_layer_board("gallery", 500_000_000, 500_000_000)
        for index, (definition, footprint) in enumerate((pair for pair in zip(self.board.component_definitions, self.board.footprint_definitions, strict=True) if pair[1].models)):
            component = ComponentInstance(uuid.uuid4(), definition.id, footprint.id, f"U{index}", Point2D((50 + index % 5 * 80) * 1_000_000, (50 + index // 5 * 100) * 1_000_000))
            self.board.components.append(component); self.board.terminals.extend(_component_terminals(self.board, component))
        self.assertEqual(len(self.board.components), 19)
        self.assertEqual(DrillRule().evaluate(self.board), [])


if __name__ == "__main__":
    unittest.main()
