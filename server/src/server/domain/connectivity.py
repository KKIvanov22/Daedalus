"""Logical/physical copper connectivity comparison using union-find."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from math import ceil, floor

from .board import Board, PadTerminal, Trace, Via
from .geometry import BoundingBox, SpatialIndex
from .zone_fill import FilledZonePiece, copper_shape, filled_zones
from .pad_geometry import terminal_shapes, shape_bounds


@dataclass(frozen=True, slots=True)
class ConnectivityIssue:
    code: str
    entity_ids: tuple[uuid.UUID, ...]
    net_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class ConnectivityResult:
    islands: tuple[frozenset[uuid.UUID], ...]
    issues: tuple[ConnectivityIssue, ...]


class _UnionFind:
    def __init__(self, values: list[uuid.UUID]) -> None:
        self.parent = {value: value for value in values}

    def find(self, value: uuid.UUID) -> uuid.UUID:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: uuid.UUID, right: uuid.UUID) -> None:
        left, right = self.find(left), self.find(right)
        if left != right:
            self.parent[right] = left


def _trace_bounds(trace: Trace) -> BoundingBox:
    return BoundingBox.from_points(point for segment in trace.segments for point in (segment.start, segment.end))


def copper_bounds(item: Trace | PadTerminal | Via, *, include_drill: bool = False) -> BoundingBox:
    """Conservative integer bounds including the copper's physical extent."""
    if isinstance(item, Trace):
        bounds, radius = _trace_bounds(item), (item.width_nm + 1) // 2
    else:
        bounds = BoundingBox(item.position.x, item.position.y, item.position.x, item.position.y)
        radius = item.radius_nm if isinstance(item, PadTerminal) else (max(item.diameter_nm, item.drill_nm if include_drill else 0) + 1) // 2
    radius = max(0, radius)
    return BoundingBox(bounds.min_x - radius, bounds.min_y - radius, bounds.max_x + radius, bounds.max_y + radius)


def _trace_touches_terminal(trace: Trace, terminal: PadTerminal) -> bool:
    return any(segment.distance_to_point(terminal.position) <= terminal.radius_nm + trace.width_nm / 2 for segment in trace.segments)


def _traces_touch(first: Trace, second: Trace) -> bool:
    clearance = (first.width_nm + second.width_nm) / 2
    return any(a.distance_to_segment(b) <= clearance for a in first.segments for b in second.segments)


def _trace_touches_via(trace: Trace, via: Via) -> bool:
    return any(segment.distance_to_point(via.position) <= (trace.width_nm + via.diameter_nm) / 2 for segment in trace.segments)


def analyze_connectivity(board: Board, pieces: tuple[FilledZonePiece, ...] | None = None) -> ConnectivityResult:
    """Build copper islands and report expected opens and electrically touching nets."""
    objects: list[tuple[uuid.UUID, Trace | PadTerminal | Via | FilledZonePiece, set[uuid.UUID]]] = []
    for terminal in board.terminals:
        objects.append((terminal.id, terminal, set(terminal.layer_ids)))
    for trace in board.traces:
        if trace.segments:
            objects.append((trace.id, trace, {trace.layer_id}))
    for via in board.vias:
        start = board.layer(via.start_layer_id)
        end = board.layer(via.end_layer_id)
        if start is not None and end is not None:
            ordered = sorted((start.order, end.order))
            objects.append((via.id, via, {layer.id for layer in board.layers if ordered[0] <= layer.order <= ordered[1] and layer.kind.value.startswith("copper")}))
    for piece in filled_zones(board) if pieces is None else pieces:
        objects.append((piece.id, piece, {piece.layer_id}))

    union = _UnionFind([item[0] for item in objects])
    # Repeated pad numbers represent one electrical pin (for example the two
    # legs on each side of a tactile switch). Their connection is inside the
    # component and can cross board layers without a trace or via.
    internal_pins: dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID] = {}
    for terminal in board.terminals:
        key = (terminal.component_id, terminal.pin_id)
        if key in internal_pins:
            union.union(terminal.id, internal_pins[key])
        else:
            internal_pins[key] = terminal.id
    pad_shapes = terminal_shapes(board)
    copper_shapes = {identifier: (pad_shapes[identifier] if identifier in pad_shapes else copper_shape(item)) for identifier, item, _ in objects if not isinstance(item, FilledZonePiece)} if pad_shapes or any(isinstance(item, FilledZonePiece) for _, item, _ in objects) else {}
    index: dict[uuid.UUID, SpatialIndex] = {}
    bounds_by_id = {
        identifier: (
            BoundingBox(
                floor(item.geometry.bounds[0] * 1_000_000),
                floor(item.geometry.bounds[1] * 1_000_000),
                ceil(item.geometry.bounds[2] * 1_000_000),
                ceil(item.geometry.bounds[3] * 1_000_000),
            )
            if isinstance(item, FilledZonePiece) else shape_bounds(pad_shapes[identifier]) if identifier in pad_shapes else copper_bounds(item)
        )
        for identifier, item, _ in objects
    }
    for ordinal, (identifier, item, layers) in enumerate(objects):
        for layer_id in layers:
            index.setdefault(layer_id, SpatialIndex()).insert(bounds_by_id[identifier], (ordinal, identifier, item))
    for ordinal, (identifier, item, layers) in enumerate(objects):
        checked: set[uuid.UUID] = set()
        for layer_id in layers:
            for candidate_ordinal, candidate_id, candidate in index[layer_id].query(bounds_by_id[identifier]):
                if candidate_ordinal >= ordinal or candidate_id in checked: continue
                checked.add(candidate_id)
                if isinstance(item, FilledZonePiece) and isinstance(candidate, FilledZonePiece):
                    touch = item.geometry.intersection(candidate.geometry).area > 0
                elif isinstance(item, FilledZonePiece):
                    touch = item.geometry.intersection(copper_shapes[candidate_id]).area > 0
                elif isinstance(candidate, FilledZonePiece):
                    touch = candidate.geometry.intersection(copper_shapes[identifier]).area > 0
                elif identifier in pad_shapes or candidate_id in pad_shapes:
                    touch = copper_shapes[identifier].distance(copper_shapes[candidate_id]) <= 0.000001
                elif isinstance(item, Trace) and isinstance(candidate, Trace): touch = _traces_touch(item, candidate)
                elif isinstance(item, Trace) and isinstance(candidate, PadTerminal): touch = _trace_touches_terminal(item, candidate)
                elif isinstance(candidate, Trace) and isinstance(item, PadTerminal): touch = _trace_touches_terminal(candidate, item)
                elif isinstance(item, Trace) and isinstance(candidate, Via): touch = _trace_touches_via(item, candidate)
                elif isinstance(candidate, Trace) and isinstance(item, Via): touch = _trace_touches_via(candidate, item)
                elif isinstance(item, (PadTerminal, Via)) and isinstance(candidate, (PadTerminal, Via)):
                    ra = item.radius_nm if isinstance(item, PadTerminal) else item.diameter_nm / 2
                    rb = candidate.radius_nm if isinstance(candidate, PadTerminal) else candidate.diameter_nm / 2
                    touch = (item.position.x - candidate.position.x) ** 2 + (item.position.y - candidate.position.y) ** 2 <= (ra + rb) ** 2
                else: touch = False
                if touch: union.union(identifier, candidate_id)

    groups: dict[uuid.UUID, set[uuid.UUID]] = {}
    for identifier, _, _ in objects:
        groups.setdefault(union.find(identifier), set()).add(identifier)
    islands = tuple(frozenset(group) for group in groups.values())
    island_of = {identifier: idx for idx, group in enumerate(islands) for identifier in group}
    issues: list[ConnectivityIssue] = []
    terminal_by_id = {terminal.id: terminal for terminal in board.terminals}
    for net in board.nets:
        expected = [identifier for identifier in net.terminal_ids if identifier in terminal_by_id]
        if len(expected) > 1 and len({island_of.get(identifier) for identifier in expected}) > 1:
            issues.append(ConnectivityIssue("open_net", tuple(expected), (net.id,)))
    net_by_entity = {identifier: item.net_id for identifier, item, _ in objects}
    source_id_by_piece = {identifier: item.zone_id for identifier, item, _ in objects if isinstance(item, FilledZonePiece)}
    for island in islands:
        net_ids = {net_by_entity[identifier] for identifier in island if net_by_entity[identifier] is not None}
        if len(net_ids) > 1:
            entity_ids = {source_id_by_piece.get(identifier, identifier) for identifier in island}
            issues.append(ConnectivityIssue("short_nets", tuple(sorted(entity_ids, key=str)), tuple(sorted(net_ids, key=str))))
    return ConnectivityResult(islands, tuple(issues))


def connectivity_payload(
    board: Board,
    pieces: tuple[FilledZonePiece, ...] | None = None,
    analysis: ConnectivityResult | None = None,
) -> dict[str, object]:
    """Expose the authoritative island partition and derived copper for the canvas."""
    if pieces is None:
        pieces = filled_zones(board)
    if analysis is None:
        analysis = analyze_connectivity(board, pieces)
    return {
        "islands": [sorted(map(str, island)) for island in analysis.islands],
        "zone_fills": [
            {
                "id": str(piece.id),
                "zone_id": str(piece.zone_id),
                "net_id": str(piece.net_id),
                "layer_id": str(piece.layer_id),
                "outline": [{"x": round(x * 1_000_000), "y": round(y * 1_000_000)} for x, y in list(piece.geometry.exterior.coords)[:-1]],
                "holes": [
                    [{"x": round(x * 1_000_000), "y": round(y * 1_000_000)} for x, y in list(ring.coords)[:-1]]
                    for ring in piece.geometry.interiors
                ],
            }
            for piece in pieces
        ],
    }
