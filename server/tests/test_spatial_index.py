import random
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

from server.domain.board import Layer, LayerKind, Net, NetClass, PadTerminal, Trace, Via, ViaType
from server.domain.connectivity import analyze_connectivity
from server.domain.geometry import BoundingBox, LineSegment, Point2D, SpatialIndex
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import DrcRule, validate_board


class AllCandidatesIndex:
    """Deliberately bypass bounding boxes to exercise the exact all-pairs oracle."""

    def __init__(self):
        self.values = []

    def insert(self, bounds, value):
        self.values.append(value)

    def query(self, bounds, padding=0):
        return self.values


def mixed_board(seed):
    rng = random.Random(seed)
    board = rectangular_two_layer_board("Spatial regression", 100_000_000, 80_000_000)
    front, back = [layer for layer in board.layers if layer.kind == LayerKind.COPPER_SIGNAL]
    board.layers.append(Layer(uuid.uuid4(), 2, "Inner", LayerKind.COPPER_SIGNAL))
    inner = board.layers[-1]
    board.net_classes = [NetClass(uuid.uuid4(), "Wide", 200_001, 1_100_003, 700_001, 300_001)]
    board.nets = [Net(uuid.uuid4(), "A", class_id=board.net_classes[0].id), Net(uuid.uuid4(), "B")]

    def point():
        # Dense cluster plus sparse geometry, odd dimensions and negative coordinates.
        span = 6_000_000 if rng.random() < .7 else 100_000_000
        return Point2D(rng.randrange(-1_000_000, span), rng.randrange(-1_000_000, span))

    for _ in range(45):
        net_id = rng.choice([None, *[net.id for net in board.nets]])
        layers = tuple(layer.id for layer in rng.sample([front, inner, back], rng.randint(1, 3)))
        board.terminals.append(PadTerminal(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), net_id, point(), layers, rng.randrange(1, 900_000)))
        start = point()
        middle = Point2D(start.x + rng.randrange(-900_000, 900_000), start.y + rng.randrange(-900_000, 900_000))
        end = Point2D(middle.x + rng.randrange(-900_000, 900_000), middle.y + rng.randrange(-900_000, 900_000))
        board.traces.append(Trace(uuid.uuid4(), rng.choice(board.nets).id, rng.choice([front, inner, back]).id, rng.randrange(1, 900_000), (LineSegment(start, middle), LineSegment(middle, end))))
        board.vias.append(Via(uuid.uuid4(), rng.choice(board.nets).id, point(), ViaType.THROUGH, rng.randrange(1, 1_000_000), rng.randrange(1, 2_000_000), front.id, back.id))
    board.nets = [replace(net, terminal_ids=tuple(terminal.id for terminal in board.terminals if terminal.net_id == net.id)) for net in board.nets]
    return board


class SpatialIndexTests(unittest.TestCase):
    def test_queries_match_linear_scan_and_preserve_insertion_order(self):
        rng = random.Random(17)
        index = SpatialIndex()
        self.assertEqual(index.query(BoundingBox(0, 0, 0, 0)), [])
        entries = []
        for ordinal in range(500):
            x, y = rng.randrange(-1000, 1000), rng.randrange(-1000, 1000)
            bounds = BoundingBox(x, y, x + rng.randrange(300), y + rng.randrange(300))
            entries.append(bounds)
            index.insert(bounds, ordinal)
        for _ in range(100):
            x, y = rng.randrange(-1200, 1200), rng.randrange(-1200, 1200)
            bounds = BoundingBox(x, y, x + rng.randrange(500), y + rng.randrange(500))
            padding = rng.randrange(100)
            self.assertEqual(index.query(bounds, padding), [i for i, box in enumerate(entries) if box.intersects(bounds, padding)])
        index.insert(BoundingBox(0, 0, 0, 0), "new")
        self.assertEqual(index.query(BoundingBox(0, 0, 0, 0))[-1], "new")

    def test_touching_and_identical_bounds(self):
        index = SpatialIndex()
        for i in range(30):
            index.insert(BoundingBox(-10, -10, 0, 0), i)
        self.assertEqual(index.query(BoundingBox(1, 1, 2, 2), 1), list(range(30)))
        self.assertEqual(index.query(BoundingBox(1, 1, 2, 2)), [])

    def test_sparse_queries_prune_unrelated_geometry(self):
        index = SpatialIndex()
        for i in range(10_000):
            index.insert(BoundingBox(i * 100, 0, i * 100 + 10, 10), i)
        intersects = BoundingBox.intersects
        checks = 0

        def counted(box, other, padding=0):
            nonlocal checks
            checks += 1
            return intersects(box, other, padding)

        with patch.object(BoundingBox, "intersects", counted):
            self.assertEqual(index.query(BoundingBox(500_000, 0, 500_010, 10)), [5000])
        self.assertLess(checks, 100)

    def test_indexed_rules_match_all_pairs_oracle(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                board = mixed_board(seed)
                actual_connectivity = analyze_connectivity(board)
                actual_drc = DrcRule().evaluate(board)
                with patch("server.domain.connectivity.SpatialIndex", AllCandidatesIndex):
                    self.assertEqual(actual_connectivity, analyze_connectivity(board))
                with patch("server.domain.validation.SpatialIndex", AllCandidatesIndex):
                    self.assertEqual(actual_drc, DrcRule().evaluate(board))

    def test_empty_trace_is_reported_without_crashing_validation(self):
        board = mixed_board(3)
        board.traces = [replace(board.traces[0], segments=())]
        self.assertIn("invalid_trace_reference", [issue.message_code for issue in validate_board(board).violations])


if __name__ == "__main__":
    unittest.main()
