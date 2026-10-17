"""Derived copper pours. A zone outline is intent, never physical copper.

All constructive geometry is computed in millimetres to keep GEOS coordinates
well-conditioned; canonical board coordinates remain integer nanometres.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from shapely import STRtree, set_precision, union_all
from shapely.geometry import LineString, Point, Polygon as ShapePolygon, box
from shapely.geometry.base import BaseGeometry

from .board import Board, LayerKind, PadTerminal, Trace, Via, Zone
from .geometry import Polygon
from .pad_geometry import terminal_shapes
from .drill_geometry import board_drills


NM_PER_MM = 1_000_000
PRECISION_MM = 1 / NM_PER_MM


def _polygon(polygon: Polygon, holes: tuple[Polygon, ...] = ()) -> ShapePolygon:
    return ShapePolygon(
        [(point.x / NM_PER_MM, point.y / NM_PER_MM) for point in polygon.vertices],
        [[(point.x / NM_PER_MM, point.y / NM_PER_MM) for point in hole.vertices] for hole in holes],
    )


def zone_geometry_valid(zone: Zone) -> bool:
    """Reject intersecting/overlapping holes that the integer checks cannot see."""
    return _polygon(zone.outline, zone.holes).is_valid


def _copper(item: PadTerminal | Trace | Via) -> BaseGeometry:
    if isinstance(item, Trace):
        segments = (
            LineString((
                (segment.start.x / NM_PER_MM, segment.start.y / NM_PER_MM),
                (segment.end.x / NM_PER_MM, segment.end.y / NM_PER_MM),
            )).buffer(item.width_nm / (2 * NM_PER_MM), quad_segs=16)
            for segment in item.segments
        )
        return union_all(list(segments))
    radius = item.radius_nm if isinstance(item, PadTerminal) else item.diameter_nm / 2
    return Point(item.position.x / NM_PER_MM, item.position.y / NM_PER_MM).buffer(radius / NM_PER_MM, quad_segs=32)


def _via_layers(board: Board, via: Via) -> set[uuid.UUID]:
    start, end = board.layer(via.start_layer_id), board.layer(via.end_layer_id)
    if start is None or end is None:
        return set()
    low, high = sorted((start.order, end.order))
    return {layer.id for layer in board.layers if low <= layer.order <= high and layer.kind in (LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE)}


@dataclass(frozen=True, slots=True)
class FilledZonePiece:
    id: uuid.UUID
    zone_id: uuid.UUID
    net_id: uuid.UUID
    layer_id: uuid.UUID
    geometry: ShapePolygon


def _polygons(geometry: BaseGeometry) -> list[ShapePolygon]:
    if geometry.is_empty:
        return []
    if isinstance(geometry, ShapePolygon):
        return [geometry] if geometry.area > 0 else []
    if not hasattr(geometry, "geoms"):
        return []
    return [polygon for child in geometry.geoms for polygon in _polygons(child)]


def filled_zones(board: Board) -> tuple[FilledZonePiece, ...]:
    """Derive separate physical islands after edges, holes, keepouts and copper clearances.

    Higher-priority zones claim space first. Equal-priority conflicts use zone ID
    as a stable tie breaker. Same-net zones may overlap and connect naturally.
    """
    if not any(not zone.keepout for zone in board.zones):
        return ()
    board_shape = _polygon(board.outline)
    if not board_shape.is_valid:
        return ()
    cutouts = [_polygon(cutout) for cutout in board.cutouts]
    if any(not cutout.is_valid for cutout in cutouts):
        return ()
    board_shape = board_shape.difference(union_all(cutouts)).buffer(-board.constraints.copper_to_edge_nm / NM_PER_MM)
    net_classes = {item.id: item for item in board.net_classes}
    net_clearance = {
        net.id: max(board.constraints.min_clearance_nm, net_classes[net.class_id].clearance_nm if net.class_id in net_classes else 0)
        for net in board.nets
    }
    copper: dict[uuid.UUID, list[tuple[uuid.UUID | None, BaseGeometry]]] = {}
    pad_shapes = terminal_shapes(board)
    for terminal in board.terminals:
        shape = pad_shapes.get(terminal.id)
        if shape is None:
            shape = _copper(terminal)
        for layer_id in terminal.layer_ids:
            copper.setdefault(layer_id, []).append((terminal.net_id, shape))
    for trace in board.traces:
        if trace.segments:
            copper.setdefault(trace.layer_id, []).append((trace.net_id, _copper(trace)))
    for via in board.vias:
        shape = _copper(via)
        for layer_id in _via_layers(board, via):
            copper.setdefault(layer_id, []).append((via.net_id, shape))
    for drill in board_drills(board, include_vias=False):
        if not drill.plated and drill.diameter_nm > 0:
            shape = Point(drill.position.x / NM_PER_MM, drill.position.y / NM_PER_MM).buffer(drill.diameter_nm / (2 * NM_PER_MM), quad_segs=64)
            for layer_id in drill.layer_ids:
                copper.setdefault(layer_id, []).append((None, shape))
    copper_index = {
        layer_id: STRtree([shape for _, shape in items])
        for layer_id, items in copper.items()
    }
    maximum_net_clearance = max((board.constraints.min_clearance_nm, *net_clearance.values()))
    keepouts: dict[uuid.UUID, list[BaseGeometry]] = {}
    for keepout in board.keepouts:
        shape = _polygon(keepout.geometry)
        if shape.is_valid:
            for layer_id in keepout.layer_ids:
                keepouts.setdefault(layer_id, []).append(shape)
    for zone in board.zones:
        if zone.keepout:
            shape = _polygon(zone.outline, zone.holes)
            if shape.is_valid:
                for layer_id in zone.layer_ids:
                    keepouts.setdefault(layer_id, []).append(shape)

    filled: list[FilledZonePiece] = []
    claimed: dict[uuid.UUID, list[tuple[uuid.UUID, BaseGeometry, int]]] = {}
    copper_layers = {layer.id for layer in board.layers if layer.kind in (LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE)}
    for zone in sorted(board.zones, key=lambda item: (-item.priority, str(item.id))):
        if zone.keepout or zone.net_id is None or board.net(zone.net_id) is None:
            continue
        shape = _polygon(zone.outline, zone.holes)
        if not shape.is_valid:
            continue
        for layer_id in sorted(set(zone.layer_ids) & copper_layers, key=str):
            fill = shape.intersection(board_shape)
            if fill.is_empty:
                continue
            blockers: list[BaseGeometry] = list(keepouts.get(layer_id, ()))
            # Query an expanded envelope before constructing expensive clearance
            # buffers. The expansion is an upper bound for every foreign net.
            search_radius = max(zone.clearance_nm, maximum_net_clearance) / NM_PER_MM
            min_x, min_y, max_x, max_y = fill.bounds
            search_area = box(min_x - search_radius, min_y - search_radius, max_x + search_radius, max_y + search_radius)
            candidates = sorted(copper_index[layer_id].query(search_area)) if layer_id in copper_index else ()
            for candidate in candidates:
                other_net, other_shape = copper[layer_id][candidate]
                if other_net != zone.net_id:
                    clearance = max(zone.clearance_nm, net_clearance.get(zone.net_id, 0), net_clearance.get(other_net, board.constraints.min_clearance_nm))
                    blockers.append(other_shape.buffer(clearance / NM_PER_MM))
            for other_net, other_shape, other_clearance in claimed.get(layer_id, ()):
                if other_net != zone.net_id:
                    clearance = max(zone.clearance_nm, other_clearance, net_clearance.get(zone.net_id, 0), net_clearance.get(other_net, 0))
                    blockers.append(other_shape.buffer(clearance / NM_PER_MM))
            if blockers:
                fill = fill.difference(union_all(blockers))
            # An opening removes necks and specks thinner than the declared minimum.
            half_width = zone.min_thickness_nm / (2 * NM_PER_MM)
            fill = fill.buffer(-half_width).buffer(half_width).intersection(fill)
            fill = set_precision(fill, PRECISION_MM)
            for index, polygon in enumerate(sorted(_polygons(fill), key=lambda part: part.wkb)):
                identifier = uuid.uuid5(zone.id, f"{layer_id}:{index}:{polygon.wkb_hex}")
                filled.append(FilledZonePiece(identifier, zone.id, zone.net_id, layer_id, polygon))
            if not fill.is_empty:
                claimed.setdefault(layer_id, []).append((zone.net_id, fill, zone.clearance_nm))
    return tuple(filled)


def copper_shape(item: PadTerminal | Trace | Via) -> BaseGeometry:
    """Physical copper shape shared by pour/contact checks."""
    return _copper(item)
