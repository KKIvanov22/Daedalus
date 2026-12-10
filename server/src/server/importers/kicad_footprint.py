"""Bounded KiCad package reader. Model paths are metadata, never filesystem input."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from math import cos, hypot, isfinite, radians, sin
from shapely import union_all
from shapely.geometry import Point, Polygon as ShapePolygon, box

from server.domain.board import FootprintDefinition, FootprintGraphic, FootprintGraphicKind, FootprintGraphicLayer, PadDefinition
from server.domain.geometry import Point2D, Polygon
from server.domain.units import to_nm
from .kicad_curves import arc_polyline
from .kicad_sexpr import KicadImportError, _entries, _one, _parse

MAX_FOOTPRINT_BYTES = 2 * 1024 * 1024
MAX_PADS = 512
MAX_GRAPHICS = 4096
CHORD_ERROR_NM = 10_000
_LAYERS = {"SilkS": FootprintGraphicLayer.SILKSCREEN, "Fab": FootprintGraphicLayer.FABRICATION,
           "CrtYd": FootprintGraphicLayer.COURTYARD}


@dataclass(frozen=True, slots=True)
class ModelReference:
    path: str
    translation_mm: tuple[float, float, float]
    rotation_deg: tuple[float, float, float]
    scale: tuple[float, float, float]
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class ParsedFootprint:
    footprint: FootprintDefinition
    model_references: tuple[ModelReference, ...]
    warnings: tuple[str, ...]
    board_property_graphic_indices: tuple[int, ...] = ()


def _point(node: list[object] | None) -> Point2D:
    if node is None or len(node) < 3:
        raise KicadImportError("Missing footprint coordinate")
    return Point2D(to_nm(str(node[1])), to_nm(str(node[2])))


def _angle(node: list[object] | None) -> int:
    try:
        value = float(str(node[3])) if node and len(node) > 3 else 0.0
    except (ValueError, TypeError) as error:
        raise KicadImportError("Invalid footprint rotation") from error
    if not isfinite(value) or not value.is_integer():
        raise KicadImportError("Fractional footprint rotations are unsupported")
    # KiCad's positive angles are counterclockwise in its downward Y axis.
    # Canonical geometry uses the usual x*cos-y*sin rotation in that axis.
    return -int(value) % 360


def _vector(node: list[object], name: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    entry = _one(node, name)
    if entry is None:
        return default
    xyz = _one(entry, "xyz")
    if xyz is None or len(xyz) != 4:
        raise KicadImportError("Invalid model transform")
    values = tuple(float(str(item)) for item in xyz[1:])
    if not all(isfinite(item) and abs(item) <= 1_000_000 for item in values):
        raise KicadImportError("Invalid model transform")
    return values  # type: ignore[return-value]


def parse_footprint(source: bytes, namespace: uuid.UUID, copper_layers: dict[str, uuid.UUID], *, strict: bool = True) -> ParsedFootprint:
    if len(source) > MAX_FOOTPRINT_BYTES:
        raise KicadImportError("Footprint exceeds size limit")
    try:
        return footprint_from_tree(_parse(source.decode("utf-8-sig")), namespace, copper_layers, strict=strict)
    except (ValueError, IndexError, TypeError, OverflowError) as error:
        if isinstance(error, KicadImportError):
            raise
        raise KicadImportError(f"Invalid footprint: {error}") from error


def footprint_from_tree(tree: list[object], namespace: uuid.UUID, copper_layers: dict[str, uuid.UUID], *, strict: bool = True, board_instance: bool = False) -> ParsedFootprint:
    if len(tree) < 2 or tree[0] not in {"footprint", "module"}:
        raise KicadImportError("Expected a KiCad footprint")
    warnings: list[str] = []

    def unsupported(message: str) -> None:
        if strict:
            raise KicadImportError(message)
        warnings.append(message)

    raw_pads = _entries(tree, "pad")
    if len(raw_pads) > MAX_PADS:
        raise KicadImportError("Footprint has too many pads")
    pads: list[PadDefinition] = []
    for index, node in enumerate(raw_pads):
        if len(node) < 4:
            raise KicadImportError("Invalid footprint pad")
        number, pad_type, shape = map(str, node[1:4])
        if pad_type not in {"smd", "thru_hole", "np_thru_hole"} or shape not in {"circle", "rect", "oval", "roundrect", "custom"}:
            # Copper must never be silently dropped, even in a lossy import.
            raise KicadImportError(f"Unsupported footprint pad: {pad_type}/{shape}")
        at = _one(node, "at") or ["at", "0", "0"]
        size = _point(_one(node, "size"))
        if min(size.x, size.y) <= 0 or max(size.x, size.y) > 1_000_000_000:
            raise KicadImportError("Invalid pad dimensions")
        if shape == "circle" and size.x != size.y:
            raise KicadImportError("Circular pad must have equal dimensions")
        drill_node = _one(node, "drill")
        if drill_node and (len(drill_node) != 2 or str(drill_node[1]) == "oval"):
            raise KicadImportError("Slotted or offset drills are unsupported")
        drill = to_nm(str(drill_node[1])) if drill_node else None
        plated = pad_type != "np_thru_hole"
        if pad_type != "smd" and drill is None or drill is not None and (drill <= 0 or plated and drill >= min(size.x, size.y)):
            raise KicadImportError("Invalid pad drill")
        layer_node = _one(node, "layers") or []
        layers = tuple(layer_id for name, layer_id in copper_layers.items() if name in layer_node[1:] or "*.Cu" in layer_node[1:]) if plated else ()
        if plated and not layers:
            raise KicadImportError("Pad has no supported copper layer")
        ratio_node = _one(node, "roundrect_rratio")
        ratio = float(str(ratio_node[1])) if ratio_node else 0.25
        if not isfinite(ratio) or not 0 <= ratio <= 0.5:
            raise KicadImportError("Invalid rounded rectangle ratio")
        mask = _one(node, "solder_mask_margin")
        custom_outline: tuple[Point2D, ...] = ()
        if shape == "custom":
            options, primitives = _one(node, "options"), _one(node, "primitives")
            anchor = _one(options, "anchor") if options else None
            if not anchor or anchor[1] not in {"circle", "rect"} or not primitives or len(primitives) > 33:
                raise KicadImportError("Unsupported custom pad primitives")
            shapes = [Point(0, 0).buffer(size.x / 2, quad_segs=64) if anchor[1] == "circle" else box(-size.x / 2, -size.y / 2, size.x / 2, size.y / 2)]
            for primitive in primitives[1:]:
                if not isinstance(primitive, list) or _one(primitive, "fill") != ["fill", "yes"] or _one(primitive, "width") not in (None, ["width", "0"]):
                    raise KicadImportError("Unsupported custom pad primitive")
                if primitive[0] == "gr_poly":
                    pts = _one(primitive, "pts")
                    points = tuple(_point(point) for point in _entries(pts, "xy")) if pts else ()
                    if not 3 <= len(points) <= 512 or not Polygon(points).is_simple():
                        raise KicadImportError("Invalid custom pad polygon")
                    shapes.append(ShapePolygon([(point.x, point.y) for point in points]))
                elif primitive[0] == "gr_circle":
                    center, end = _point(_one(primitive, "center")), _point(_one(primitive, "end"))
                    shapes.append(Point(center.x, center.y).buffer(hypot(end.x - center.x, end.y - center.y), quad_segs=64))
                else:
                    raise KicadImportError("Unsupported custom pad primitive")
            copper = union_all(shapes)
            if not isinstance(copper, ShapePolygon) or copper.interiors or not copper.is_valid or len(copper.exterior.coords) > 513:
                raise KicadImportError("Custom pad must have one bounded simple outline")
            custom_outline = tuple(Point2D(round(x), round(y)) for x, y in copper.exterior.coords[:-1])
        pads.append(PadDefinition(uuid.uuid5(namespace, f"pad:{index}:{number}"), number, _point(at), size.x, size.y, layers,
                                  drill, number, shape, _angle(at), plated,
                                  to_nm(str(mask[1])) if mask else None, any("Paste" in str(layer) for layer in layer_node), ratio, custom_outline))

    graphics: list[FootprintGraphic] = []
    board_property_graphic_indices: list[int] = []
    graphic_nodes = [node for node in tree[2:] if isinstance(node, list) and node and (str(node[0]).startswith("fp_") or node[0] == "property")]
    if len(graphic_nodes) > MAX_GRAPHICS:
        raise KicadImportError("Footprint has too many graphics")
    for node in graphic_nodes:
        layer_node = _one(node, "layer")
        layer_name = str(layer_node[1]) if layer_node and len(layer_node) > 1 else ""
        layer = _LAYERS.get(layer_name.split(".")[-1])
        if layer is None:
            continue
        stroke = _one(node, "stroke")
        width = _one(stroke, "width") if stroke else _one(node, "width")
        width_nm = to_nm(str(width[1])) if width else 150_000
        kind = str(node[0])
        if kind in {"fp_line", "fp_rect"}:
            points = (_point(_one(node, "start")), _point(_one(node, "end")))
            graphics.append(FootprintGraphic(FootprintGraphicKind.LINE if kind == "fp_line" else FootprintGraphicKind.RECTANGLE, layer, points, width_nm))
        elif kind == "fp_circle":
            center, end = _point(_one(node, "center")), _point(_one(node, "end"))
            graphics.append(FootprintGraphic(FootprintGraphicKind.CIRCLE, layer, (center,), width_nm, radius_nm=round(hypot(end.x - center.x, end.y - center.y))))
        elif kind == "fp_arc":
            if _one(node, "mid") is None and (angle_node := _one(node, "angle")):
                # Legacy arcs store center/start/sweep. Unlike pad angles, the
                # old arc sweep has the usual sign in the downward Y axis.
                center, start = _point(_one(node, "start")), _point(_one(node, "end"))
                sweep = float(str(angle_node[1]))
                if not isfinite(sweep) or not 0 < abs(sweep) < 360:
                    raise KicadImportError("Unsupported legacy footprint arc sweep")
                def arc_point(fraction: float) -> Point2D:
                    angle = radians(sweep * fraction)
                    x, y = start.x - center.x, start.y - center.y
                    return Point2D(center.x + round(x * cos(angle) - y * sin(angle)), center.y + round(x * sin(angle) + y * cos(angle)))
                points = arc_polyline(start, arc_point(.5), arc_point(1), max_chord_error_nm=CHORD_ERROR_NM, max_segments=512)
            else:
                points = arc_polyline(_point(_one(node, "start")), _point(_one(node, "mid")), _point(_one(node, "end")), max_chord_error_nm=CHORD_ERROR_NM, max_segments=512)
            graphics.extend(FootprintGraphic(FootprintGraphicKind.LINE, layer, (start, end), width_nm) for start, end in zip(points, points[1:]))
        elif kind == "fp_poly":
            pts = _one(node, "pts")
            points = tuple(_point(point) for point in _entries(pts, "xy")) if pts else ()
            if not 3 <= len(points) <= 512:
                raise KicadImportError("Invalid footprint polygon")
            graphics.append(FootprintGraphic(FootprintGraphicKind.POLYGON, layer, points, width_nm))
        elif kind in {"fp_text", "property"}:
            if len(node) < 3:
                raise KicadImportError("Invalid footprint text")
            at = _one(node, "at") or ["at", "0", "0"]
            effects = _one(node, "effects")
            font = _one(effects, "font") if effects else None
            size = _one(font, "size") if font else None
            hidden = "hide" in node or _one(node, "hide") == ["hide", "yes"] or bool(effects and "hide" in effects)
            text = "${REFERENCE}" if str(node[1]).lower() == "reference" else "${VALUE}" if str(node[1]).lower() == "value" else str(node[2])
            graphics.append(FootprintGraphic(FootprintGraphicKind.TEXT, layer, (_point(at),), width_nm, text=text,
                                             rotation_degrees=_angle(at), text_size_nm=to_nm(str(size[1])) if size else 1_000_000, hidden=hidden))
            if board_instance and kind == "property":
                board_property_graphic_indices.append(len(graphics) - 1)
        else:
            unsupported(f"Unsupported footprint graphic: {kind}")
    if len(graphics) > MAX_GRAPHICS:
        raise KicadImportError("Expanded footprint graphics exceed limit")

    courtyard_points: list[Point2D] = []
    for graphic in graphics:
        if graphic.layer == FootprintGraphicLayer.COURTYARD:
            courtyard_points.extend(graphic.points)
    courtyard = None
    if courtyard_points:
        # Conservative envelope; original courtyard strokes remain in graphics.
        x0, x1 = min(p.x for p in courtyard_points), max(p.x for p in courtyard_points)
        y0, y1 = min(p.y for p in courtyard_points), max(p.y for p in courtyard_points)
        if x0 < x1 and y0 < y1:
            courtyard = Polygon((Point2D(x0, y0), Point2D(x1, y0), Point2D(x1, y1), Point2D(x0, y1)))
    models: list[ModelReference] = []
    for node in _entries(tree, "model"):
        if len(node) < 2 or len(str(node[1])) > 1024:
            raise KicadImportError("Invalid model reference")
        scale = _vector(node, "scale", (1.0, 1.0, 1.0))
        if min(scale) <= 0:
            raise KicadImportError("Invalid model scale")
        models.append(ModelReference(str(node[1]), _vector(node, "offset", (0.0, 0.0, 0.0)), _vector(node, "rotate", (0.0, 0.0, 0.0)), scale, _one(node, "hide") == ["hide", "yes"]))
    if len(models) > 32:
        raise KicadImportError("Too many footprint model references")
    return ParsedFootprint(FootprintDefinition(namespace, str(tree[1]), tuple(pads), courtyard=courtyard, graphics=tuple(graphics), source_type="kicad"), tuple(models), tuple(warnings), tuple(board_property_graphic_indices))
