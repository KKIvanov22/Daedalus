"""Safe native-board templates. Geometry remains canonical integer nanometres."""

from __future__ import annotations

import uuid

from .board import Board, ComponentDefinition, FootprintDefinition, Layer, LayerKind, PadDefinition, PinDefinition, PinElectricalType
from .geometry import Point2D, Polygon

MIN_BOARD_DIMENSION_NM = 1_000_000
MAX_BOARD_DIMENSION_NM = 1_000_000_000
_LIBRARY_NAMESPACE = uuid.UUID("d5d69d96-8b34-43ae-b3d4-9bcefb381004")

def built_in_library(layers: list[Layer]) -> tuple[list[ComponentDefinition], list[FootprintDefinition]]:
    """Small trusted starter library; user-defined catalog versions belong in a later service."""
    copper_ids = tuple(layer.id for layer in layers if layer.kind == LayerKind.COPPER_SIGNAL)
    entries = (("resistor", "R", PinElectricalType.PASSIVE), ("capacitor", "C", PinElectricalType.PASSIVE), ("led", "D", PinElectricalType.INPUT))
    definitions: list[ComponentDefinition] = []; footprints: list[FootprintDefinition] = []
    for kind, _, electrical_type in entries:
        definition_id, footprint_id = uuid.uuid5(_LIBRARY_NAMESPACE, f"definition:{kind}:v1"), uuid.uuid5(_LIBRARY_NAMESPACE, f"footprint:{kind}:v1")
        pins = tuple(PinDefinition(uuid.uuid5(definition_id, f"pin:{number}"), str(number), str(number), electrical_type, False) for number in (1, 2))
        pads = tuple(PadDefinition(uuid.uuid5(footprint_id, f"pad:{number}"), str(number), Point2D((-1 if number == 1 else 1) * 1_270_000, 0), 1_500_000, 1_500_000, copper_ids) for number in (1, 2))
        definitions.append(ComponentDefinition(definition_id, kind, pins)); footprints.append(FootprintDefinition(footprint_id, f"{kind}_through_hole", pads))
    return definitions, footprints

def rectangular_two_layer_board(name: str, width_nm: int, height_nm: int) -> Board:
    if not isinstance(width_nm, int) or not isinstance(height_nm, int) or isinstance(width_nm, bool) or isinstance(height_nm, bool) or not MIN_BOARD_DIMENSION_NM <= width_nm <= MAX_BOARD_DIMENSION_NM or not MIN_BOARD_DIMENSION_NM <= height_nm <= MAX_BOARD_DIMENSION_NM:
        raise ValueError("Board dimensions must be between 1 mm and 1 m")
    front, front_silk, dielectric, back, back_silk, edge = (uuid.uuid4() for _ in range(6))
    layers = [Layer(front, 0, "F.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(front_silk, 1, "F.SilkS", LayerKind.SILKSCREEN), Layer(dielectric, 2, "Core", LayerKind.DIELECTRIC, 1_530_000, material="FR-4", dielectric_constant=4.2), Layer(back, 3, "B.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(back_silk, 4, "B.SilkS", LayerKind.SILKSCREEN), Layer(edge, 5, "Edge.Cuts", LayerKind.EDGE)]
    definitions, footprints = built_in_library(layers)
    return Board(uuid.uuid4(), name, Polygon((Point2D(0, 0), Point2D(width_nm, 0), Point2D(width_nm, height_nm), Point2D(0, height_nm))), layers, component_definitions=definitions, footprint_definitions=footprints)
