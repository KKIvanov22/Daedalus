"""Bounded polygonal approximations for KiCad board-edge arcs and circles."""

from __future__ import annotations

from math import acos, atan2, ceil, cos, hypot, isfinite, sin, tau

from server.domain.geometry import Point2D


class CurveApproximationError(ValueError):
    """A curve cannot be represented safely within the requested tolerance."""


def _maximum_step(radius: float, max_chord_error_nm: int) -> float:
    if not isfinite(radius) or radius <= 0 or max_chord_error_nm <= 0:
        raise CurveApproximationError("Curve radius or tolerance is invalid")
    step = 2 * acos(1 - min(1.0, max_chord_error_nm / radius))
    if step <= 0:
        raise CurveApproximationError("Curve requires too many segments at this tolerance")
    return step


def _sample(center_x: float, center_y: float, radius: float, angle: float) -> Point2D:
    return Point2D(round(center_x + radius * cos(angle)), round(center_y + radius * sin(angle)))


def _unique_successive(points: list[Point2D]) -> bool:
    return all(first != second for first, second in zip(points, points[1:]))


def arc_polyline(
    start: Point2D, mid: Point2D, end: Point2D, *, max_chord_error_nm: int, max_segments: int,
) -> tuple[Point2D, ...]:
    """Preserve the three source points while bounding every interpolated chord."""
    if len({start, mid, end}) != 3 or max_segments < 2:
        raise CurveApproximationError("Arc needs three distinct points and at least two segments")
    bx, by = mid.x - start.x, mid.y - start.y
    cx, cy = end.x - start.x, end.y - start.y
    twice_cross = 2 * (bx * cy - by * cx)
    if twice_cross == 0:
        raise CurveApproximationError("Arc points are collinear")
    b_square, c_square = bx * bx + by * by, cx * cx + cy * cy
    offset_x = (b_square * cy - c_square * by) / twice_cross
    offset_y = (c_square * bx - b_square * cx) / twice_cross
    center_x, center_y = start.x + offset_x, start.y + offset_y
    radius = hypot(offset_x, offset_y)
    step = _maximum_step(radius, max_chord_error_nm)
    start_angle = atan2(start.y - center_y, start.x - center_x)
    mid_angle = atan2(mid.y - center_y, mid.x - center_x)
    end_angle = atan2(end.y - center_y, end.x - center_x)
    to_mid = (mid_angle - start_angle) % tau
    to_end = (end_angle - start_angle) % tau
    if to_mid < to_end:
        first_sweep, second_sweep = to_mid, to_end - to_mid
    else:
        first_sweep, second_sweep = to_mid - tau, to_end - to_mid
    first_count = max(1, ceil(abs(first_sweep) / step))
    second_count = max(1, ceil(abs(second_sweep) / step))
    if first_count + second_count > max_segments:
        raise CurveApproximationError("Arc exceeds the outline segment limit at this tolerance")
    points = [start]
    points.extend(_sample(center_x, center_y, radius, start_angle + first_sweep * index / first_count) for index in range(1, first_count))
    points.append(mid)
    points.extend(_sample(center_x, center_y, radius, mid_angle + second_sweep * index / second_count) for index in range(1, second_count))
    points.append(end)
    if not _unique_successive(points):
        raise CurveApproximationError("Arc is too small to preserve on the nanometre grid")
    return tuple(points)


def circle_polygon(
    center: Point2D, radius_point: Point2D, *, max_chord_error_nm: int, max_segments: int,
) -> tuple[Point2D, ...]:
    """Return a closed-loop vertex sequence without duplicating the first point."""
    radius = hypot(radius_point.x - center.x, radius_point.y - center.y)
    step = _maximum_step(radius, max_chord_error_nm)
    count = max(8, ceil(tau / step))
    if count > max_segments:
        raise CurveApproximationError("Circle exceeds the outline segment limit at this tolerance")
    first_angle = atan2(radius_point.y - center.y, radius_point.x - center.x)
    points = [radius_point, *(_sample(center.x, center.y, radius, first_angle + tau * index / count) for index in range(1, count))]
    if len(set(points)) != count:
        raise CurveApproximationError("Circle is too small to preserve on the nanometre grid")
    return tuple(points)
