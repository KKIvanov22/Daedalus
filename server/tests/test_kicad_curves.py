import unittest
from math import hypot, sqrt

from server.domain.geometry import Point2D
from server.importers.kicad_curves import CurveApproximationError, arc_polyline, circle_polygon


class KicadCurveTests(unittest.TestCase):
    def test_arc_keeps_source_endpoints_and_midpoint(self):
        start = Point2D(10_000_000, 0)
        mid = Point2D(7_071_068, 7_071_068)
        end = Point2D(0, 10_000_000)
        points = arc_polyline(start, mid, end, max_chord_error_nm=5_000, max_segments=1_000)
        self.assertEqual(points[0], start)
        self.assertIn(mid, points)
        self.assertEqual(points[-1], end)
        self.assertGreater(len(points), 3)

    def test_major_clockwise_arc_passes_through_midpoint(self):
        start = Point2D(10_000_000, 0)
        mid = Point2D(0, -10_000_000)
        end = Point2D(0, 10_000_000)
        points = arc_polyline(start, mid, end, max_chord_error_nm=5_000, max_segments=1_000)
        self.assertIn(mid, points)
        self.assertTrue(any(point.x < 0 for point in points))
        self.assertEqual((points[0], points[-1]), (start, end))

    def test_circle_is_bounded_and_closes_without_duplicate_point(self):
        points = circle_polygon(Point2D(5_000_000, 5_000_000), Point2D(10_000_000, 5_000_000), max_chord_error_nm=5_000, max_segments=1_000)
        self.assertEqual(points[0], Point2D(10_000_000, 5_000_000))
        self.assertNotEqual(points[0], points[-1])
        self.assertEqual(len(points), len(set(points)))
        self.assertAlmostEqual(min(point.x for point in points), 0, delta=5_000)
        radius = 5_000_000
        for first, second in zip(points, points[1:] + points[:1]):
            chord = hypot(first.x - second.x, first.y - second.y)
            self.assertLessEqual(radius - sqrt(radius * radius - chord * chord / 4), 5_001)

    def test_rejects_collinear_and_excessively_complex_curves(self):
        with self.assertRaises(CurveApproximationError):
            arc_polyline(Point2D(0, 0), Point2D(1, 1), Point2D(2, 2), max_chord_error_nm=5_000, max_segments=1_000)
        with self.assertRaises(CurveApproximationError):
            circle_polygon(Point2D(0, 0), Point2D(100_000_000, 0), max_chord_error_nm=5_000, max_segments=8)
