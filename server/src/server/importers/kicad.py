"""Strict, bounded KiCad ``.kicad_pcb`` importer for the MVP interchange path."""

from __future__ import annotations

import hashlib
import re
import uuid
from math import cos, radians, sin
from dataclasses import dataclass
from typing import Iterator, Literal

from server.domain.board import Board, ComponentDefinition, ComponentInstance, Graphic, GraphicKind, Layer, LayerKind, Net, PadTerminal, PadDefinition, FootprintDefinition, PinDefinition, PinElectricalType, Trace, Via, ViaType
from server.domain.geometry import LineSegment, Point2D, Polygon
from server.domain.units import UnitError, to_nm

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_NODES = 250_000
MAX_DEPTH = 200
_TOKEN = re.compile(r'\s*(?:;[^\r\n]*|("(?:\\.|[^"\\])*")|([^\s()]+)|(\()|(\)))')


class KicadImportError(ValueError):
    """A controlled failure for malformed, unsupported, or excessive input."""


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


def _tokens(text: str) -> Iterator[str]:
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            if text[position:].isspace():
                return
            raise KicadImportError("Unexpected token in KiCad board file")
        position = match.end()
        quoted, atom, open_paren, close_paren = match.groups()
        if quoted is not None:
            yield bytes(quoted[1:-1], "utf-8").decode("unicode_escape")
        elif atom is not None: yield atom
        elif open_paren: yield "("
        elif close_paren: yield ")"


def _parse(text: str) -> list[object]:
    root: list[object] = []
    stack = [root]
    count = 0
    for token in _tokens(text):
        count += 1
        if count > MAX_NODES: raise KicadImportError("KiCad board has too many syntax nodes")
        if token == "(":
            if len(stack) >= MAX_DEPTH: raise KicadImportError("KiCad board nesting is too deep")
            nested: list[object] = []; stack[-1].append(nested); stack.append(nested)
        elif token == ")":
            if len(stack) == 1: raise KicadImportError("Unbalanced closing parenthesis")
            stack.pop()
        else: stack[-1].append(token)
    if len(stack) != 1 or len(root) != 1 or not isinstance(root[0], list): raise KicadImportError("Invalid KiCad S-expression")
    return root[0]


def _entries(tree: list[object], name: str) -> list[list[object]]:
    return [item for item in tree[1:] if isinstance(item, list) and item and item[0] == name]


def _one(tree: list[object], name: str) -> list[object] | None:
    return next(iter(_entries(tree, name)), None)


def _point(node: list[object]) -> Point2D:
    try: return Point2D(to_nm(str(node[1])), to_nm(str(node[2])))
    except (IndexError, UnitError) as error: raise KicadImportError("Invalid KiCad coordinate") from error


def _id(namespace: uuid.UUID, *parts: str) -> uuid.UUID:
    return uuid.uuid5(namespace, "/".join(parts))


def _footprint_position(local: Point2D, origin: Point2D, rotation_degrees: int, side: str) -> Point2D:
    x = -local.x if side == "bottom" else local.x
    angle = radians(rotation_degrees)
    return Point2D(origin.x + round(x * cos(angle) - local.y * sin(angle)), origin.y + round(x * sin(angle) + local.y * cos(angle)))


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
    outline, cutouts = _outline(tree)
    components, definitions, footprints, terminals = _footprints(tree, namespace, layer_name_to_id, net_by_number)
    membership = {net.id: [] for net in nets}
    for terminal in terminals:
        if terminal.net_id: membership[terminal.net_id].append(terminal.id)
    nets = [Net(net.id, net.name, tuple(membership[net.id])) for net in nets]
    graphics = _silkscreen_graphics(tree, namespace, layer_name_to_id)
    board = Board(_id(namespace, "board"), source_name, outline, layers, nets, terminals, traces, vias, components=components, component_definitions=definitions, footprint_definitions=footprints, cutouts=cutouts, graphics=graphics)
    report = ImportReport(
        "kicad_pcb",
        (
            "Zones, arcs, and unsupported fabrication geometry were not imported into the editable board.",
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
            ImportFeature("nets_and_tracks", "supported", "Named nets and straight track segments"),
            ImportFeature("through_vias", "supported", "Through vias spanning imported layers"),
            ImportFeature("blind_buried_microvias", "unsupported", "Non-through vias are reported and excluded from the editable board"),
            ImportFeature("board_geometry", "partially_supported", "Simple Edge.Cuts outlines and rectangular cutouts"),
            ImportFeature("graphics", "partially_supported", "Root-level silkscreen line and rectangle graphics"),
            ImportFeature("zones_and_arcs", "unsupported", "Copper zones, arc geometry, and complex fabrication primitives"),
        ),
    )
    return board, report


def _polygon_area(polygon: Polygon) -> int:
    return abs(sum(first.x * second.y - second.x * first.y for first, second in zip(polygon.vertices, polygon.vertices[1:] + polygon.vertices[:1])))


def _outline(tree: list[object]) -> tuple[Polygon, list[Polygon]]:
    rectangles: list[Polygon] = []
    for rect in _entries(tree, "gr_rect"):
        if (_one(rect, "layer") or [None, None])[1] != "Edge.Cuts": continue
        start, end = _one(rect, "start"), _one(rect, "end")
        if not start or not end: continue
        try:
            a, b = _point(start), _point(end); rectangles.append(Polygon((a, Point2D(b.x, a.y), b, Point2D(a.x, b.y))))
        except KicadImportError: continue
    if rectangles:
        outline = max(rectangles, key=_polygon_area)
        cutouts = [polygon for polygon in rectangles if polygon is not outline and all(outline.contains(vertex) for vertex in polygon.vertices)]
        return outline, cutouts
    lines = [item for item in _entries(tree, "gr_line") if (_one(item, "layer") or [None, None])[1] == "Edge.Cuts"]
    points = [_point(_one(item, "start")) for item in lines if _one(item, "start")]
    if len(points) >= 3:
        polygon = Polygon(tuple(points))
        if polygon.is_simple(): return polygon, []
    raise KicadImportError("A simple Edge.Cuts board outline is required for MVP import")


def _footprints(tree: list[object], namespace: uuid.UUID, layers: dict[str, uuid.UUID], nets: dict[str, Net]) -> tuple[list[ComponentInstance], list[ComponentDefinition], list[FootprintDefinition], list[PadTerminal]]:
    components: list[ComponentInstance] = []; definitions: list[ComponentDefinition] = []; footprints: list[FootprintDefinition] = []; terminals: list[PadTerminal] = []
    # KiCad called footprint instances ``module`` through v5.  They are not
    # obsolete design data: normalize both spellings through one path.
    footprint_nodes = _entries(tree, "footprint") + _entries(tree, "module")
    for index, item in enumerate(footprint_nodes):
        name = str(item[1]) if len(item) > 1 else "unknown"; at = _one(item, "at") or ["at", "0", "0"]
        try:
            position = _point(at); rotation = int(round(float(str(at[3])))) % 360 if len(at) > 3 else 0
        except (KicadImportError, ValueError): continue
        footprint_layer = _one(item, "layer")
        side = "bottom" if footprint_layer and len(footprint_layer) > 1 and str(footprint_layer[1]) == "B.Cu" else "top"
        reference = next((str(prop[2]) for prop in _entries(item, "property") if len(prop) > 2 and prop[1] == "Reference"), None)
        if reference is None:
            reference = next((str(text[2]) for text in _entries(item, "fp_text") if len(text) > 2 and text[1] == "reference"), f"REF{index + 1}")
        component_id, definition_id, footprint_id = _id(namespace, "component", str(index)), _id(namespace, "definition", str(index)), _id(namespace, "footprint", str(index))
        pins: list[PinDefinition] = []; pads: list[PadDefinition] = []
        for pad_index, pad in enumerate(_entries(item, "pad")):
            if len(pad) < 2: continue
            number = str(pad[1]); pad_at, size, pad_layers = _one(pad, "at") or ["at", "0", "0"], _one(pad, "size"), _one(pad, "layers")
            if not size or not pad_layers: continue
            try: local, sx, sy = _point(pad_at), to_nm(str(size[1])), to_nm(str(size[2]))
            except (IndexError, UnitError, KicadImportError): continue
            copper = tuple(identifier for layer_name, identifier in layers.items() if layer_name in pad_layers[1:] or "*.Cu" in pad_layers[1:])
            if not copper: continue
            pin_id, pad_id = _id(namespace, "pin", str(index), number), _id(namespace, "pad", str(index), number)
            pins.append(PinDefinition(pin_id, number, electrical_type=PinElectricalType.PASSIVE)); pads.append(PadDefinition(pad_id, number, local, sx, sy, copper))
            net_entry = _one(pad, "net"); net = nets.get(str(net_entry[1])) if net_entry and len(net_entry) > 1 else None
            terminals.append(PadTerminal(_id(namespace, "terminal", str(index), str(pad_index)), component_id, pin_id, pad_id, net.id if net else None, _footprint_position(local, position, rotation, side), copper, min(sx, sy) // 2))
        definitions.append(ComponentDefinition(definition_id, name, tuple(pins))); footprints.append(FootprintDefinition(footprint_id, name, tuple(pads))); components.append(ComponentInstance(component_id, definition_id, footprint_id, reference, position, rotation, side))
    return components, definitions, footprints, terminals
