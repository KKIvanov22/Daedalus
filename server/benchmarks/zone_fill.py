"""Repeatable zone-fill benchmark: uv run python benchmarks/zone_fill.py."""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from server.domain.board import Board, Layer, LayerKind, Net, PadTerminal, Trace, Via, ViaType, Zone
from server.domain.geometry import LineSegment, Point2D, Polygon
from server.domain.validation import evaluate_editor_board
from server.domain.zone_fill import filled_zones


def rectangle(x0: int, y0: int, x1: int, y1: int) -> Polygon:
    return Polygon((Point2D(x0, y0), Point2D(x1, y0), Point2D(x1, y1), Point2D(x0, y1)))


def board_for_benchmark(traces: int, vias: int, pads: int, zones: int) -> Board:
    layer = Layer(uuid.uuid5(uuid.NAMESPACE_DNS, "bench-layer"), 0, "F.Cu", LayerKind.COPPER_SIGNAL)
    ground = Net(uuid.uuid5(uuid.NAMESPACE_DNS, "bench-ground"), "GND")
    signal = Net(uuid.uuid5(uuid.NAMESPACE_DNS, "bench-signal"), "SIGNAL")
    board = Board(uuid.uuid5(uuid.NAMESPACE_DNS, "bench-board"), "Zone benchmark", rectangle(0, 0, 200_000_000, 200_000_000), [layer], [ground, signal])
    for index in range(traces):
        x, y = 1_000_000 + (index % 100) * 1_900_000, 1_000_000 + (index // 100) * 1_900_000
        board.traces.append(Trace(uuid.uuid5(board.id, f"trace:{index}"), signal.id, layer.id, 150_000, (LineSegment(Point2D(x, y), Point2D(x + 700_000, y)),)))
    for index in range(vias):
        x, y = 1_000_000 + (index % 100) * 1_900_000, 1_600_000 + (index // 100) * 1_900_000
        board.vias.append(Via(uuid.uuid5(board.id, f"via:{index}"), signal.id, Point2D(x, y), ViaType.THROUGH, 500_000, 250_000, layer.id, layer.id))
    for index in range(pads):
        x, y = 1_000_000 + (index % 100) * 1_900_000, 2_300_000 + (index // 100) * 1_900_000
        board.terminals.append(PadTerminal(uuid.uuid5(board.id, f"pad:{index}"), board.id, board.id, board.id, signal.id, Point2D(x, y), (layer.id,), 250_000))
    for index in range(zones):
        x, y = 3_000_000 + (index % 10) * 19_000_000, 3_000_000 + (index // 10) * 19_000_000
        board.zones.append(Zone(uuid.uuid5(board.id, f"zone:{index}"), ground.id, (layer.id,), rectangle(x, y, x + 8_000_000, y + 8_000_000)))
    return board


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--traces", type=int, default=10_000)
    parser.add_argument("--vias", type=int, default=2_000)
    parser.add_argument("--pads", type=int, default=1_000)
    parser.add_argument("--zones", type=int, default=20)
    parser.add_argument("--editor", action="store_true", help="Measure combined validation and editor connectivity response")
    args = parser.parse_args()
    board = board_for_benchmark(args.traces, args.vias, args.pads, args.zones)
    start = time.perf_counter()
    if args.editor:
        report, payload = evaluate_editor_board(board)
        print(f"editor_seconds={time.perf_counter() - start:.3f} issues={len(report.violations)} islands={len(payload['islands'])} pieces={len(payload['zone_fills'])} copper={args.traces + args.vias + args.pads} zones={args.zones}")
    else:
        pieces = filled_zones(board)
        print(f"fill_seconds={time.perf_counter() - start:.3f} pieces={len(pieces)} copper={args.traces + args.vias + args.pads} zones={args.zones}")
