"""Footprint-derived pad copper in board coordinates (millimetres for GEOS)."""
from __future__ import annotations

import uuid
from math import ceil, floor

from shapely.affinity import rotate, scale, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from .board import Board, PadDefinition
from .geometry import BoundingBox

NM_PER_MM = 1_000_000


def local_pad_shape(pad: PadDefinition) -> BaseGeometry:
    width, height = pad.size_x_nm / NM_PER_MM, pad.size_y_nm / NM_PER_MM
    if pad.shape == "custom":
        return Polygon([(point.x / NM_PER_MM, point.y / NM_PER_MM) for point in pad.custom_outline])
    if pad.shape == "circle":
        return Point(0, 0).buffer(max(width, height) / 2, quad_segs=64)
    if pad.shape == "rect":
        return box(-width / 2, -height / 2, width / 2, height / 2)
    radius = min(width, height) * (0.5 if pad.shape == "oval" else pad.roundrect_ratio)
    if radius <= 0:
        return box(-width / 2, -height / 2, width / 2, height / 2)
    if pad.shape == "oval":
        centerline = LineString([(-width / 2 + radius, 0), (width / 2 - radius, 0)]) if width > height else LineString([(0, -height / 2 + radius), (0, height / 2 - radius)])
        return centerline.buffer(radius, quad_segs=64) if width != height else Point(0, 0).buffer(radius, quad_segs=64)
    return box(-width / 2 + radius, -height / 2 + radius, width / 2 - radius, height / 2 - radius).buffer(radius, quad_segs=64)


def terminal_shapes(board: Board) -> dict[uuid.UUID, BaseGeometry]:
    """Resolve once per evaluation; legacy terminals without a pad keep their circle."""
    components = {item.id: item for item in board.components}
    pads = {(footprint.id, pad.id): pad for footprint in board.footprint_definitions for pad in footprint.pads}
    shapes: dict[uuid.UUID, BaseGeometry] = {}
    for terminal in board.terminals:
        component = components.get(terminal.component_id)
        pad = pads.get((component.footprint_id, terminal.pad_id)) if component else None
        if pad is None or pad.shape == "circle":
            continue  # Analytic circle checks remain exact and inexpensive.
        shape = rotate(local_pad_shape(pad), pad.rotation_degrees, origin=(0, 0))
        if component.side == "bottom":
            shape = scale(shape, xfact=-1, yfact=1, origin=(0, 0))
        shape = rotate(shape, component.rotation_degrees, origin=(0, 0))
        shapes[terminal.id] = translate(shape, terminal.position.x / NM_PER_MM, terminal.position.y / NM_PER_MM)
    return shapes


def shape_bounds(shape: BaseGeometry) -> BoundingBox:
    x0, y0, x1, y1 = shape.bounds
    return BoundingBox(floor(x0 * NM_PER_MM), floor(y0 * NM_PER_MM), ceil(x1 * NM_PER_MM), ceil(y1 * NM_PER_MM))
