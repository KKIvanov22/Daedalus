"""Exact, paginated copper intersections using the CAD geometry engine."""
from __future__ import annotations

from shapely.geometry import LineString, Point, box

from server.domain.board import LayerKind, Trace, Via
from server.domain.connectivity import copper_bounds
from server.domain.geometry import BoundingBox, SpatialIndex
from server.domain.pad_geometry import terminal_shapes
from server.domain.zone_fill import filled_zones

from .context import BoardProjection, um
from .dcp import GeometrySlice, GeometryZone, packet
from .reads import CursorCodec


def geometry_page(projection: BoardProjection, *, area_um, layers, nets, limit, cursor, cursors: CursorCodec) -> dict:
    board = projection._board
    if area_um[0] >= area_um[2] or area_um[1] >= area_um[3]:
        raise ValueError("Geometry area must have positive width and height")
    layer_map = {str(layer.id): layer for layer in board.layers}
    copper = {str(layer.id): layer for layer in board.layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
    selected_layers = {key for key, layer in copper.items() if key in layers or layer.name in layers}
    if not selected_layers or any(value not in selected_layers and value not in {copper[key].name for key in selected_layers} for value in layers):
        raise ValueError("Choose existing enabled copper layers")
    net_ids = set()
    for value in nets:
        kind, key = projection.resolve(value)
        if kind != "net":
            raise ValueError("Net filter must contain nets")
        net_ids.add(key)
    binding = {"board_id": projection.board_id, "rev": projection.rev, "tool": "geometry", "area_um": list(area_um), "layers": sorted(selected_layers), "nets": sorted(net_ids), "limit": limit}
    offset = cursors.offset(cursor, binding)
    region = box(*(coordinate / 1000 for coordinate in area_um))
    bounds = BoundingBox(*(coordinate * 1000 for coordinate in area_um))
    indexed = []
    for trace in board.traces:
        if trace.segments:
            indexed.append((copper_bounds(trace), trace))
    indexed.extend((copper_bounds(item), item) for item in board.vias)
    shapes = terminal_shapes(board)
    for terminal in board.terminals:
        if terminal.id not in shapes:
            shapes[terminal.id] = Point(terminal.position.x / 1e6, terminal.position.y / 1e6).buffer(terminal.radius_nm / 1e6, quad_segs=32)
    # Pad extents come from exact rotated footprint shapes, not circular proxies.
    from server.domain.pad_geometry import shape_bounds
    indexed.extend((shape_bounds(shapes[item.id]), item) for item in board.terminals if item.id in shapes)
    rows = []
    net_name = lambda key: projection.nets[str(key)].name if str(key) in projection.nets else ""
    spatial_index = SpatialIndex()
    for item_bounds, item in indexed:
        spatial_index.insert(item_bounds, item)
    for item in spatial_index.query(bounds):
        if net_ids and str(item.net_id) not in net_ids:
            continue
        if isinstance(item, Trace):
            if str(item.layer_id) not in selected_layers:
                continue
            for index, segment in enumerate(item.segments):
                geometry = LineString(((segment.start.x / 1e6, segment.start.y / 1e6), (segment.end.x / 1e6, segment.end.y / 1e6))).buffer(item.width_nm / 2e6)
                if geometry.intersects(region):
                    rows.append((f"trace:{item.id}:{index:012}", "segment", (str(item.id), net_name(item.net_id), layer_map[str(item.layer_id)].name, um(segment.start.x), um(segment.start.y), um(segment.end.x), um(segment.end.y), um(item.width_nm))))
        elif isinstance(item, Via):
            start, end = layer_map[str(item.start_layer_id)], layer_map[str(item.end_layer_id)]
            low, high = sorted((start.order, end.order))
            if not any(low <= copper[key].order <= high for key in selected_layers):
                continue
            if Point(item.position.x / 1e6, item.position.y / 1e6).buffer(item.diameter_nm / 2e6).intersects(region):
                rows.append((f"via:{item.id}", "via", (str(item.id), net_name(item.net_id), um(item.position.x), um(item.position.y), um(item.drill_nm), um(item.diameter_nm), start.name, end.name)))
        elif selected_layers.intersection(str(key) for key in item.layer_ids) and shapes[item.id].intersects(region):
            rows.append((f"pad:{item.id}", "pad", {"uid": str(item.id), "component_uid": str(item.component_id), "pin_uid": str(item.pin_id), "pad_definition_uid": str(item.pad_id), "net": net_name(item.net_id), "layers": [copper[str(key)].name for key in item.layer_ids if str(key) in selected_layers], "geometry_mm": shapes[item.id].__geo_interface__}))
    for piece in filled_zones(board):
        if str(piece.layer_id) not in selected_layers or (net_ids and str(piece.net_id) not in net_ids) or not piece.geometry.intersects(region):
            continue
        rows.append((f"zone:{piece.id}", "zone", GeometryZone(uid=str(piece.id), net=net_name(piece.net_id), layer=layer_map[str(piece.layer_id)].name, filled_area_um2=round(piece.geometry.area * 1e6), polygon_ref=f"geom://{projection.board_id}/{projection.rev}/{piece.id}")))
    rows.sort(key=lambda row: row[0])
    if offset > len(rows):
        raise ValueError("Cursor is outside this result")
    end = min(offset + limit, len(rows))
    page = rows[offset:end]
    complete = end == len(rows)
    envelope = GeometrySlice(board_id=projection.board_id, rev=projection.rev, area_um=area_um, layers=[copper[key].name for key in sorted(selected_layers, key=lambda key: copper[key].order)], segments=[value for _, kind, value in page if kind == "segment"], vias=[value for _, kind, value in page if kind == "via"], zones=[value for _, kind, value in page if kind == "zone"], complete=complete, next_cursor=None if complete else cursors.next(end, binding))
    return {"geometry": packet(envelope), "pads": [value for _, kind, value in page if kind == "pad"], "total_rows": len(rows), "omitted": ["zone_polygon_vertices"], "geometry_convention": "Exact canonical copper intersection; returned complete primitives may extend beyond requested area. Segment/via coordinates rounded to integer um; pad polygons in explicit mm. Zone references identify derived fill at this revision."}
