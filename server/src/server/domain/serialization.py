"""Canonical, versioned serialization at the persistence boundary."""

from __future__ import annotations

import dataclasses
import enum
import uuid
from math import isfinite
from typing import Any

from .board import Asset3DDefinition, Board, ComponentDefinition, ComponentInstance, DesignConstraints, FootprintDefinition, FootprintGraphic, FootprintGraphicKind, FootprintGraphicLayer, Graphic, GraphicKind, Keepout, Layer, LayerKind, Net, NetClass, PadDefinition, PadTerminal, PinDefinition, PinElectricalType, Trace, Via, ViaType, Zone
from .geometry import LineSegment, Point2D, Polygon
from .migrations import SchemaMigrationError, migrate_payload


class CanonicalPayloadError(ValueError):
    """A persisted payload does not represent a valid supported board schema."""


def to_payload(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {field.name: to_payload(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, uuid.UUID): return str(value)
    if isinstance(value, enum.Enum): return value.value
    if isinstance(value, tuple | list): return [to_payload(item) for item in value]
    if isinstance(value, dict): return {str(key): to_payload(item) for key, item in value.items()}
    return value


def _uuid(value: Any) -> uuid.UUID:
    try: return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError) as error: raise CanonicalPayloadError("Invalid UUID in canonical board") from error

def _point(value: Any) -> Point2D:
    if not isinstance(value, dict): raise CanonicalPayloadError("Invalid canonical coordinate")
    _integer(value.get("x"), "coordinate.x"); _integer(value.get("y"), "coordinate.y")
    return Point2D(value["x"], value["y"])

def _integer(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool): raise CanonicalPayloadError(f"Invalid integer for {field}")
    return value

def _optional_integer(value: Any, field: str) -> int | None:
    return None if value is None else _integer(value, field)

def _finite_number(value: Any, field: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool) or not isfinite(value): raise CanonicalPayloadError(f"Invalid number for {field}")
    return float(value)

def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool): raise CanonicalPayloadError(f"Invalid boolean for {field}")
    return value

def _polygon(value: Any) -> Polygon:
    if not isinstance(value, dict) or not isinstance(value.get("vertices"), list): raise CanonicalPayloadError("Invalid polygon")
    try: return Polygon(tuple(_point(point) for point in value["vertices"]))
    except ValueError as error: raise CanonicalPayloadError("Invalid polygon") from error

def _line(value: Any) -> LineSegment:
    if not isinstance(value, dict): raise CanonicalPayloadError("Invalid line segment")
    return LineSegment(_point(value.get("start")), _point(value.get("end")))

def _strings(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value): raise CanonicalPayloadError(f"Invalid string list for {field}")
    return tuple(value)

def _asset(value: Any) -> Asset3DDefinition | None:
    if value is None: return None
    if not isinstance(value, dict): raise CanonicalPayloadError("Invalid 3D asset")
    transform = value.get("transform", value)
    def vector(key: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
        raw = transform.get(key, default)
        if not isinstance(raw, list | tuple) or len(raw) != 3: raise CanonicalPayloadError(f"Invalid 3D asset {key}")
        return tuple(_finite_number(item, f"asset.{key}") for item in raw) # type: ignore[return-value]
    integrity = value.get("integrity", value)
    source = value.get("source", value)
    return Asset3DDefinition(str(value["id"]), _integer(value.get("version", 1), "asset.version"), str(value.get("uri", "")), str(integrity.get("sha256", value.get("sha256", ""))), str(value.get("format", "glb")), vector("translation_mm", (0.0, 0.0, 0.0)), vector("rotation_deg", (0.0, 0.0, 0.0)), vector("scale", (1.0, 1.0, 1.0)), source.get("url", value.get("source_url")), str(source.get("source_type", value.get("source_type", "generated"))), source.get("license", value.get("license")), source.get("attribution", value.get("attribution")))

def _footprint_graphic(value: Any) -> FootprintGraphic:
    if not isinstance(value, dict): raise CanonicalPayloadError("Invalid footprint graphic")
    return FootprintGraphic(FootprintGraphicKind(value["kind"]), FootprintGraphicLayer(value["layer"]), tuple(_point(item) for item in value.get("points", [])), _integer(value.get("stroke_width_nm", 150_000), "footprint_graphic.stroke_width_nm"), str(value["text"]) if value.get("text") is not None else None, _optional_integer(value.get("radius_nm"), "footprint_graphic.radius_nm"), _integer(value.get("rotation_degrees", 0), "footprint_graphic.rotation_degrees"), _integer(value.get("text_size_nm", 1_000_000), "footprint_graphic.text_size_nm"), _boolean(value.get("hidden", False), "footprint_graphic.hidden"))


def footprint_from_payload(item: dict[str, Any]) -> FootprintDefinition:
    """Hydrate package geometry without discarding optional catalog metadata."""
    pads = tuple(PadDefinition(
        _uuid(pad["id"]), str(pad["number"]), _point(pad["local_position"]),
        _integer(pad["size_x_nm"], "pad.size_x_nm"), _integer(pad["size_y_nm"], "pad.size_y_nm"),
        tuple(_uuid(layer_id) for layer_id in pad["copper_layer_ids"]),
        _optional_integer(pad.get("drill_nm"), "pad.drill_nm"), str(pad.get("terminal_number") or pad["number"]),
        str(pad.get("shape", "circle")), _integer(pad.get("rotation_degrees", 0), "pad.rotation_degrees"),
        _boolean(pad.get("plated", True), "pad.plated"), _optional_integer(pad.get("mask_expansion_nm"), "pad.mask_expansion_nm"),
        _boolean(pad.get("paste_enabled", False), "pad.paste_enabled"), _finite_number(pad.get("roundrect_ratio", 0.25), "pad.roundrect_ratio"),
        tuple(_point(point) for point in pad.get("custom_outline", [])),
    ) for pad in item.get("pads", []))
    models = tuple(_asset(asset) for asset in item.get("models", []))
    if any(model is None for model in models):
        raise CanonicalPayloadError("Null footprint model")
    return FootprintDefinition(
        _uuid(item["id"]), str(item["name"]), pads, _polygon(item["courtyard"]) if item.get("courtyard") else None,
        _integer(item.get("version", 1), "footprint.version"), item.get("display_name"),
        tuple(_footprint_graphic(graphic) for graphic in item.get("graphics", [])),
        _polygon(item["body_outline"]) if item.get("body_outline") else None,
        item.get("source_url"), str(item.get("source_type", "generated")), item.get("license"), item.get("attribution"), models,
    )


def from_payload(payload: dict[str, Any]) -> Board:
    """Hydrate a strict, JSON-safe canonical payload without trusting client types."""
    try:
        payload = migrate_payload(payload)
        layers = [Layer(_uuid(item["id"]), _integer(item["order"], "layer.order"), str(item["name"]), LayerKind(item["kind"]), _optional_integer(item.get("thickness_nm"), "layer.thickness_nm"), _boolean(item.get("enabled", True), "layer.enabled"), str(item["material"]) if item.get("material") is not None else None, _optional_integer(item.get("copper_thickness_nm"), "layer.copper_thickness_nm"), _finite_number(item["dielectric_constant"], "layer.dielectric_constant") if item.get("dielectric_constant") is not None else None) for item in payload.get("layers", [])]
        nets = [Net(_uuid(item["id"]), str(item["name"]), tuple(_uuid(value) for value in item.get("terminal_ids", [])), _uuid(item["class_id"]) if item.get("class_id") else None) for item in payload.get("nets", [])]
        net_classes = [NetClass(_uuid(item["id"]), str(item["name"]), _integer(item["track_width_nm"], "net_class.track_width_nm"), _integer(item["clearance_nm"], "net_class.clearance_nm"), _integer(item["via_diameter_nm"], "net_class.via_diameter_nm"), _integer(item["via_drill_nm"], "net_class.via_drill_nm")) for item in payload.get("net_classes", [])]
        terminals = [PadTerminal(_uuid(item["id"]), _uuid(item["component_id"]), _uuid(item["pin_id"]), _uuid(item["pad_id"]), _uuid(item["net_id"]) if item.get("net_id") else None, _point(item["position"]), tuple(_uuid(value) for value in item["layer_ids"]), _integer(item["radius_nm"], "terminal.radius_nm")) for item in payload.get("terminals", [])]
        traces = [Trace(_uuid(item["id"]), _uuid(item["net_id"]), _uuid(item["layer_id"]), _integer(item["width_nm"], "trace.width_nm"), tuple(_line(segment) for segment in item["segments"])) for item in payload.get("traces", [])]
        vias = [Via(_uuid(item["id"]), _uuid(item["net_id"]), _point(item["position"]), ViaType(item["via_type"]), _integer(item["diameter_nm"], "via.diameter_nm"), _integer(item["drill_nm"], "via.drill_nm"), _uuid(item["start_layer_id"]), _uuid(item["end_layer_id"]), _boolean(item.get("plated", True), "via.plated")) for item in payload.get("vias", [])]
        keepouts = [Keepout(_uuid(item["id"]), tuple(_uuid(value) for value in item["layer_ids"]), _polygon(item["geometry"])) for item in payload.get("keepouts", [])]
        cutouts = [_polygon(item) for item in payload.get("cutouts", [])]
        zones = [Zone(_uuid(item["id"]), _uuid(item["net_id"]) if item.get("net_id") else None, tuple(_uuid(value) for value in item["layer_ids"]), _polygon(item["outline"]), tuple(_polygon(hole) for hole in item.get("holes", [])), _integer(item.get("clearance_nm", 150_000), "zone.clearance_nm"), _integer(item.get("min_thickness_nm", 150_000), "zone.min_thickness_nm"), _integer(item.get("priority", 0), "zone.priority"), _boolean(item.get("keepout", False), "zone.keepout")) for item in payload.get("zones", [])]
        graphics = [Graphic(_uuid(item["id"]), _uuid(item["layer_id"]), GraphicKind(item["kind"]), tuple(_point(point) for point in item["points"]), _integer(item.get("stroke_width_nm", 150_000), "graphic.stroke_width_nm")) for item in payload.get("graphics", [])]
        definitions = [ComponentDefinition(_uuid(item["id"]), str(item["generic_type"]), tuple(PinDefinition(_uuid(pin["id"]), str(pin["number"]), str(pin.get("name", "")), PinElectricalType(pin.get("electrical_type", "unspecified")), _boolean(pin.get("required", False), "pin.required"), _optional_integer(pin.get("voltage_min_mv"), "pin.voltage_min_mv"), _optional_integer(pin.get("voltage_max_mv"), "pin.voltage_max_mv"), str(pin["pad_number"]) if pin.get("pad_number") is not None else None, _strings(pin.get("aliases", []), "pin.aliases"), _strings(pin.get("capabilities", []), "pin.capabilities"), str(pin["voltage_domain"]) if pin.get("voltage_domain") is not None else None, str(pin["notes"]) if pin.get("notes") is not None else None) for pin in item.get("pins", [])), item.get("manufacturer"), item.get("mpn"), str(item.get("name", item["generic_type"])), str(item.get("category", "General")), str(item.get("reference_prefix", "U")), str(item.get("default_value", "")), _integer(item.get("version", 1), "component_definition.version"), item.get("family"), item.get("model"), item.get("description"), item.get("datasheet_url"), item.get("product_url"), _integer(item.get("footprint_version", 1), "component_definition.footprint_version"), _asset(item.get("asset_3d")), item.get("source_url"), item.get("source_license"), item.get("source_attribution")) for item in payload.get("component_definitions", [])]
        footprints = [footprint_from_payload(item) for item in payload.get("footprint_definitions", [])]
        components = [ComponentInstance(_uuid(item["id"]), _uuid(item["definition_id"]), _uuid(item["footprint_id"]), str(item["reference"]), _point(item["position"]), _integer(item.get("rotation_degrees", 0), "component.rotation_degrees"), str(item.get("side", "top")), _boolean(item.get("fitted", True), "component.fitted"), _boolean(item.get("locked", False), "component.locked"), str(item.get("value", "")), {str(key): str(value) for key, value in item.get("properties", {}).items()}, _optional_integer(item.get("definition_version"), "component.definition_version"), _optional_integer(item.get("footprint_version"), "component.footprint_version")) for item in payload.get("components", [])]
        constraints = DesignConstraints(**{key: _integer(value, f"constraints.{key}") for key, value in payload.get("constraints", {}).items()})
        return Board(
            id=_uuid(payload["id"]), name=str(payload["name"]), outline=_polygon(payload["outline"]), layers=layers,
            nets=nets, terminals=terminals, traces=traces, vias=vias, keepouts=keepouts, components=components,
            component_definitions=definitions, footprint_definitions=footprints, constraints=constraints,
            thickness_nm=_optional_integer(payload.get("thickness_nm"), "board.thickness_nm"),
            schema_version=1, revision=_integer(payload.get("revision", 1), "revision"), cutouts=cutouts, zones=zones, graphics=graphics, net_classes=net_classes,
        )
    except (KeyError, TypeError, ValueError, SchemaMigrationError) as error:
        if isinstance(error, CanonicalPayloadError): raise
        raise CanonicalPayloadError("Malformed canonical board payload") from error
