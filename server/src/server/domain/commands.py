"""Deterministic canonical-board operations used by UI, API, and future agents."""

from __future__ import annotations

import uuid
from dataclasses import replace
from itertools import chain
from math import cos, radians, sin
from typing import Any

from .board import Board, ComponentDefinition, ComponentInstance, FootprintDefinition, Graphic, GraphicKind, LayerKind, Net, NetClass, PadTerminal, PinDefinition, PinElectricalType, Trace, Via, ViaType, Zone
from .geometry import LineSegment, Point2D, Polygon, segments_intersect
from .zone_fill import zone_geometry_valid
from .serialization import footprint_from_payload, CanonicalPayloadError
from .design_rules import valid_rule_value


class CommandError(ValueError): pass

MAX_COMMIT_OPERATIONS = 1_000
MAX_PREVIEW_OPERATIONS = 10_000

def _id(value: Any, field: str) -> uuid.UUID:
    try: return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as error: raise CommandError(f"{field} must be a UUID") from error

def _integer(value: Any, field: str, *, minimum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or (minimum is not None and value < minimum): raise CommandError(f"{field} is invalid")
    return value

def _name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not (1 <= len(value.strip()) <= 160): raise CommandError(f"{field} must be 1-160 characters")
    normalized = value.strip()
    if any(ord(character) < 32 for character in normalized): raise CommandError(f"{field} contains control characters")
    return normalized

def _text(value: Any, field: str, *, maximum: int = 1_000) -> str:
    if not isinstance(value, str) or len(value) > maximum or any(ord(character) < 32 for character in value): raise CommandError(f"{field} is invalid")
    return value

def _properties(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or len(value) > 64: raise CommandError("properties must contain at most 64 entries")
    result: dict[str, str] = {}
    for key, item in value.items():
        normalized_key = _name(key, "property key")
        if len(normalized_key) > 80: raise CommandError("property key is too long")
        result[normalized_key] = _text(item, "property value")
    return result

def _point(value: Any, field: str) -> Point2D:
    if not isinstance(value, dict): raise CommandError(f"{field} is required")
    return Point2D(_integer(value.get("x"), f"{field}.x"), _integer(value.get("y"), f"{field}.y"))

def _validate_route_segment(segment: LineSegment) -> None:
    delta_x, delta_y = abs(segment.end.x - segment.start.x), abs(segment.end.y - segment.start.y)
    if (delta_x == 0 and delta_y == 0) or (delta_x and delta_y and delta_x != delta_y): raise CommandError("Track segments must be horizontal, vertical, or 45 degrees")

def _validate_copper_segment(board: Board, segment: LineSegment, width_nm: int) -> None:
    """Reject copper that leaves the manufacturable area, including concave outlines."""
    boundaries = (board.outline, *board.cutouts)
    if (not board.outline.contains(segment.start) or not board.outline.contains(segment.end)
        or any(cutout.contains(point) for cutout in board.cutouts for point in (segment.start, segment.end))
        or any(segments_intersect(segment, edge) for boundary in boundaries for edge in boundary.edges())):
        raise CommandError("Track must lie inside the board outside cutouts")
    required = width_nm / 2 + board.constraints.copper_to_edge_nm
    if min(segment.distance_to_segment(edge) for boundary in boundaries for edge in boundary.edges()) < required:
        raise CommandError("Track violates copper-to-edge clearance")

def _validate_via_position(board: Board, position: Point2D, diameter_nm: int) -> None:
    boundaries = (board.outline, *board.cutouts)
    if not board.outline.contains(position) or any(cutout.contains(position) for cutout in board.cutouts):
        raise CommandError("Via must lie inside the board outside cutouts")
    required = diameter_nm / 2 + board.constraints.copper_to_edge_nm
    if min(edge.distance_to_point(position) for boundary in boundaries for edge in boundary.edges()) < required:
        raise CommandError("Via violates copper-to-edge clearance")

def _polygon(value: Any, field: str) -> Polygon:
    if not isinstance(value, list): raise CommandError(f"{field} must be an array")
    try: return Polygon(tuple(_point(point, f"{field}[{index}]") for index, point in enumerate(value)))
    except ValueError as error: raise CommandError(f"{field} needs at least three vertices") from error

def _validate_cutouts(outline: Polygon, cutouts: list[Polygon]) -> None:
    if not outline.is_simple(): raise CommandError("Board outline is self-intersecting")
    for cutout in cutouts:
        if not cutout.is_simple() or not all(outline.contains(vertex) for vertex in cutout.vertices) or any(segments_intersect(cutout_edge, outline_edge) for cutout_edge in cutout.edges() for outline_edge in outline.edges()): raise CommandError("Cutout must be simple and strictly inside the board outline")
    for index, first in enumerate(cutouts):
        for second in cutouts[index + 1:]:
            if any(segments_intersect(first_edge, second_edge) for first_edge in first.edges() for second_edge in second.edges()) or first.contains(second.vertices[0]) or second.contains(first.vertices[0]): raise CommandError("Board cutouts must not overlap")

def _zone_polygon(value: Any, field: str) -> Polygon:
    return _polygon(value, field)

def _validate_zone(board: Board, zone: Zone) -> None:
    if zone.net_id is None and not zone.keepout: raise CommandError("Copper zone requires a net")
    if zone.net_id is not None and board.net(zone.net_id) is None: raise CommandError("Zone net not found")
    zone_layers = [board.layer(layer_id) for layer_id in zone.layer_ids]
    if not zone.layer_ids or len(set(zone.layer_ids)) != len(zone.layer_ids) or any(layer is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled for layer in zone_layers): raise CommandError("Zone layers must be enabled copper layers")
    if zone.clearance_nm < 0 or zone.min_thickness_nm <= 0: raise CommandError("Zone constraints are invalid")
    boundaries = (board.outline, *board.cutouts)
    if not zone.outline.is_simple() or not all(board.outline.contains(vertex) for vertex in zone.outline.vertices) or any(segments_intersect(zone_edge, boundary_edge) for zone_edge in zone.outline.edges() for boundary in boundaries for boundary_edge in boundary.edges()): raise CommandError("Zone outline must be simple and strictly inside the board")
    for hole in zone.holes:
        if not hole.is_simple() or not all(zone.outline.contains(vertex) for vertex in hole.vertices) or any(segments_intersect(hole_edge, outline_edge) for hole_edge in hole.edges() for outline_edge in zone.outline.edges()): raise CommandError("Zone hole must be simple and strictly inside its zone")
    if not zone_geometry_valid(zone): raise CommandError("Zone holes must not overlap or touch")

def _validate_graphic(board: Board, graphic: Graphic) -> None:
    if board.layer(graphic.layer_id) is None or graphic.stroke_width_nm <= 0: raise CommandError("Graphic layer or stroke width is invalid")
    minimum_points = 2 if graphic.kind == GraphicKind.LINE else 3
    graphic_edges = (LineSegment(*graphic.points),) if graphic.kind == GraphicKind.LINE and len(graphic.points) == 2 else Polygon(graphic.points).edges() if len(graphic.points) >= 3 else ()
    if len(graphic.points) != minimum_points or not all(board.outline.contains(point) and not any(cutout.contains(point) for cutout in board.cutouts) for point in graphic.points) or any(segments_intersect(graphic_edge, edge) for graphic_edge in graphic_edges for boundary in (board.outline, *board.cutouts) for edge in boundary.edges()): raise CommandError("Graphic geometry must lie on the board")
    if graphic.kind == GraphicKind.POLYGON and not Polygon(graphic.points).is_simple(): raise CommandError("Graphic polygon is self-intersecting")

def _validate_component_position(board: Board, position: Point2D) -> None:
    if not board.outline.contains(position) or any(cutout.contains(position) for cutout in board.cutouts): raise CommandError("Component position must lie on the board outside cutouts")

def _validate_component_terminals(board: Board, terminals: list[PadTerminal]) -> None:
    if any(not board.outline.contains(terminal.position) or any(cutout.contains(terminal.position) for cutout in board.cutouts) for terminal in terminals): raise CommandError("Component pads must lie on the board outside cutouts")

def _position(local: Point2D, origin: Point2D, rotation: int, side: str) -> Point2D:
    if not 0 <= rotation < 360 or side not in {"top", "bottom"}: raise CommandError("Component transform is invalid")
    x = -local.x if side == "bottom" else local.x; angle = radians(rotation)
    return Point2D(origin.x + round(x * cos(angle) - local.y * sin(angle)), origin.y + round(x * sin(angle) + local.y * cos(angle)))

def _component_terminals(board: Board, instance: ComponentInstance, terminal_ids: dict[uuid.UUID, uuid.UUID] | None = None) -> list[PadTerminal]:
    definition = next((item for item in board.component_definitions if item.id == instance.definition_id), None)
    footprint = next((item for item in board.footprint_definitions if item.id == instance.footprint_id), None)
    if definition is None or footprint is None: raise CommandError("Component library dependency is missing")
    terminal_list: list[PadTerminal] = []
    copper = sorted((layer for layer in board.layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}), key=lambda layer: layer.order)
    for pad in footprint.pads:
        if not pad.copper_layer_ids:
            continue
        matches = [pin for pin in definition.pins if pin.number == (pad.terminal_number or pad.number)]
        if not matches:
            matches = [pin for pin in definition.pins if pin.pad_number == pad.number]
        if len(matches) != 1: raise CommandError("Footprint pad must map to exactly one component terminal")
        pin = matches[0]
        layer_ids = tuple(copper[-1].id if layer_id == copper[0].id else copper[0].id if layer_id == copper[-1].id else layer_id for layer_id in pad.copper_layer_ids) if instance.side == "bottom" and len(copper) >= 2 else pad.copper_layer_ids
        terminal_list.append(PadTerminal(terminal_ids[pad.id] if terminal_ids is not None else uuid.uuid4(), instance.id, pin.id, pad.id, None, _position(pad.local_position, instance.position, instance.rotation_degrees, instance.side), layer_ids, max(pad.size_x_nm, pad.size_y_nm) // 2))
    return terminal_list


def _catalog_entry(payload: Any) -> tuple[ComponentDefinition, FootprintDefinition]:
    if not isinstance(payload, dict) or not isinstance(payload.get("component_definition"), dict) or not isinstance(payload.get("footprint_definition"), dict): raise CommandError("Catalog entry is invalid")
    component, footprint = payload["component_definition"], payload["footprint_definition"]
    raw_pins, raw_pads = component.get("pins"), footprint.get("pads")
    if not isinstance(raw_pins, list) or not 1 <= len(raw_pins) <= 256 or not isinstance(raw_pads, list) or not 1 <= len(raw_pads) <= 512: raise CommandError("Catalog pins or pads are invalid")
    try:
        pins = tuple(PinDefinition(_id(pin.get("id"), "pin.id"), _name(pin.get("number"), "pin.number"), _text(pin.get("name", ""), "pin.name", maximum=160), PinElectricalType(pin.get("electrical_type", "unspecified")), pin.get("required", False), pad_number=_name(pin["pad_number"], "pin.pad_number") if pin.get("pad_number") else None) for pin in raw_pins)
    except (AttributeError, ValueError) as error: raise CommandError("Catalog pin is invalid") from error
    if any(not isinstance(pin.get("required", False), bool) for pin in raw_pins) or len({pin.id for pin in pins}) != len(pins) or len({pin.number.casefold() for pin in pins}) != len(pins): raise CommandError("Catalog pins must be unique")
    definition = ComponentDefinition(_id(component.get("id"), "component_definition.id"), _name(component.get("generic_type"), "component_definition.generic_type"), pins, _text(component["manufacturer"], "component_definition.manufacturer", maximum=160) if component.get("manufacturer") is not None else None, _text(component["mpn"], "component_definition.mpn", maximum=160) if component.get("mpn") is not None else None, _name(component.get("name", component.get("generic_type")), "component_definition.name"), _name(component.get("category", "General"), "component_definition.category"), _name(component.get("reference_prefix", "U"), "component_definition.reference_prefix"), _text(component.get("default_value", ""), "component_definition.default_value", maximum=160))
    try:
        footprint_definition = footprint_from_payload(footprint)
    except (CanonicalPayloadError, KeyError, TypeError, ValueError) as error:
        raise CommandError("Catalog footprint geometry is invalid") from error
    if len({pad.id for pad in footprint_definition.pads}) != len(footprint_definition.pads):
        raise CommandError("Catalog pad IDs must be unique")
    for pad in footprint_definition.pads:
        if min(pad.size_x_nm, pad.size_y_nm) <= 0 or pad.drill_nm is not None and pad.drill_nm <= 0 or len(set(pad.copper_layer_ids)) != len(pad.copper_layer_ids):
            raise CommandError("Catalog pad geometry is invalid")
        if pad.shape not in {"circle", "rect", "oval", "roundrect", "custom"} or not 0 <= pad.roundrect_ratio <= 0.5 or not 0 <= pad.rotation_degrees < 360:
            raise CommandError("Unsupported catalog pad geometry")
        if pad.shape == "custom" and (not 3 <= len(pad.custom_outline) <= 512 or not Polygon(pad.custom_outline).is_simple()):
            raise CommandError("Custom pad must have a bounded simple outline")
        if pad.plated and (not pad.copper_layer_ids or pad.drill_nm is not None and pad.drill_nm >= min(pad.size_x_nm, pad.size_y_nm)):
            raise CommandError("Catalog pad geometry is invalid")
        if not pad.plated and (pad.copper_layer_ids or pad.drill_nm is None):
            raise CommandError("Non-plated hole geometry is invalid")
    for pad in footprint_definition.pads:
        if pad.copper_layer_ids and len([pin for pin in pins if pin.number == pad.terminal_number or pin.pad_number == pad.number]) != 1:
            raise CommandError("Catalog footprint pads must map exactly to component pins")
    if any(not any(pad.copper_layer_ids and (pin.number == pad.terminal_number or pin.pad_number == pad.number) for pad in footprint_definition.pads) for pin in pins):
        raise CommandError("Catalog footprint pads must map exactly to component pins")
    return definition, footprint_definition

def apply_operation(board: Board, operation: dict[str, Any]) -> Board:
    """Apply one validated operation without mutating the committed input board."""
    if not isinstance(operation, dict) or type(operation.get("operation_version", 1)) is not int or operation.get("operation_version", 1) != 1: raise CommandError("Unsupported operation")
    kind, payload = operation.get("type"), operation.get("payload")
    if not isinstance(payload, dict): raise CommandError("Operation payload must be an object")
    result = replace(board, revision=board.revision + 1)
    if kind == "replace_component_package":
        from .package_upgrade import replace_component_package
        result = replace_component_package(result, payload)
    elif kind == "add_builtin_library_entry":
        from .package_upgrade import add_builtin_package
        result = add_builtin_package(result, payload)
    elif kind == "set_rule":
        if set(payload) != {"rule", "value_nm"} or not isinstance(payload.get("rule"),str) or not valid_rule_value(payload["rule"],payload["value_nm"]):
            raise CommandError("Rule must name a canonical manufacturing constraint with a valid integer nanometre value")
        result.constraints = replace(result.constraints, **{payload["rule"]:payload["value_nm"]})
    elif kind == "edit_board_outline":
        outline = _polygon(payload.get("vertices"), "vertices")
        if "cutouts" not in payload: cutouts = result.cutouts
        else:
            raw_cutouts = payload["cutouts"]
            if not isinstance(raw_cutouts, list): raise CommandError("cutouts must be an array")
            cutouts = [_polygon(item, f"cutouts[{index}]") for index, item in enumerate(raw_cutouts)]
        _validate_cutouts(outline, cutouts)
        result.outline = outline; result.cutouts = cutouts
    elif kind == "add_catalog_library_entry":
        definition, footprint = _catalog_entry(payload)
        existing_definition = next((item for item in result.component_definitions if item.id == definition.id), None)
        existing_footprint = next((item for item in result.footprint_definitions if item.id == footprint.id), None)
        if (existing_definition is not None and existing_definition != definition) or (existing_footprint is not None and existing_footprint != footprint): raise CommandError("Catalog version conflicts with the board library")
        if any(result.layer(layer_id) is None for pad in footprint.pads for layer_id in pad.copper_layer_ids): raise CommandError("Catalog pad references a board layer that does not exist")
        if existing_definition is None: result.component_definitions = [*result.component_definitions, definition]
        if existing_footprint is None: result.footprint_definitions = [*result.footprint_definitions, footprint]
    elif kind == "remove_board_library_entry":
        definition_id = _id(payload["definition_id"], "definition_id") if payload.get("definition_id") else None
        footprint_id = _id(payload["footprint_id"], "footprint_id") if payload.get("footprint_id") else None
        if definition_id is None and footprint_id is None: raise CommandError("Specify a board library entry to remove")
        if any((definition_id and component.definition_id == definition_id) or (footprint_id and component.footprint_id == footprint_id) for component in result.components): raise CommandError("Board library entry is still used by a component")
        if definition_id and not any(item.id == definition_id for item in result.component_definitions): raise CommandError("Component definition is not on this board")
        if footprint_id and not any(item.id == footprint_id for item in result.footprint_definitions): raise CommandError("Footprint definition is not on this board")
        if definition_id: result.component_definitions = [item for item in result.component_definitions if item.id != definition_id]
        if footprint_id: result.footprint_definitions = [item for item in result.footprint_definitions if item.id != footprint_id]
    elif kind == "add_graphic":
        graphic_id, layer_id = _id(payload.get("graphic_id"), "graphic_id"), _id(payload.get("layer_id"), "layer_id")
        raw_points = payload.get("points")
        if any(item.id == graphic_id for item in result.graphics) or not isinstance(raw_points, list): raise CommandError("Graphic ID or points are invalid")
        try: kind_value = GraphicKind(payload.get("kind"))
        except ValueError as error: raise CommandError("Graphic kind is invalid") from error
        graphic = Graphic(graphic_id, layer_id, kind_value, tuple(_point(point, f"points[{index}]") for index, point in enumerate(raw_points)), _integer(payload.get("stroke_width_nm", 150_000), "stroke_width_nm", minimum=1))
        _validate_graphic(result, graphic); result.graphics = [*result.graphics, graphic]
    elif kind == "delete_graphic":
        graphic_id = _id(payload.get("graphic_id"), "graphic_id")
        if not any(item.id == graphic_id for item in result.graphics): raise CommandError("Graphic not found")
        result.graphics = [item for item in result.graphics if item.id != graphic_id]
    elif kind == "add_zone":
        zone_id = _id(payload.get("zone_id"), "zone_id")
        raw_layers, raw_holes = payload.get("layer_ids"), payload.get("holes", [])
        if any(item.id == zone_id for item in result.zones) or not isinstance(raw_layers, list) or not isinstance(raw_holes, list): raise CommandError("Zone ID, layers, or holes are invalid")
        zone = Zone(zone_id, _id(payload["net_id"], "net_id") if payload.get("net_id") else None, tuple(_id(item, "layer_ids") for item in raw_layers), _zone_polygon(payload.get("outline"), "outline"), tuple(_zone_polygon(item, f"holes[{index}]") for index, item in enumerate(raw_holes)), _integer(payload.get("clearance_nm", result.constraints.min_clearance_nm), "clearance_nm", minimum=0), _integer(payload.get("min_thickness_nm", result.constraints.min_trace_width_nm), "min_thickness_nm", minimum=1), _integer(payload.get("priority", 0), "priority"), payload.get("keepout", False))
        if not isinstance(zone.keepout, bool): raise CommandError("keepout must be boolean")
        _validate_zone(result, zone); result.zones = [*result.zones, zone]
    elif kind == "delete_zone":
        zone_id = _id(payload.get("zone_id"), "zone_id")
        if not any(item.id == zone_id for item in result.zones): raise CommandError("Zone not found")
        result.zones = [item for item in result.zones if item.id != zone_id]
    elif kind == "create_net":
        class_id = _id(payload["class_id"], "class_id") if payload.get("class_id") else None
        if class_id is not None and not any(item.id == class_id for item in result.net_classes): raise CommandError("Net class not found")
        net = Net(_id(payload.get("net_id"), "net_id"), _name(payload.get("name"), "name"), class_id=class_id)
        if any(item.id == net.id or item.name.casefold() == net.name.casefold() for item in result.nets): raise CommandError("Net ID or name already exists")
        result.nets = [*result.nets, net]
    elif kind == "create_net_class":
        net_class = NetClass(_id(payload.get("net_class_id"), "net_class_id"), _name(payload.get("name"), "name"), _integer(payload.get("track_width_nm"), "track_width_nm", minimum=1), _integer(payload.get("clearance_nm"), "clearance_nm", minimum=1), _integer(payload.get("via_diameter_nm"), "via_diameter_nm", minimum=1), _integer(payload.get("via_drill_nm"), "via_drill_nm", minimum=1))
        if net_class.via_drill_nm >= net_class.via_diameter_nm or any(item.id == net_class.id or item.name.casefold() == net_class.name.casefold() for item in result.net_classes): raise CommandError("Net class ID, name, or via dimensions are invalid")
        result.net_classes = [*result.net_classes, net_class]
    elif kind == "delete_net_class":
        net_class_id = _id(payload.get("net_class_id"), "net_class_id")
        if not any(item.id == net_class_id for item in result.net_classes): raise CommandError("Net class not found")
        if any(net.class_id == net_class_id for net in result.nets): raise CommandError("Net class is still assigned to a net")
        result.net_classes = [item for item in result.net_classes if item.id != net_class_id]
    elif kind == "assign_net_class":
        net_id = _id(payload.get("net_id"), "net_id"); class_id = _id(payload.get("class_id"), "class_id") if payload.get("class_id") else None
        if not any(item.id == net_id for item in result.nets) or class_id is not None and not any(item.id == class_id for item in result.net_classes): raise CommandError("Net or net class not found")
        result.nets = [replace(item, class_id=class_id) if item.id == net_id else item for item in result.nets]
    elif kind == "delete_net":
        net_id = _id(payload.get("net_id"), "net_id")
        if not any(item.id == net_id for item in result.nets): raise CommandError("Net not found")
        if any(item.net_id == net_id for item in chain(result.terminals, result.traces, result.vias, result.zones)): raise CommandError("Net still has pad, copper, or zone references")
        result.nets = [item for item in result.nets if item.id != net_id]
    elif kind == "place_component":
        component_id, definition_id, footprint_id = _id(payload.get("component_id"), "component_id"), _id(payload.get("definition_id"), "definition_id"), _id(payload.get("footprint_id"), "footprint_id")
        reference, position = _name(payload.get("reference"), "reference"), _point(payload.get("position"), "position")
        rotation, side = _integer(payload.get("rotation_degrees", 0), "rotation_degrees"), payload.get("side", "top")
        if not isinstance(side, str) or any(item.id == component_id or item.reference.casefold() == reference.casefold() for item in result.components): raise CommandError("Component ID or reference already exists")
        _validate_component_position(result, position)
        definition = next((item for item in result.component_definitions if item.id == definition_id), None)
        footprint = next((item for item in result.footprint_definitions if item.id == footprint_id), None)
        if definition is None or footprint is None: raise CommandError("Component definition or footprint not found")
        definition_version = _integer(payload.get("definition_version", definition.version), "definition_version", minimum=1)
        footprint_version = _integer(payload.get("footprint_version", footprint.version), "footprint_version", minimum=1)
        if definition_version != definition.version or footprint_version != footprint.version: raise CommandError("Component definition or footprint version is unavailable")
        instance = ComponentInstance(component_id, definition_id, footprint_id, reference, position, rotation, side, value=_text(payload.get("value", ""), "value"), properties=_properties(payload.get("properties", {})), definition_version=definition_version, footprint_version=footprint_version)
        raw_terminal_ids = payload.get("terminal_ids")
        terminal_ids = None
        if raw_terminal_ids is not None:
            if not isinstance(raw_terminal_ids, dict) or set(raw_terminal_ids) != {str(pad.id) for pad in footprint.pads if pad.copper_layer_ids}:
                raise CommandError("Terminal IDs must map every footprint pad")
            terminal_ids = {_id(pad_id, "pad_id"): _id(terminal_id, "terminal_id") for pad_id, terminal_id in raw_terminal_ids.items()}
            if len(set(terminal_ids.values())) != len(terminal_ids) or any(terminal.id in terminal_ids.values() for terminal in result.terminals):
                raise CommandError("Terminal IDs must be unique on the board")
        terminals = _component_terminals(result, instance, terminal_ids)
        _validate_component_terminals(result, terminals)
        result.components = [*result.components, instance]; result.terminals = [*result.terminals, *terminals]
    elif kind == "move_component":
        component_id, position = _id(payload.get("component_id"), "component_id"), _point(payload.get("position"), "position")
        instance = next((item for item in result.components if item.id == component_id), None)
        if instance is None or instance.locked: raise CommandError("Component cannot be moved")
        _validate_component_position(result, position)
        updated = replace(instance, position=position); result.components = [updated if item.id == component_id else item for item in result.components]
        generated = _component_terminals(result, updated); by_pad = {item.pad_id: item for item in generated}
        _validate_component_terminals(result, generated)
        result.terminals = [replace(item, position=by_pad[item.pad_id].position, layer_ids=by_pad[item.pad_id].layer_ids) if item.component_id == component_id else item for item in result.terminals]
    elif kind in {"rotate_component", "flip_component"}:
        component_id = _id(payload.get("component_id"), "component_id"); instance = next((item for item in result.components if item.id == component_id), None)
        if instance is None or instance.locked: raise CommandError("Component cannot be transformed")
        updated = replace(instance, rotation_degrees=_integer(payload.get("rotation_degrees"), "rotation_degrees") if kind == "rotate_component" else instance.rotation_degrees, side=("bottom" if instance.side == "top" else "top") if kind == "flip_component" else instance.side)
        generated = _component_terminals(result, updated); by_pad = {item.pad_id: item for item in generated}; result.components = [updated if item.id == component_id else item for item in result.components]; result.terminals = [replace(item, position=by_pad[item.pad_id].position, layer_ids=by_pad[item.pad_id].layer_ids) if item.component_id == component_id else item for item in result.terminals]
        _validate_component_terminals(result, generated)
    elif kind == "delete_component":
        component_id = _id(payload.get("component_id"), "component_id")
        component = next((item for item in result.components if item.id == component_id), None)
        if component is None or component.locked: raise CommandError("Component cannot be deleted")
        removed_terminal_ids = {item.id for item in result.terminals if item.component_id == component_id}
        result.components = [item for item in result.components if item.id != component_id]
        result.terminals = [item for item in result.terminals if item.id not in removed_terminal_ids]
        result.nets = [replace(item, terminal_ids=tuple(terminal_id for terminal_id in item.terminal_ids if terminal_id not in removed_terminal_ids)) for item in result.nets]
    elif kind == "set_component_locked":
        component_id = _id(payload.get("component_id"), "component_id"); locked = payload.get("locked")
        if not isinstance(locked, bool): raise CommandError("locked must be boolean")
        if not any(item.id == component_id for item in result.components): raise CommandError("Component not found")
        result.components = [replace(item, locked=locked) if item.id == component_id else item for item in result.components]
    elif kind == "update_component_properties":
        component_id = _id(payload.get("component_id"), "component_id")
        component = next((item for item in result.components if item.id == component_id), None)
        if component is None: raise CommandError("Component not found")
        if "value" not in payload and "properties" not in payload: raise CommandError("No component properties were supplied")
        value = _text(payload["value"], "value") if "value" in payload else component.value
        properties = _properties(payload["properties"]) if "properties" in payload else component.properties
        result.components = [replace(item, value=value, properties=properties) if item.id == component_id else item for item in result.components]
    elif kind == "rename_net":
        net_id, name = _id(payload.get("net_id"), "net_id"), _name(payload.get("name"), "name")
        if any(item.id != net_id and item.name.casefold() == name.casefold() for item in result.nets): raise CommandError("Net name already exists")
        if not any(item.id == net_id for item in result.nets): raise CommandError("Net not found")
        result.nets = [replace(item, name=name) if item.id == net_id else item for item in result.nets]
    elif kind == "assign_pad_to_net":
        terminal_id, net_id = _id(payload.get("terminal_id"), "terminal_id"), _id(payload.get("net_id"), "net_id") if payload.get("net_id") else None
        if net_id and not any(item.id == net_id for item in result.nets): raise CommandError("Net not found")
        if not any(item.id == terminal_id for item in result.terminals): raise CommandError("Pad terminal not found")
        result.terminals = [replace(item, net_id=net_id) if item.id == terminal_id else item for item in result.terminals]
        result.nets = [replace(item, terminal_ids=tuple(terminal.id for terminal in result.terminals if terminal.net_id == item.id)) for item in result.nets]
    elif kind == "add_track_segment":
        trace_id, net_id, layer_id = _id(payload.get("track_id"), "track_id"), _id(payload.get("net_id"), "net_id"), _id(payload.get("layer_id"), "layer_id")
        layer = result.layer(layer_id)
        if any(item.id == trace_id for item in result.traces) or not any(item.id == net_id for item in result.nets) or layer is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled: raise CommandError("Track must use an enabled copper layer")
        start, end = payload.get("start"), payload.get("end")
        if not isinstance(start, dict) or not isinstance(end, dict): raise CommandError("Track endpoints are required")
        segment = LineSegment(
            Point2D(_integer(start.get("x"), "start.x"), _integer(start.get("y"), "start.y")),
            Point2D(_integer(end.get("x"), "end.x"), _integer(end.get("y"), "end.y")),
        )
        _validate_route_segment(segment)
        width_nm = _integer(payload.get("width_nm"), "width_nm", minimum=1)
        _validate_copper_segment(result, segment, width_nm)
        result.traces = [*result.traces, Trace(trace_id, net_id, layer_id, width_nm, (segment,))]
    elif kind == "delete_track":
        trace_id = _id(payload.get("track_id"), "track_id")
        if not any(item.id == trace_id for item in result.traces): raise CommandError("Track not found")
        result.traces = [item for item in result.traces if item.id != trace_id]
    elif kind == "restore_track":
        trace_id, net_id, layer_id = _id(payload.get("track_id"), "track_id"), _id(payload.get("net_id"), "net_id"), _id(payload.get("layer_id"), "layer_id")
        layer = result.layer(layer_id)
        if any(item.id == trace_id for item in result.traces) or result.net(net_id) is None or layer is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled: raise CommandError("Track identity or references are invalid")
        raw_segments = payload.get("segments")
        if not isinstance(raw_segments, list) or not 1 <= len(raw_segments) <= 1_000: raise CommandError("Track needs 1-1000 segments")
        segments = tuple(LineSegment(_point(item.get("start"), "start"), _point(item.get("end"), "end")) for item in raw_segments if isinstance(item, dict))
        if len(segments) != len(raw_segments): raise CommandError("Track segments are invalid")
        width_nm = _integer(payload.get("width_nm"), "width_nm", minimum=1)
        for segment in segments:
            _validate_route_segment(segment)
            _validate_copper_segment(result, segment, width_nm)
        result.traces = [*result.traces, Trace(trace_id, net_id, layer_id, width_nm, segments)]
    elif kind == "add_via":
        via_id, net_id = _id(payload.get("via_id"), "via_id"), _id(payload.get("net_id"), "net_id")
        position = payload.get("position")
        if not isinstance(position, dict) or any(item.id == via_id for item in result.vias) or not any(item.id == net_id for item in result.nets): raise CommandError("Invalid via")
        start_layer, end_layer = _id(payload.get("start_layer_id"), "start_layer_id"), _id(payload.get("end_layer_id"), "end_layer_id")
        start_layer_model, end_layer_model = result.layer(start_layer), result.layer(end_layer)
        if start_layer_model is None or end_layer_model is None or start_layer == end_layer or start_layer_model.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or end_layer_model.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not start_layer_model.enabled or not end_layer_model.enabled: raise CommandError("Via must span two distinct enabled copper layers")
        try: via_type = ViaType(payload.get("via_type", "through"))
        except ValueError as error: raise CommandError("Via type is invalid") from error
        if via_type != ViaType.THROUGH: raise CommandError("Only through vias are supported by this editor")
        copper_layers = sorted((layer for layer in result.layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}), key=lambda layer: layer.order)
        if {start_layer, end_layer} != {copper_layers[0].id, copper_layers[-1].id}: raise CommandError("Through vias must span the outermost enabled copper layers")
        via_position, diameter_nm = Point2D(_integer(position.get("x"), "position.x"), _integer(position.get("y"), "position.y")), _integer(payload.get("diameter_nm"), "diameter_nm", minimum=1)
        _validate_via_position(result, via_position, diameter_nm)
        result.vias = [*result.vias, Via(via_id, net_id, via_position, via_type, diameter_nm, _integer(payload.get("drill_nm"), "drill_nm", minimum=1), start_layer, end_layer)]
    elif kind == "delete_via":
        via_id = _id(payload.get("via_id"), "via_id")
        if not any(item.id == via_id for item in result.vias): raise CommandError("Via not found")
        result.vias = [item for item in result.vias if item.id != via_id]
    else: raise CommandError("Unsupported operation type")
    result.revision = board.revision
    return result

def apply_operations(board: Board, operations: list[dict[str, Any]], *, max_operations: int = MAX_COMMIT_OPERATIONS) -> Board:
    result = board
    seen: set[uuid.UUID] = set()
    if not operations or len(operations) > max_operations: raise CommandError(f"Batch must contain 1-{max_operations} operations")
    for operation in operations:
        operation_id = _id(operation.get("operation_id"), "operation_id")
        if operation_id in seen: raise CommandError("Duplicate operation ID in commit")
        seen.add(operation_id); result = apply_operation(result, operation)
    result.revision = board.revision + 1
    return result
