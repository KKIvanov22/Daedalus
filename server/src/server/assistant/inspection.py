"""Bounded canonical inventory search and net/layer routing aggregates.

Inventory text is user/library data. Geometry summaries are mechanical
measurements, never a connectivity, clearance, impedance or current-rating check.
"""
from __future__ import annotations

import hashlib
import json
from math import fsum, hypot

from shapely import union_all
from shapely.geometry import LineString, box

from server.domain.board import LayerKind
from server.domain.zone_fill import filled_zones


def _page(rows, request, cursors, binding, *, cap, metadata):
    # Keep even 100-net Unicode queries inside the public cursor length limit.
    # The digest still binds every normalized query field, revision and limit.
    binding = {"inspection_query_sha256": hashlib.sha256(json.dumps({**binding, "limit": request.limit}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    offset = cursors.offset(request.cursor, binding)
    if offset > len(rows):
        raise ValueError("Cursor is outside this result")
    # Account for scope text as well as rows; reserve envelope/cursor/array bytes.
    end, size = offset, len(json.dumps(metadata, ensure_ascii=True, separators=(",", ":")).encode()) + 2048
    while end < min(offset + min(request.limit, cap), len(rows)):
        amount = len(json.dumps(rows[end], ensure_ascii=True, separators=(",", ":")).encode())
        if size + amount > 24000:
            break
        size += amount
        end += 1
    if end == offset and end < len(rows):
        raise ValueError("A result exceeds the page byte budget; narrow the scope")
    return rows[offset:end], end == len(rows), None if end == len(rows) else cursors.next(end, binding)


def _label(value, field, truncated, *, limit=255):
    if value is None:
        return None
    if len(value) > limit:
        truncated.append(field)
    return value[:limit]


def component_search(projection, request, cursors):
    query = request.query.strip().casefold()
    terms = query.split()
    kind = request.component_kind.casefold() if request.component_kind is not None else None
    net_ids = set()
    for name in request.nets:
        entity, key = projection.resolve(name)
        if entity != "net":
            raise ValueError("Net filters must identify nets")
        net_ids.add(key)
    binding = {"board_id": projection.board_id, "rev": projection.rev, "tool": "search_components", "query": query,
               "kind": kind, "side": request.side, "fitted": request.fitted, "nets": sorted(net_ids)}
    rows = []
    for key, instance in projection.components.items():
        definition = projection.definitions.get(instance.definition_id)
        footprint = projection.footprints.get(instance.footprint_id)
        if request.side is not None and instance.side != request.side:
            continue
        if request.fitted is not None and instance.fitted != request.fitted:
            continue
        if net_ids and not net_ids.intersection(projection.component_nets.get(key, ())):
            continue
        fields = {"ref": instance.reference, "value": instance.value, "kind": definition.generic_type if definition else "unknown",
                  "mpn": definition.mpn if definition else None, "manufacturer": definition.manufacturer if definition else None,
                  "name": definition.name if definition else None, "description": definition.description if definition else None,
                  "footprint": footprint.name if footprint else None}
        if kind is not None and fields["kind"].casefold() != kind:
            continue
        normalized = {name: (value or "").casefold() for name, value in fields.items()}
        if not all(any(term in value for value in normalized.values()) for term in terms):
            continue
        truncated = []
        row = {name: _label(value, name, truncated, limit=128) for name, value in fields.items() if name != "description"}
        rows.append({"uid": key, **row, "side": instance.side, "fitted": instance.fitted,
                     "matched_fields": [name for name, value in normalized.items() if any(term in value for term in terms)], "truncated_fields": truncated})
    rows.sort(key=lambda item: (projection.components[item["uid"]].reference.casefold(), projection.components[item["uid"]].reference, item["uid"]))
    data = {"total_matches": len(rows),
            "scope": {"query": query, "component_kind": kind, "side": request.side, "fitted": request.fitted, "net_ids_any": sorted(net_ids)},
            "match_semantics": "Case-insensitive literal substring terms; every term must match at least one inventory field. Empty query lists the filtered inventory. No semantic or specification inference.",
            "provenance": "saved_canonical_board_unverified_library_metadata", "omitted": ["pins", "full_description", "model_bindings"],
            "guidance": "Use a returned UID with get_component for exact component and pin details; truncated_fields identifies shortened metadata."}
    page, complete, cursor = _page(rows, request, cursors, binding, cap=50, metadata=data)
    return {**data, "components": page, "complete": complete, "next_cursor": cursor}, complete


def routing_summary(projection, request, cursors):
    if not request.target:
        raise ValueError("A net UID or unique name is required")
    kind, net_id = projection.resolve(request.target)
    if kind != "net":
        raise ValueError("Routing summary requires a net")
    board = projection._board
    all_layers = {str(layer.id): layer for layer in board.layers}
    copper = {key: layer for key, layer in all_layers.items() if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
    selected = set(copper) if not request.layers else set()
    for value in request.layers:
        matches = [key for key, layer in copper.items() if key == value or layer.name == value]
        if len(matches) != 1:
            raise ValueError("Choose unambiguous enabled copper layers by UID or name")
        selected.add(matches[0])
    region = None
    if request.area_um is not None:
        x0, y0, x1, y1 = request.area_um
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Routing area must have positive width and height")
        region = box(x0/1000, y0/1000, x1/1000, y1/1000)
    binding = {"board_id": projection.board_id, "rev": projection.rev, "tool": "get_routing_summary", "net_id": net_id,
               "layers": sorted(selected), "area_um": list(request.area_um) if request.area_um is not None else None}
    accum = {key: {"traces": set(), "segments": 0, "lengths": [], "widths": [], "vias": set(), "pads": set(), "zones": set(), "fill": []} for key in selected}
    for trace in board.traces:
        key = str(trace.layer_id)
        if str(trace.net_id) != net_id or key not in selected:
            continue
        for segment in trace.segments:
            if region is None:
                length = hypot(segment.end.x - segment.start.x, segment.end.y - segment.start.y)/1e6
            else:
                line = LineString(((segment.start.x/1e6, segment.start.y/1e6), (segment.end.x/1e6, segment.end.y/1e6)))
                if not line.intersects(region):
                    continue
                length = line.intersection(region).length
            data = accum[key]
            data["traces"].add(str(trace.id))
            data["segments"] += 1
            data["lengths"].append(length)
            data["widths"].append(trace.width_nm)
    def center_in_region(position):
        if request.area_um is None:
            return True
        x0, y0, x1, y1 = request.area_um
        return x0*1000 <= position.x <= x1*1000 and y0*1000 <= position.y <= y1*1000

    for via in board.vias:
        if str(via.net_id) != net_id or not center_in_region(via.position):
            continue
        start, end = all_layers.get(str(via.start_layer_id)), all_layers.get(str(via.end_layer_id))
        if start is None or end is None:
            raise ValueError("Net has a via with missing layer references")
        low, high = sorted((start.order, end.order))
        for key in selected:
            if low <= copper[key].order <= high:
                accum[key]["vias"].add(str(via.id))
    for pad in board.terminals:
        if str(pad.net_id) == net_id and center_in_region(pad.position):
            for key in selected.intersection(str(layer) for layer in pad.layer_ids):
                accum[key]["pads"].add(str(pad.id))
    for piece in filled_zones(board):
        key = str(piece.layer_id)
        if str(piece.net_id) != net_id or key not in selected:
            continue
        geometry = piece.geometry if region is None else piece.geometry.intersection(region)
        if geometry.area > 0:
            accum[key]["zones"].add(str(piece.zone_id))
            accum[key]["fill"].append(geometry)
    rows = []
    for key in sorted(selected, key=lambda key: (copper[key].order, key)):
        data = accum[key]
        truncated = []
        rows.append({"layer_id": key, "layer": _label(copper[key].name, "layer", truncated), "truncated_fields": truncated,
                     "trace_count": len(data["traces"]), "segment_count": data["segments"], "centerline_length_mm": fsum(data["lengths"]),
                     "width_min_nm": min(data["widths"], default=None), "width_max_nm": max(data["widths"], default=None),
                     "via_count": len(data["vias"]), "physical_pad_count": len(data["pads"]), "zone_count": len(data["zones"]),
                     "filled_zone_area_mm2": union_all(data["fill"]).area if data["fill"] else 0.0})
    totals = {"trace_count": len(set().union(*(data["traces"] for data in accum.values()))),
              "segment_count": sum(row["segment_count"] for row in rows), "centerline_length_mm": fsum(row["centerline_length_mm"] for row in rows),
              "width_min_nm": min((width for data in accum.values() for width in data["widths"]), default=None),
              "width_max_nm": max((width for data in accum.values() for width in data["widths"]), default=None),
              "via_count": len(set().union(*(data["vias"] for data in accum.values()))),
              "physical_pad_count": len(set().union(*(data["pads"] for data in accum.values()))),
              "zone_count": len(set().union(*(data["zones"] for data in accum.values()))),
              "filled_zone_area_mm2": fsum(row["filled_zone_area_mm2"] for row in rows)}
    truncated = []
    data = {"net": {"uid": net_id, "name": _label(projection.nets[net_id].name, "net.name", truncated)}, "truncated_fields": truncated,
            "scope": {"layer_ids": sorted(selected), "area_um": binding["area_um"], "net_id": net_id},
            "totals": totals, "total_layers": len(rows),
            "routing_status": "not_evaluated", "provenance": "canonical_geometry_and_derived_zone_fill",
            "conventions": ["Trace centerlines are summed per declared segment, clipped to the region when present; overlapping tracks are counted separately.",
                            "Widths are exact canonical nanometers. Length and area are computed in millimeters without DCP coordinate rounding.",
                            "Pad/via counts use centers inside the closed region; pads are physical terminals, not logical pins. Totals count each object once across layers.",
                            "Zone fill is unioned per layer before clipping/area measurement; outlines alone contribute no area. Area totals sum distinct physical layers.",
                            "Totals cover every requested enabled copper layer independently of layer pagination."],
            "limitations": ["Geometric totals do not establish copper connectivity, routing completeness, minimum clearance, impedance or safe current. Use ERC/DRC and explicit analysis inputs."]}
    page, complete, cursor = _page(rows, request, cursors, binding, cap=20, metadata=data)
    return {**data, "layers": page, "complete": complete, "next_cursor": cursor}, complete
