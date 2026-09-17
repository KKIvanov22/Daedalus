import unittest
import uuid

from server.domain.board import Board, Layer, LayerKind, PcbProject
from server.domain.geometry import LineSegment, Point2D, Polygon, segments_intersect
from server.domain.templates import rectangular_two_layer_board
from server.domain.units import UnitError, to_nm


class DomainCoreTests(unittest.TestCase):
    def test_domain_board_does_not_need_fastapi_or_database(self) -> None:
        board = Board(id=uuid.uuid4(), name="led", outline=Polygon((Point2D(0, 0), Point2D(1, 0), Point2D(1, 1))), layers=[Layer(uuid.uuid4(), 0, "F.Cu", LayerKind.COPPER_SIGNAL)])
        project = PcbProject(uuid.uuid4(), "LED", board)
        self.assertEqual(project.board.name, "led")

    def test_units_are_integer_nanometres(self) -> None:
        self.assertEqual(to_nm("0.2"), 200_000)
        self.assertEqual(to_nm(10, "mil"), 254_000)
        with self.assertRaises(UnitError): to_nm("NaN")

    def test_geometry_intersection_and_polygon_validation(self) -> None:
        self.assertTrue(segments_intersect(LineSegment(Point2D(0, 0), Point2D(2, 2)), LineSegment(Point2D(0, 2), Point2D(2, 0))))
        self.assertTrue(Polygon((Point2D(0, 0), Point2D(10, 0), Point2D(10, 10), Point2D(0, 10))).contains(Point2D(5, 5)))

    def test_layer_taxonomy_supports_fabrication_categories(self) -> None:
        self.assertEqual(LayerKind.SOLDER_PASTE.value, "solder_paste")
        self.assertEqual(LayerKind.COURTYARD.value, "courtyard")

    def test_default_template_has_explicit_physical_stackup(self) -> None:
        board = rectangular_two_layer_board("stackup", 100_000_000, 80_000_000)
        self.assertEqual([layer.name for layer in board.layers], ["F.Cu", "F.SilkS", "Core", "B.Cu", "B.SilkS", "Edge.Cuts"])
        self.assertEqual(next(layer for layer in board.layers if layer.name == "Core").material, "FR-4")
        self.assertEqual(next(layer for layer in board.layers if layer.name == "Core").dielectric_constant, 4.2)
