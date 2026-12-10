"""Strict, bounded KiCad ``.kicad_pcb`` importer with explicit fidelity reporting."""

from __future__ import annotations

import hashlib
import uuid
from math import cos, radians, sin
from dataclasses import dataclass, replace
from typing import Literal

from server.domain.board import Board, ComponentDefinition, ComponentInstance, FootprintGraphicKind, Graphic, GraphicKind, Layer, LayerKind, Net, PadTerminal, FootprintDefinition, PinDefinition, PinElectricalType, Trace, Via, ViaType, Zone
from server.domain.geometry import LineSegment, Point2D, Polygon, segments_intersect
from server.domain.units import UnitError, to_nm
from server.importers.kicad_curves import CurveApproximationError, arc_polyline, circle_polygon
from server.importers.kicad_sexpr import KicadImportError, _parse, _entries, _one
from server.importers.kicad_footprint import footprint_from_tree, _angle
from server.importers.kicad_models import resolve_models

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_IMPORT_ZONES = 1_000
MAX_ZONE_VERTICES = 512
MAX_OUTLINE_SEGMENTS = 1_000
EDGE_CHORD_ERROR_NM = 5_000


@dataclass(frozen=True, slots=True)
class ImportFeature:
    """A user-visible, machine-readable statement of import fidelity."""

    name: str
    status: Literal["supported", "partially_supported", "unsupported", "lossy"]
    detail: str


@dataclass(frozen=True, slots=True)
class ImportReport:
    source_format: str
    fidelity_warnings: tuple[str, ...]
    components_imported: int
    nets_imported: int
    traces_imported: int
    vias_imported: int
    features: tuple[ImportFeature, ...] = ()


def _point(node: list[object]) -> Point2D:
    try: return Point2D(to_nm(str(node[1])), to_nm(str(node[2])))
    except (IndexError, UnitError) as error: raise KicadImportError("Invalid KiCad coordinate") from error


def _id(namespace: uuid.UUID, *parts: str) -> uuid.UUID:
    return uuid.uuid5(namespace, "/".join(parts))


def _footprint_position(local: Point2D, origin: Point2D, rotation_degrees: int, side: str) -> Point2D:
    x = -local.x if side == "bottom" else local.x
    angle = radians(rotation_degrees)
    return Point2D(origin.x + round(x * cos(angle) - local.y * sin(angle)), origin.y + round(x * sin(angle) + local.y * cos(angle)))


def _footprint_local_position(board_point: Point2D, origin: Point2D, rotation_degrees: int, side: str) -> Point2D:
    """Convert KiCad's board-absolute property coordinates to canonical local coordinates."""
    dx, dy = board_point.x - origin.x, board_point.y - origin.y
    angle = radians(rotation_degrees)
    x = round(dx * cos(angle) + dy * sin(angle))
    y = round(-dx * sin(angle) + dy * cos(angle))
    return Point2D(-x if side == "bottom" else x, y)


def _layer_kind(name: str, kind: str) -> LayerKind:
    if name == "Edge.Cuts": return LayerKind.EDGE
    if "Cu" in name: return LayerKind.COPPER_PLANE if kind == "power" else LayerKind.COPPER_SIGNAL
    if "Mask" in name: return LayerKind.SOLDER_MASK
    if "Silk" in name: return LayerKind.SILKSCREEN
    return LayerKind.MECHANICAL


def _stroke_width(item: list[object]) -> int:
    """Return a safe default when optional KiCad stroke data is malformed."""
    stroke = _one(item, "stroke")
    width = _one(stroke, "width") if stroke else None
    if not width or len(width) < 2:
        return 150_000
    try:
        return to_nm(str(width[1]))
    except UnitError:
        return 150_000


def _silkscreen_graphics(tree: list[object], namespace: uuid.UUID, layers: dict[str, uuid.UUID]) -> list[Graphic]:
    graphics: list[Graphic] = []
    for index, item in enumerate(_entries(tree, "gr_line")):
        start, end, layer = _one(item, "start"), _one(item, "end"), _one(item, "layer")
        if not start or not end or not layer or len(layer) < 2:
            continue
        layer_name = str(layer[1])
        if "Silk" not in layer_name or layer_name not in layers:
            continue
        try:
            points = (_point(start), _point(end))
        except KicadImportError:
            continue
        graphics.append(Graphic(_id(namespace, "graphic", str(index)), layers[layer_name], GraphicKind.LINE, points, _stroke_width(item)))
    for index, item in enumerate(_entries(tree, "gr_rect")):
        start, end, layer = _one(item, "start"), _one(item, "end"), _one(item, "layer")
        if not start or not end or not layer or len(layer) < 2 or "Silk" not in str(layer[1]) or str(layer[1]) not in layers:
            continue
        try:
            first, second = _point(start), _point(end)
        except KicadImportError:
            continue
        points = (first, Point2D(second.x, first.y), second, Point2D(first.x, second.y))
        graphics.append(Graphic(_id(namespace, "graphic_rect", str(index)), layers[str(layer[1])], GraphicKind.POLYGON, points, _stroke_width(item)))
    return graphics


def _zone_geometry_supported(polygon: Polygon, outline: Polygon, cutouts: list[Polygon]) -> bool:
    boundaries = (outline, *cutouts)
    return (
        polygon.is_simple()
        and all(outline.contains(vertex) and not any(cutout.contains(vertex) for cutout in cutouts) for vertex in polygon.vertices)
        and not any(segments_intersect(zone_edge, boundary_edge) for zone_edge in polygon.edges() for boundary in boundaries for boundary_edge in boundary.edges())
        and not any(polygon.contains(cutout.vertices[0]) for cutout in cutouts)
    )


def _zones(
    tree: list[object], namespace: uuid.UUID, layers: list[Layer], nets: list[Net],
    net_by_number: dict[str, Net], outline: Polygon, cutouts: list[Polygon],
) -> tuple[list[Zone], tuple[str, ...]]:
    source_zones = _entries(tree, "zone")
    if len(source_zones) > MAX_IMPORT_ZONES:
        raise KicadImportError("KiCad board has too many zones")
    copper_layers = {layer.name: layer.id for layer in layers if layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
    net_by_name = {net.name: net for net in nets}
    imported: list[Zone] = []
    skipped_keepouts = 0
    skipped_other = 0
    for index, item in enumerate(source_zones):
        if _one(item, "keepout"):
            skipped_keepouts += 1
            continue
        layer = _one(item, "layer")
        net = _one(item, "net")
        polygons = _entries(item, "polygon")
        if _one(item, "layers") or not layer or len(layer) < 2 or not net or len(net) < 2 or len(polygons) != 1:
            skipped_other += 1
            continue
        layer_id = copper_layers.get(str(layer[1]))
        net_value = net_by_number.get(str(net[1])) or net_by_name.get(str(net[1]))
        points = _one(polygons[0], "pts")
        xy = _entries(points, "xy") if points else []
        if layer_id is None or net_value is None or not 3 <= len(xy) <= MAX_ZONE_VERTICES or len(points or []) != len(xy) + 1:
            skipped_other += 1
            continue
        clearance = _one(_one(item, "connect_pads"), "clearance") if _one(item, "connect_pads") else None
        thickness = _one(item, "min_thickness")
        priority = _one(item, "priority")
        try:
            polygon = Polygon(tuple(_point(point) for point in xy))
            clearance_nm = to_nm(str(clearance[1])) if clearance else 150_000
            thickness_nm = to_nm(str(thickness[1])) if thickness else 150_000
            priority_value = int(str(priority[1])) if priority else 0
        except (IndexError, UnitError, ValueError, KicadImportError):
            skipped_other += 1
            continue
        if clearance_nm < 0 or thickness_nm <= 0 or not _zone_geometry_supported(polygon, outline, cutouts):
            skipped_other += 1
            continue
        imported.append(Zone(_id(namespace, "zone", str(index)), net_value.id, (layer_id,), polygon, clearance_nm=clearance_nm, min_thickness_nm=thickness_nm, priority=priority_value))
    warnings: list[str] = []
    if imported:
        warnings.append(f"{len(imported)} copper zone outline(s) imported; pours are regenerated from the outline, not KiCad's filled polygons, and thermal settings were not preserved.")
    if skipped_keepouts:
        warnings.append(f"{skipped_keepouts} keepout zone(s) were not imported because KiCad per-object keepout rules cannot be represented faithfully.")
    if skipped_other:
        warnings.append(f"{skipped_other} unsupported or invalid zone(s) were not imported.")
    return imported, tuple(warnings)


def import_kicad_pcb(payload: bytes, *, source_name: str = "board.kicad_pcb") -> tuple[Board, ImportReport]:
    if not payload or len(payload) > MAX_INPUT_BYTES: raise KicadImportError("KiCad board input is empty or exceeds the 25 MiB import limit")
    try: text = payload.decode("utf-8")
    except UnicodeDecodeError as error: raise KicadImportError("KiCad board must be valid UTF-8") from error
    tree = _parse(text)
    if not tree or tree[0] != "kicad_pcb": raise KicadImportError("Expected a KiCad .kicad_pcb document")
    namespace = uuid.uuid5(uuid.NAMESPACE_URL, f"daedalus:kicad:{source_name}:{hashlib.sha256(payload).hexdigest()}")
    layers: list[Layer] = []
    layer_name_to_id: dict[str, uuid.UUID] = {}
    layers_node = _one(tree, "layers")
    if layers_node:
        for item in layers_node[1:]:
            if not isinstance(item, list) or len(item) < 3: continue
            try: order, name, kind = int(str(item[0])), str(item[1]), str(item[2])
            except ValueError: continue
            identifier = _id(namespace, "layer", name); layers.append(Layer(identifier, order, name, _layer_kind(name, kind))); layer_name_to_id[name] = identifier
    if not any(layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} for layer in layers): raise KicadImportError("KiCad board has no copper layers")
    nets: list[Net] = []; net_by_number: dict[str, Net] = {}
    for item in _entries(tree, "net"):
        if len(item) < 3: continue
        net = Net(_id(namespace, "net", str(item[1])), str(item[2])); nets.append(net); net_by_number[str(item[1])] = net
    traces: list[Trace] = []
    for index, item in enumerate(_entries(tree, "segment")):
        start, end, width, layer, net = _one(item, "start"), _one(item, "end"), _one(item, "width"), _one(item, "layer"), _one(item, "net")
        if not all((start, end, width, layer, net)) or str(layer[1]) not in layer_name_to_id or str(net[1]) not in net_by_number: continue
        try: traces.append(Trace(_id(namespace, "trace", str(index)), net_by_number[str(net[1])].id, layer_name_to_id[str(layer[1])], to_nm(str(width[1])), (LineSegment(_point(start), _point(end)),)))
        except (IndexError, UnitError, KicadImportError): continue
    vias: list[Via] = []; unsupported_via_count = 0
    for index, item in enumerate(_entries(tree, "via")):
        declared_type = str(item[1]) if len(item) > 1 and isinstance(item[1], str) else "through"
        if declared_type != "through":
            unsupported_via_count += 1
            continue
        at, size, drill, layers_item, net = _one(item, "at"), _one(item, "size"), _one(item, "drill"), _one(item, "layers"), _one(item, "net")
        if not all((at, size, drill, layers_item, net)) or len(layers_item) < 3 or str(net[1]) not in net_by_number: continue
        start, end = layer_name_to_id.get(str(layers_item[1])), layer_name_to_id.get(str(layers_item[2]))
        if start is None or end is None: continue
        try: vias.append(Via(_id(namespace, "via", str(index)), net_by_number[str(net[1])].id, _point(at), ViaType.THROUGH, to_nm(str(size[1])), to_nm(str(drill[1])), start, end))
        except (IndexError, UnitError, KicadImportError): continue
    outline, cutouts, approximated_curves = _outline(tree)
    zones, zone_warnings = _zones(tree, namespace, layers, nets, net_by_number, outline, cutouts)
    copper_layers = {layer.name: layer.id for layer in layers if layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
    components, definitions, footprints, terminals, footprint_warnings = _footprints(tree, namespace, copper_layers, net_by_number)
    membership = {net.id: [] for net in nets}
    for terminal in terminals:
        if terminal.net_id: membership[terminal.net_id].append(terminal.id)
    nets = [Net(net.id, net.name, tuple(membership[net.id])) for net in nets]
    graphics = _silkscreen_graphics(tree, namespace, layer_name_to_id)
    general = _one(tree, "general")
    thickness_node = _one(general, "thickness") if general else None
    try:
        thickness = to_nm(str(thickness_node[1])) if thickness_node else None
        if thickness is not None and not 0 < thickness <= 100_000_000:
            raise KicadImportError("Invalid board thickness")
    except (IndexError, UnitError) as error:
        raise KicadImportError("Invalid board thickness") from error
    board = Board(_id(namespace, "board"), source_name, outline, layers, nets, terminals, traces, vias, components=components, component_definitions=definitions, footprint_definitions=footprints, cutouts=cutouts, zones=zones, graphics=graphics, thickness_nm=thickness)
    report = ImportReport(
        "kicad_pcb",
        (
            "Complex board-level non-outline fabrication geometry is not supported by this importer.",
            *((f"{approximated_curves} curved Edge.Cuts primitive(s) approximated as straight segments with at most 0.005 mm nominal chord deviation; original curve parameters are not editable.",) if approximated_curves else ()),
            *zone_warnings,
            *footprint_warnings,
            *(
                (f"{unsupported_via_count} non-through via(s) were not imported.",)
                if unsupported_via_count
                else ()
            ),
        ),
        len(components),
        len(nets),
        len(traces),
        len(vias),
        (
            ImportFeature("layers", "supported", "Layer stack and copper layer mapping"),
            ImportFeature("components_and_pads", "supported", "Footprints, component instances, pads, and terminal mapping"),
            ImportFeature("package_geometry", "partially_supported", "Embedded drills, NPTH holes, circle/rectangle/oval/rounded/custom pads and package graphics; unsupported copper shapes are rejected"),
            ImportFeature("package_models", "partially_supported", "Declared references and transforms resolve only to pinned bundled models; unavailable models are reported without fetching external paths"),
            ImportFeature("nets_and_tracks", "supported", "Named nets and straight track segments"),
            ImportFeature("through_vias", "supported", "Through vias spanning imported layers"),
            ImportFeature("blind_buried_microvias", "unsupported", "Non-through vias are reported and excluded from the editable board"),
            ImportFeature("board_geometry", "lossy" if approximated_curves else "partially_supported", "Closed Edge.Cuts lines, rectangles, polygons, arcs, and circles with cutouts"),
            ImportFeature("graphics", "partially_supported", "Root-level silkscreen line and rectangle graphics"),
            ImportFeature("zones", "partially_supported", "Single-layer copper zone outlines and constraints are regenerated as pours; KiCad's filled polygons, thermal settings, and keepout rules are not preserved"),
            ImportFeature("edge_curves", "lossy", "Edge.Cuts arcs and circles are bounded polygonal approximations; Bezier edges are rejected"),
            ImportFeature("complex_graphics", "unsupported", "Non-outline arcs and complex fabrication primitives"),
        ),
    )
    return board, report


def _polygon_area(polygon: Polygon) -> int:
    return abs(sum(first.x * second.y - second.x * first.y for first, second in zip(polygon.vertices, polygon.vertices[1:] + polygon.vertices[:1])))


def _on_edge_cuts(item: list[object]) -> bool:
    layer = _one(item, "layer")
    return bool(layer and len(layer) > 1 and layer[1] == "Edge.Cuts")


def _outline(tree: list[object]) -> tuple[Polygon, list[Polygon], int]:
    if any(_on_edge_cuts(item) for name in ("gr_curve", "bezier") for item in _entries(tree, name)):
        raise KicadImportError("Bezier Edge.Cuts geometry cannot be imported faithfully")
    segments: list[LineSegment] = []
    approximated_curves = 0
    for item in _entries(tree, "gr_line"):
        if not _on_edge_cuts(item): continue
        start, end = _one(item, "start"), _one(item, "end")
        if not start or not end: raise KicadImportError("Edge.Cuts line is missing an endpoint")
        segments.append(LineSegment(_point(start), _point(end)))
    for item in _entries(tree, "gr_rect"):
        if not _on_edge_cuts(item): continue
        start, end = _one(item, "start"), _one(item, "end")
        if not start or not end: raise KicadImportError("Edge.Cuts rectangle is missing a corner")
        a, b = _point(start), _point(end)
        if a.x == b.x or a.y == b.y: raise KicadImportError("Edge.Cuts rectangle has zero area")
        vertices = (a, Point2D(b.x, a.y), b, Point2D(a.x, b.y))
        segments.extend(LineSegment(vertices[index], vertices[(index + 1) % 4]) for index in range(4))
    for item in _entries(tree, "gr_poly"):
        if not _on_edge_cuts(item): continue
        points = _one(item, "pts")
        xy = _entries(points, "xy") if points else []
        if len(xy) < 3 or len(points or []) != len(xy) + 1:
            raise KicadImportError("Edge.Cuts polygon has invalid points")
        if len(xy) > MAX_OUTLINE_SEGMENTS:
            raise KicadImportError("Edge.Cuts outline exceeds the supported segment limit")
        vertices = [_point(point) for point in xy]
        if vertices[0] == vertices[-1]: vertices.pop()
        if len(vertices) < 3: raise KicadImportError("Edge.Cuts polygon has too few corners")
        segments.extend(LineSegment(vertices[index], vertices[(index + 1) % len(vertices)]) for index in range(len(vertices)))
    for item in _entries(tree, "gr_arc"):
        if not _on_edge_cuts(item): continue
        start, mid, end = _one(item, "start"), _one(item, "mid"), _one(item, "end")
        if not start or not mid or not end: raise KicadImportError("Edge.Cuts arc is missing a point")
        try:
            points = arc_polyline(_point(start), _point(mid), _point(end), max_chord_error_nm=EDGE_CHORD_ERROR_NM, max_segments=MAX_OUTLINE_SEGMENTS - len(segments))
        except CurveApproximationError as error:
            raise KicadImportError(f"Edge.Cuts arc cannot be imported: {error}") from error
        segments.extend(LineSegment(a, b) for a, b in zip(points, points[1:]))
        approximated_curves += 1
    for item in _entries(tree, "gr_circle"):
        if not _on_edge_cuts(item): continue
        center, radius_point = _one(item, "center"), _one(item, "end")
        if not center or not radius_point: raise KicadImportError("Edge.Cuts circle is missing a point")
        try:
            points = circle_polygon(_point(center), _point(radius_point), max_chord_error_nm=EDGE_CHORD_ERROR_NM, max_segments=MAX_OUTLINE_SEGMENTS - len(segments))
        except CurveApproximationError as error:
            raise KicadImportError(f"Edge.Cuts circle cannot be imported: {error}") from error
        segments.extend(LineSegment(points[index], points[(index + 1) % len(points)]) for index in range(len(points)))
        approximated_curves += 1
    if not segments or len(segments) > MAX_OUTLINE_SEGMENTS:
        raise KicadImportError("Edge.Cuts outline is missing or exceeds the supported segment limit")
    adjacency: dict[Point2D, list[Point2D]] = {}
    remaining: set[frozenset[Point2D]] = set()
    for segment in segments:
        edge = frozenset((segment.start, segment.end))
        if len(edge) != 2 or edge in remaining:
            raise KicadImportError("Edge.Cuts contains a duplicate or zero-length edge")
        remaining.add(edge)
        adjacency.setdefault(segment.start, []).append(segment.end)
        adjacency.setdefault(segment.end, []).append(segment.start)
    if any(len(neighbors) != 2 or neighbors[0] == neighbors[1] for neighbors in adjacency.values()):
        raise KicadImportError("Edge.Cuts edges must form closed, non-branching loops")
    loops: list[Polygon] = []
    for segment in segments:
        first_edge = frozenset((segment.start, segment.end))
        if first_edge not in remaining: continue
        vertices = [segment.start]
        previous, current = segment.start, segment.end
        remaining.remove(first_edge)
        while current != vertices[0]:
            vertices.append(current)
            neighbors = adjacency[current]
            following = neighbors[0] if neighbors[0] != previous else neighbors[1]
            edge = frozenset((current, following))
            if edge not in remaining: raise KicadImportError("Edge.Cuts edges must form closed loops")
            remaining.remove(edge)
            previous, current = current, following
        if len(vertices) < 3: raise KicadImportError("Edge.Cuts loop has too few corners")
        polygon = Polygon(tuple(vertices))
        if not polygon.is_simple(): raise KicadImportError("Edge.Cuts loop crosses itself")
        loops.append(polygon)
    outline = max(loops, key=_polygon_area)
    cutouts = [polygon for polygon in loops if polygon is not outline]
    for cutout in cutouts:
        if not all(outline.contains(vertex) for vertex in cutout.vertices) or any(segments_intersect(edge, boundary) for edge in cutout.edges() for boundary in outline.edges()):
            raise KicadImportError("Edge.Cuts has a disconnected or touching inner loop")
    for index, first in enumerate(cutouts):
        for second in cutouts[index + 1:]:
            if first.contains(second.vertices[0]) or second.contains(first.vertices[0]) or any(segments_intersect(a, b) for a in first.edges() for b in second.edges()):
                raise KicadImportError("Edge.Cuts cutouts overlap or nest")
    return outline, cutouts, approximated_curves


def _footprints(tree: list[object], namespace: uuid.UUID, layers: dict[str, uuid.UUID], nets: dict[str, Net]) -> tuple[list[ComponentInstance], list[ComponentDefinition], list[FootprintDefinition], list[PadTerminal], tuple[str, ...]]:
    components: list[ComponentInstance] = []; definitions: list[ComponentDefinition] = []; footprints: list[FootprintDefinition] = []; terminals: list[PadTerminal] = []
    warnings: list[str] = []
    signature_id = uuid.UUID(int=0)
    component_by_signature: dict[ComponentDefinition, ComponentDefinition] = {}
    footprint_by_signature: dict[FootprintDefinition, FootprintDefinition] = {}
    # KiCad called footprint instances ``module`` through v5.  They are not
    # obsolete design data: normalize both spellings through one path.
    footprint_nodes = _entries(tree, "footprint") + _entries(tree, "module")
    for index, item in enumerate(footprint_nodes):
        name = str(item[1]) if len(item) > 1 else "unknown"; at = _one(item, "at") or ["at", "0", "0"]
        position, rotation = _point(at), _angle(at)
        footprint_layer = _one(item, "layer")
        side = "bottom" if footprint_layer and len(footprint_layer) > 1 and str(footprint_layer[1]) == "B.Cu" else "top"
        reference = next((str(prop[2]) for prop in _entries(item, "property") if len(prop) > 2 and prop[1] == "Reference"), None)
        if reference is None:
            reference = next((str(text[2]) for text in _entries(item, "fp_text") if len(text) > 2 and text[1] == "reference"), f"REF{index + 1}")
        component_id, definition_id, footprint_id = _id(namespace, "component", str(index)), _id(namespace, "definition", str(index)), _id(namespace, "footprint", str(index))
        try:
            parsed = footprint_from_tree(item, footprint_id, layers, strict=False, board_instance=True)
        except (ValueError, IndexError, TypeError, OverflowError) as error:
            raise KicadImportError(f"{reference}: invalid embedded footprint: {error}") from error

        # KiCad serializes pad/text angles as board-absolute angles, but their
        # positions are footprint-relative. On B.Cu the stored local geometry
        # is already mirrored. Undo that mirror here so canonical component
        # transforms apply it exactly once. See KiCad 9 parsePAD/parsePCB_TEXT.
        bottom = side == "bottom"
        def local_point(point: Point2D) -> Point2D:
            return Point2D(-point.x, point.y) if bottom else point
        def local_angle(angle: int) -> int:
            relative = angle - rotation
            return (-relative if bottom else relative) % 360
        copper_ids = list(layers.values())
        def local_layers(ids: tuple[uuid.UUID, ...]) -> tuple[uuid.UUID, ...]:
            if not bottom or len(copper_ids) < 2:
                return ids
            return tuple(copper_ids[-1] if layer == copper_ids[0] else copper_ids[0] if layer == copper_ids[-1] else layer for layer in ids)
        pads = tuple(replace(pad, local_position=local_point(pad.local_position), rotation_degrees=local_angle(pad.rotation_degrees),
                             copper_layer_ids=local_layers(pad.copper_layer_ids), custom_outline=tuple(local_point(point) for point in pad.custom_outline)) for pad in parsed.footprint.pads)
        property_graphic_indices = set(parsed.board_property_graphic_indices)
        graphics = tuple(replace(graphic,
                                 points=tuple(point if graphic_index in property_graphic_indices else local_point(point) for point in graphic.points),
                                 rotation_degrees=local_angle(graphic.rotation_degrees) if graphic.kind == FootprintGraphicKind.TEXT else graphic.rotation_degrees)
                         for graphic_index, graphic in enumerate(parsed.footprint.graphics))
        graphics = tuple(replace(graphic, points=(_footprint_local_position(graphic.points[0], position, rotation, side),))
                         if graphic_index in property_graphic_indices and graphic.points else graphic
                         for graphic_index, graphic in enumerate(graphics))
        models, model_warnings = resolve_models(parsed.model_references)
        footprint = replace(parsed.footprint, pads=pads, graphics=graphics, models=models,
                            courtyard=Polygon(tuple(local_point(point) for point in parsed.footprint.courtyard.vertices)) if parsed.footprint.courtyard else None)
        warnings.extend(f"{reference}: {warning}" for warning in (*parsed.warnings, *model_warnings))
        pins: dict[str, PinDefinition] = {}
        component_terminals: list[PadTerminal] = []
        for pad_index, (pad, raw_pad) in enumerate(zip(pads, _entries(item, "pad"), strict=True)):
            if not pad.copper_layer_ids:
                continue
            number = pad.terminal_number or pad.number
            pin = pins.setdefault(number, PinDefinition(_id(namespace, "pin", str(index), number), number, electrical_type=PinElectricalType.PASSIVE))
            net_entry = _one(raw_pad, "net")
            net_number = str(net_entry[1]) if net_entry and len(net_entry) > 1 else "0"
            net = nets.get(net_number)
            if net_number != "0" and net is None:
                raise KicadImportError(f"{reference}: pad references an unknown net")
            # KiCad net 0 means unassigned copper, not a shared empty-name net.
            component_terminals.append(PadTerminal(_id(namespace, "terminal", str(index), str(pad_index)), component_id, pin.id, pad.id,
                net.id if net_number != "0" and net else None, _footprint_position(pad.local_position, position, rotation, side),
                local_layers(pad.copper_layer_ids), max(pad.size_x_nm, pad.size_y_nm) // 2))
        properties = {str(prop[1]): str(prop[2]) for prop in _entries(item, "property") if len(prop) > 2}
        value = properties.pop("Value", next((str(text[2]) for text in _entries(item, "fp_text") if len(text) > 2 and text[1] == "value"), ""))
        properties.pop("Reference", None)
        candidate_definition = ComponentDefinition(definition_id, name, tuple(pins.values()))
        definition_signature = replace(candidate_definition, id=signature_id,
                                        pins=tuple(replace(pin, id=signature_id) for pin in candidate_definition.pins))
        definition = component_by_signature.get(definition_signature)
        if definition is None:
            definition = candidate_definition
            component_by_signature[definition_signature] = definition
            definitions.append(definition)
        pin_ids = {candidate.id: shared.id for candidate, shared in zip(candidate_definition.pins, definition.pins, strict=True)}

        footprint_signature = replace(footprint, id=signature_id,
                                      pads=tuple(replace(pad, id=signature_id) for pad in footprint.pads))
        shared_footprint = footprint_by_signature.get(footprint_signature)
        if shared_footprint is None:
            shared_footprint = footprint
            footprint_by_signature[footprint_signature] = shared_footprint
            footprints.append(shared_footprint)
        pad_ids = {candidate.id: shared.id for candidate, shared in zip(footprint.pads, shared_footprint.pads, strict=True)}

        terminals.extend(replace(terminal, pin_id=pin_ids[terminal.pin_id], pad_id=pad_ids[terminal.pad_id])
                         for terminal in component_terminals)
        components.append(ComponentInstance(component_id, definition.id, shared_footprint.id, reference, position, rotation, side, value=value, properties=properties))
    return components, definitions, footprints, terminals, tuple(warnings)
