"""Logical/physical copper connectivity comparison using union-find."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from math import ceil

from .board import Board, PadTerminal, Trace, Via
from .geometry import BoundingBox, LineSegment, SpatialIndex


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


def _trace_touches_terminal(trace: Trace, terminal: PadTerminal) -> bool:
    return any(segment.distance_to_point(terminal.position) <= terminal.radius_nm + trace.width_nm / 2 for segment in trace.segments)


def _traces_touch(first: Trace, second: Trace) -> bool:
    clearance = (first.width_nm + second.width_nm) / 2
    return any(a.distance_to_segment(b) <= clearance for a in first.segments for b in second.segments)


def _trace_touches_via(trace: Trace, via: Via) -> bool:
    return any(segment.distance_to_point(via.position) <= (trace.width_nm + via.diameter_nm) / 2 for segment in trace.segments)


def analyze_connectivity(board: Board) -> ConnectivityResult:
    """Build copper islands and report expected opens and electrically touching nets."""
    objects: list[tuple[uuid.UUID, object, set[uuid.UUID]]] = []
    for terminal in board.terminals:
        objects.append((terminal.id, terminal, set(terminal.layer_ids)))
    for trace in board.traces:
        objects.append((trace.id, trace, {trace.layer_id}))
    for via in board.vias:
        start = board.layer(via.start_layer_id)
        end = board.layer(via.end_layer_id)
        if start is not None and end is not None:
            ordered = sorted((start.order, end.order))
            objects.append((via.id, via, {layer.id for layer in board.layers if ordered[0] <= layer.order <= ordered[1] and layer.kind.value.startswith("copper")}))

    union = _UnionFind([item[0] for item in objects])
    max_radius = max((item.radius_nm if isinstance(item, PadTerminal) else item.diameter_nm / 2 if isinstance(item, Via) else item.width_nm / 2 for _, item, _ in objects), default=0)
    index: dict[uuid.UUID, SpatialIndex] = {}
    for identifier, item, layers in objects:
        if isinstance(item, Trace): bounds = _trace_bounds(item)
        elif isinstance(item, (PadTerminal, Via)): bounds = BoundingBox(item.position.x - item.radius_nm if isinstance(item, PadTerminal) else item.position.x - item.diameter_nm // 2, item.position.y - item.radius_nm if isinstance(item, PadTerminal) else item.position.y - item.diameter_nm // 2, item.position.x + item.radius_nm if isinstance(item, PadTerminal) else item.position.x + item.diameter_nm // 2, item.position.y + item.radius_nm if isinstance(item, PadTerminal) else item.position.y + item.diameter_nm // 2)
        else: continue
        for layer_id in layers:
            layer_index = index.setdefault(layer_id, SpatialIndex())
            radius = item.radius_nm if isinstance(item, PadTerminal) else item.diameter_nm / 2 if isinstance(item, Via) else item.width_nm / 2
            for candidate_id, candidate in ((value[0], value[1]) for value in layer_index.query(bounds, ceil(radius + max_radius))):
                if isinstance(item, Trace) and isinstance(candidate, Trace): touch = _traces_touch(item, candidate)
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
            layer_index.insert(bounds, (identifier, item))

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
    for island in islands:
        net_ids = {terminal_by_id[identifier].net_id for identifier in island if identifier in terminal_by_id and terminal_by_id[identifier].net_id}
        trace_nets = {trace.net_id for trace in board.traces if trace.id in island}
        via_nets = {via.net_id for via in board.vias if via.id in island}
        net_ids.update(trace_nets); net_ids.update(via_nets)
        if len(net_ids) > 1:
            issues.append(ConnectivityIssue("short_nets", tuple(sorted(island, key=str)), tuple(sorted(net_ids, key=str))))
    return ConnectivityResult(islands, tuple(issues))


def connectivity_payload(board: Board) -> dict[str, list[list[str]]]:
    """Expose the authoritative copper-island partition for draft and saved views."""
    return {"islands": [sorted(map(str, island)) for island in analyze_connectivity(board).islands]}
