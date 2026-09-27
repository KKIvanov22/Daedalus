"""Small deterministic 2D geometry kernel for PCB operations."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot
from typing import Iterable


@dataclass(frozen=True, slots=True, order=True)
class Point2D:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class BoundingBox:
    min_x: int
    min_y: int
    max_x: int
    max_y: int

    @classmethod
    def from_points(cls, points: Iterable[Point2D]) -> "BoundingBox":
        values = tuple(points)
        if not values:
            raise ValueError("A bounding box needs at least one point")
        return cls(min(p.x for p in values), min(p.y for p in values), max(p.x for p in values), max(p.y for p in values))

    def intersects(self, other: "BoundingBox", padding: int = 0) -> bool:
        return not (self.max_x + padding < other.min_x or other.max_x + padding < self.min_x or self.max_y + padding < other.min_y or other.max_y + padding < self.min_y)

    def contains(self, point: Point2D) -> bool:
        return self.min_x <= point.x <= self.max_x and self.min_y <= point.y <= self.max_y


@dataclass(frozen=True, slots=True)
class LineSegment:
    start: Point2D
    end: Point2D

    @property
    def bounding_box(self) -> BoundingBox:
        return BoundingBox.from_points((self.start, self.end))

    def distance_to_point(self, point: Point2D) -> float:
        dx, dy = self.end.x - self.start.x, self.end.y - self.start.y
        if dx == 0 and dy == 0:
            return hypot(point.x - self.start.x, point.y - self.start.y)
        t = max(0.0, min(1.0, ((point.x - self.start.x) * dx + (point.y - self.start.y) * dy) / (dx * dx + dy * dy)))
        return hypot(point.x - (self.start.x + t * dx), point.y - (self.start.y + t * dy))

    def distance_to_segment(self, other: "LineSegment") -> float:
        if segments_intersect(self, other):
            return 0.0
        return min(self.distance_to_point(other.start), self.distance_to_point(other.end), other.distance_to_point(self.start), other.distance_to_point(self.end))


def _cross(a: Point2D, b: Point2D, c: Point2D) -> int:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)


def _on_segment(a: Point2D, b: Point2D, c: Point2D) -> bool:
    return min(a.x, c.x) <= b.x <= max(a.x, c.x) and min(a.y, c.y) <= b.y <= max(a.y, c.y)


def segments_intersect(first: LineSegment, second: LineSegment) -> bool:
    a, b, c, d = first.start, first.end, second.start, second.end
    ab_c, ab_d, cd_a, cd_b = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
    if ab_c == 0 and _on_segment(a, c, b): return True
    if ab_d == 0 and _on_segment(a, d, b): return True
    if cd_a == 0 and _on_segment(c, a, d): return True
    if cd_b == 0 and _on_segment(c, b, d): return True
    return (ab_c > 0) != (ab_d > 0) and (cd_a > 0) != (cd_b > 0)


@dataclass(frozen=True, slots=True)
class Polygon:
    vertices: tuple[Point2D, ...]

    def __post_init__(self) -> None:
        if len(self.vertices) < 3:
            raise ValueError("A polygon needs at least three vertices")

    @property
    def bounding_box(self) -> BoundingBox:
        return BoundingBox.from_points(self.vertices)

    def edges(self) -> tuple[LineSegment, ...]:
        return tuple(LineSegment(a, b) for a, b in zip(self.vertices, self.vertices[1:] + self.vertices[:1]))

    def contains(self, point: Point2D) -> bool:
        inside = False
        for edge in self.edges():
            if edge.distance_to_point(point) == 0:
                return True
            a, b = edge.start, edge.end
            if (a.y > point.y) != (b.y > point.y) and point.x < (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x:
                inside = not inside
        return inside

    def is_simple(self) -> bool:
        edges = self.edges()
        if any(edge.start == edge.end for edge in edges):
            return False
        if sum(first.x * second.y - second.x * first.y for first, second in zip(self.vertices, self.vertices[1:] + self.vertices[:1])) == 0:
            return False
        for i, first in enumerate(edges):
            for j, second in enumerate(edges[i + 1 :], i + 1):
                if j == i + 1 or (i == 0 and j == len(edges) - 1):
                    continue
                if segments_intersect(first, second):
                    return False
        return True


class SpatialIndex:
    """Batch-built bounding-volume tree; queries retain insertion order.

    Insertions invalidate the tree. Populate the index before querying to avoid
    repeated rebuilds. Exact geometry and layer checks remain with callers.
    """
    def __init__(self) -> None:
        self._entries: list[tuple[BoundingBox, object]] = []
        self._root: _SpatialNode | None = None

    def insert(self, bounds: BoundingBox, value: object) -> None:
        self._entries.append((bounds, value))
        self._root = None

    def query(self, bounds: BoundingBox, padding: int = 0) -> list[object]:
        if not self._entries:
            return []
        if self._root is None:
            self._root = self._build(list(range(len(self._entries))))
        matches: list[int] = []
        pending = [self._root]
        while pending:
            node = pending.pop()
            if not node.bounds.intersects(bounds, padding):
                continue
            if node.indices is not None:
                matches.extend(index for index in node.indices if self._entries[index][0].intersects(bounds, padding))
            else:
                pending.extend(node.children)
        return [self._entries[index][1] for index in sorted(matches)]

    def _build(self, indices: list[int]) -> "_SpatialNode":
        boxes = [self._entries[index][0] for index in indices]
        bounds = BoundingBox(min(box.min_x for box in boxes), min(box.min_y for box in boxes), max(box.max_x for box in boxes), max(box.max_y for box in boxes))
        if len(indices) <= 8:
            return _SpatialNode(bounds, tuple(indices), ())
        horizontal = bounds.max_x - bounds.min_x >= bounds.max_y - bounds.min_y
        indices.sort(key=lambda index: self._entries[index][0].min_x + self._entries[index][0].max_x if horizontal else self._entries[index][0].min_y + self._entries[index][0].max_y)
        midpoint = len(indices) // 2
        return _SpatialNode(bounds, None, (self._build(indices[:midpoint]), self._build(indices[midpoint:])))


@dataclass(frozen=True, slots=True)
class _SpatialNode:
    bounds: BoundingBox
    indices: tuple[int, ...] | None
    children: tuple["_SpatialNode", ...]
