"""Safe native-board templates. Geometry remains canonical integer nanometres."""

from __future__ import annotations

import uuid

from .board import Board, ComponentDefinition, FootprintDefinition, Layer, LayerKind, PadDefinition, PinDefinition, PinElectricalType
from .geometry import Point2D, Polygon

MIN_BOARD_DIMENSION_NM = 1_000_000
MAX_BOARD_DIMENSION_NM = 1_000_000_000
_LIBRARY_NAMESPACE = uuid.UUID("d5d69d96-8b34-43ae-b3d4-9bcefb381004")

def built_in_library(layers: list[Layer]) -> tuple[list[ComponentDefinition], list[FootprintDefinition]]:
    """Trusted through-hole starter library for small prototype boards."""
    copper_ids = tuple(layer.id for layer in layers if layer.kind == LayerKind.COPPER_SIGNAL)
    definitions: list[ComponentDefinition] = []; footprints: list[FootprintDefinition] = []
    def add(kind: str, name: str, category: str, prefix: str, value: str, pins: tuple[tuple[str, str, PinElectricalType], ...], pads: tuple[tuple[str, int, int, str], ...], *, pad_size: int = 1_900_000, drill: int = 900_000) -> None:
        definition_id, footprint_id = uuid.uuid5(_LIBRARY_NAMESPACE, f"definition:{kind}:v1"), uuid.uuid5(_LIBRARY_NAMESPACE, f"footprint:{kind}:v1")
        pin_models = tuple(PinDefinition(uuid.uuid5(definition_id, f"pin:{number}"), number, pin_name, electrical_type, False) for number, pin_name, electrical_type in pins)
        pad_models = tuple(PadDefinition(uuid.uuid5(footprint_id, f"pad:{number}"), number, Point2D(x, y), pad_size, pad_size, copper_ids, drill, terminal_number) for number, x, y, terminal_number in pads)
        definitions.append(ComponentDefinition(definition_id, kind, pin_models, name=name, category=category, reference_prefix=prefix, default_value=value))
        footprints.append(FootprintDefinition(footprint_id, f"{kind}_through_hole", pad_models))

    passive_2 = (("1", "1", PinElectricalType.PASSIVE), ("2", "2", PinElectricalType.PASSIVE))
    add("resistor", "Resistor", "Passives", "R", "1k", passive_2, (("1", -1_270_000, 0, "1"), ("2", 1_270_000, 0, "2")))
    add("capacitor", "Capacitor", "Passives", "C", "100nF", passive_2, (("1", -1_270_000, 0, "1"), ("2", 1_270_000, 0, "2")))
    add("led", "LED", "Optoelectronics", "D", "LED", (("1", "Anode", PinElectricalType.INPUT), ("2", "Cathode", PinElectricalType.PASSIVE)), (("1", -1_270_000, 0, "1"), ("2", 1_270_000, 0, "2")))
    add("diode", "Diode", "Semiconductors", "D", "1N4148", passive_2, (("1", -5_080_000, 0, "1"), ("2", 5_080_000, 0, "2")))
    add("transistor_to92", "NPN transistor (TO-92)", "Semiconductors", "Q", "NPN", (("1", "Collector", PinElectricalType.PASSIVE), ("2", "Base", PinElectricalType.INPUT), ("3", "Emitter", PinElectricalType.PASSIVE)), (("1", -2_540_000, 0, "1"), ("2", 0, 0, "2"), ("3", 2_540_000, 0, "3")))
    add("pushbutton", "Tactile pushbutton", "Controls", "SW", "Button", passive_2, (("1", -3_250_000, -2_250_000, "1"), ("2", -3_250_000, 2_250_000, "1"), ("3", 3_250_000, 2_250_000, "2"), ("4", 3_250_000, -2_250_000, "2")))
    add("potentiometer", "Potentiometer", "Controls", "RV", "10k", (("1", "End A", PinElectricalType.PASSIVE), ("2", "Wiper", PinElectricalType.PASSIVE), ("3", "End B", PinElectricalType.PASSIVE)), (("1", -2_540_000, 0, "1"), ("2", 0, 0, "2"), ("3", 2_540_000, 0, "3")))
    for count in (2, 3, 4, 5, 6, 8):
        pins = tuple((str(index), str(index), PinElectricalType.PASSIVE) for index in range(1, count + 1))
        pads = tuple((str(index), 0, int((index - (count + 1) / 2) * 2_540_000), str(index)) for index in range(1, count + 1))
        add(f"header_{count}", f"Pin header {count}-pin", "Connectors", "J", f"Header {count}", pins, pads)
    add("screw_terminal_2", "Screw terminal 2-pin", "Connectors", "J", "Power input", passive_2, (("1", -2_540_000, 0, "1"), ("2", 2_540_000, 0, "2")), pad_size=2_400_000, drill=1_200_000)
    dip_pins = tuple((str(index), str(index), PinElectricalType.BIDIRECTIONAL) for index in range(1, 9))
    dip_pads = tuple((str(index), -3_810_000 if index <= 4 else 3_810_000, int((3.5 - ((index - 1) % 4)) * 2_540_000), str(index)) for index in range(1, 9))
    add("dip8", "DIP-8 IC", "Integrated circuits", "U", "DIP-8", dip_pins, dip_pads)
    add("regulator_to220", "3-pin regulator (TO-220)", "Power", "U", "Regulator", (("1", "Input", PinElectricalType.POWER_IN), ("2", "Ground", PinElectricalType.PASSIVE), ("3", "Output", PinElectricalType.POWER_OUT)), (("1", -2_540_000, 0, "1"), ("2", 0, 0, "2"), ("3", 2_540_000, 0, "3")))
    return definitions, footprints

def rectangular_two_layer_board(name: str, width_nm: int, height_nm: int) -> Board:
    if not isinstance(width_nm, int) or not isinstance(height_nm, int) or isinstance(width_nm, bool) or isinstance(height_nm, bool) or not MIN_BOARD_DIMENSION_NM <= width_nm <= MAX_BOARD_DIMENSION_NM or not MIN_BOARD_DIMENSION_NM <= height_nm <= MAX_BOARD_DIMENSION_NM:
        raise ValueError("Board dimensions must be between 1 mm and 1 m")
    front, front_silk, dielectric, back, back_silk, edge = (uuid.uuid4() for _ in range(6))
    layers = [Layer(front, 0, "F.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(front_silk, 1, "F.SilkS", LayerKind.SILKSCREEN), Layer(dielectric, 2, "Core", LayerKind.DIELECTRIC, 1_530_000, material="FR-4", dielectric_constant=4.2), Layer(back, 3, "B.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(back_silk, 4, "B.SilkS", LayerKind.SILKSCREEN), Layer(edge, 5, "Edge.Cuts", LayerKind.EDGE)]
    definitions, footprints = built_in_library(layers)
    return Board(uuid.uuid4(), name, Polygon((Point2D(0, 0), Point2D(width_nm, 0), Point2D(width_nm, height_nm), Point2D(0, height_nm))), layers, component_definitions=definitions, footprint_definitions=footprints)
