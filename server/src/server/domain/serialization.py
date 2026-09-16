"""Canonical, versioned serialization at the persistence boundary."""

from __future__ import annotations

import dataclasses
import enum
import uuid
from typing import Any

from .board import Board, ComponentDefinition, ComponentInstance, DesignConstraints, FootprintDefinition, Graphic, GraphicKind, Keepout, Layer, LayerKind, Net, PadDefinition, PadTerminal, PinDefinition, PinElectricalType, Trace, Via, ViaType, Zone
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
    if not isinstance(value, dict) or not isinstance(value.get("x"), int) or not isinstance(value.get("y"), int): raise CanonicalPayloadError("Invalid canonical coordinate")
    return Point2D(value["x"], value["y"])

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

def from_payload(payload: dict[str, Any]) -> Board:
    """Hydrate a strict, JSON-safe canonical payload without trusting client types."""
    try:
        payload = migrate_payload(payload)
        layers = [Layer(_uuid(item["id"]), int(item["order"]), str(item["name"]), LayerKind(item["kind"]), item.get("thickness_nm"), bool(item.get("enabled", True)), str(item["material"]) if item.get("material") is not None else None, int(item["copper_thickness_nm"]) if item.get("copper_thickness_nm") is not None else None, float(item["dielectric_constant"]) if item.get("dielectric_constant") is not None else None) for item in payload.get("layers", [])]
        nets = [Net(_uuid(item["id"]), str(item["name"]), tuple(_uuid(value) for value in item.get("terminal_ids", []))) for item in payload.get("nets", [])]
        terminals = [PadTerminal(_uuid(item["id"]), _uuid(item["component_id"]), _uuid(item["pin_id"]), _uuid(item["pad_id"]), _uuid(item["net_id"]) if item.get("net_id") else None, _point(item["position"]), tuple(_uuid(value) for value in item["layer_ids"]), int(item["radius_nm"])) for item in payload.get("terminals", [])]
        traces = [Trace(_uuid(item["id"]), _uuid(item["net_id"]), _uuid(item["layer_id"]), int(item["width_nm"]), tuple(_line(segment) for segment in item["segments"])) for item in payload.get("traces", [])]
        vias = [Via(_uuid(item["id"]), _uuid(item["net_id"]), _point(item["position"]), ViaType(item["via_type"]), int(item["diameter_nm"]), int(item["drill_nm"]), _uuid(item["start_layer_id"]), _uuid(item["end_layer_id"]), bool(item.get("plated", True))) for item in payload.get("vias", [])]
        keepouts = [Keepout(_uuid(item["id"]), tuple(_uuid(value) for value in item["layer_ids"]), _polygon(item["geometry"])) for item in payload.get("keepouts", [])]
        cutouts = [_polygon(item) for item in payload.get("cutouts", [])]
        zones = [Zone(_uuid(item["id"]), _uuid(item["net_id"]) if item.get("net_id") else None, tuple(_uuid(value) for value in item["layer_ids"]), _polygon(item["outline"]), tuple(_polygon(hole) for hole in item.get("holes", [])), int(item.get("clearance_nm", 150_000)), int(item.get("min_thickness_nm", 150_000)), int(item.get("priority", 0)), _boolean(item.get("keepout", False), "zone.keepout")) for item in payload.get("zones", [])]
        graphics = [Graphic(_uuid(item["id"]), _uuid(item["layer_id"]), GraphicKind(item["kind"]), tuple(_point(point) for point in item["points"]), int(item.get("stroke_width_nm", 150_000))) for item in payload.get("graphics", [])]
        definitions = [ComponentDefinition(_uuid(item["id"]), str(item["generic_type"]), tuple(PinDefinition(_uuid(pin["id"]), str(pin["number"]), str(pin.get("name", "")), PinElectricalType(pin.get("electrical_type", "unspecified")), bool(pin.get("required", False)), pin.get("voltage_min_mv"), pin.get("voltage_max_mv")) for pin in item.get("pins", [])), item.get("manufacturer"), item.get("mpn")) for item in payload.get("component_definitions", [])]
        footprints = [FootprintDefinition(_uuid(item["id"]), str(item["name"]), tuple(PadDefinition(_uuid(pad["id"]), str(pad["number"]), _point(pad["local_position"]), int(pad["size_x_nm"]), int(pad["size_y_nm"]), tuple(_uuid(layer_id) for layer_id in pad["copper_layer_ids"]), pad.get("drill_nm")) for pad in item.get("pads", [])), _polygon(item["courtyard"]) if item.get("courtyard") else None) for item in payload.get("footprint_definitions", [])]
        components = [ComponentInstance(_uuid(item["id"]), _uuid(item["definition_id"]), _uuid(item["footprint_id"]), str(item["reference"]), _point(item["position"]), int(item.get("rotation_degrees", 0)), str(item.get("side", "top")), bool(item.get("fitted", True)), bool(item.get("locked", False)), str(item.get("value", "")), {str(key): str(value) for key, value in item.get("properties", {}).items()}) for item in payload.get("components", [])]
        constraints = DesignConstraints(**{key: int(value) for key, value in payload.get("constraints", {}).items()})
        return Board(
            id=_uuid(payload["id"]), name=str(payload["name"]), outline=_polygon(payload["outline"]), layers=layers,
            nets=nets, terminals=terminals, traces=traces, vias=vias, keepouts=keepouts, components=components,
            component_definitions=definitions, footprint_definitions=footprints, constraints=constraints,
            schema_version=1, revision=int(payload.get("revision", 1)), cutouts=cutouts, zones=zones, graphics=graphics,
        )
    except (KeyError, TypeError, ValueError, SchemaMigrationError) as error:
        if isinstance(error, CanonicalPayloadError): raise
        raise CanonicalPayloadError("Malformed canonical board payload") from error
