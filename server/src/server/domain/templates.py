"""Safe native-board templates. Geometry remains canonical integer nanometres."""

from __future__ import annotations

import uuid

from .board import Asset3DDefinition, Board, ComponentDefinition, FootprintDefinition, FootprintGraphic, FootprintGraphicKind, FootprintGraphicLayer, Layer, LayerKind, PadDefinition, PinDefinition, PinElectricalType
from .geometry import Point2D, Polygon

MIN_BOARD_DIMENSION_NM = 1_000_000
MAX_BOARD_DIMENSION_NM = 1_000_000_000
_LIBRARY_NAMESPACE = uuid.UUID("d5d69d96-8b34-43ae-b3d4-9bcefb381004")

def built_in_library(layers: list[Layer], *, package_version: int | None = None) -> tuple[list[ComponentDefinition], list[FootprintDefinition]]:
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
    add("voltage_source", "DC voltage source", "Simulation", "V", "5V", (("1", "+", PinElectricalType.POWER_OUT), ("2", "-", PinElectricalType.GROUND)), (("1", -1_270_000, 0, "1"), ("2", 1_270_000, 0, "2")))
    add("ground", "Ground reference", "Simulation", "GND", "0V", (("1", "GND", PinElectricalType.GROUND),), (("1", 0, 0, "1"),), pad_size=2_200_000, drill=1_000_000)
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

    def add_module(kind: str, name: str, manufacturer: str, model: str, pins: tuple[str, ...], width_nm: int, *, capabilities: dict[str, tuple[str, ...]], power: set[str], ground: set[str]) -> None:
        definition_id, footprint_id = uuid.uuid5(_LIBRARY_NAMESPACE, f"definition:{kind}:v1"), uuid.uuid5(_LIBRARY_NAMESPACE, f"footprint:{kind}:v1")
        rows = (len(pins) + 1) // 2
        pin_models = tuple(PinDefinition(uuid.uuid5(definition_id, f"pin:{index}"), str(index), label, PinElectricalType.GROUND if label in ground else PinElectricalType.POWER_IN if label in power else PinElectricalType.BIDIRECTIONAL, False, pad_number=str(index), aliases=(label.replace("GPIO", ""),) if label.startswith("GPIO") else (), capabilities=capabilities.get(label, ("gpio",) if label.startswith("GPIO") else ("power",) if label in power else ("ground",) if label in ground else ())) for index, label in enumerate(pins, 1))
        pad_models = tuple(PadDefinition(uuid.uuid5(footprint_id, f"pad:{index}"), str(index), Point2D(-width_nm // 2 if index <= rows else width_nm // 2, int((rows - 1) / 2 * 2_540_000 - ((index - 1) % rows) * 2_540_000)), 1_900_000, 1_900_000, copper_ids, 900_000, str(index), "circle") for index in range(1, len(pins) + 1))
        body = Polygon((Point2D(-width_nm // 2 - 1_500_000, -rows * 1_270_000 - 1_500_000), Point2D(width_nm // 2 + 1_500_000, -rows * 1_270_000 - 1_500_000), Point2D(width_nm // 2 + 1_500_000, rows * 1_270_000 + 1_500_000), Point2D(-width_nm // 2 - 1_500_000, rows * 1_270_000 + 1_500_000)))
        usb = (Point2D(-4_000_000, -rows * 1_270_000 - 1_300_000), Point2D(4_000_000, -rows * 1_270_000 + 2_000_000))
        controller = (Point2D(-4_000_000, -4_000_000), Point2D(4_000_000, 4_000_000))
        graphics = (FootprintGraphic(FootprintGraphicKind.POLYGON, FootprintGraphicLayer.SILKSCREEN, body.vertices), FootprintGraphic(FootprintGraphicKind.RECTANGLE, FootprintGraphicLayer.FABRICATION, usb), FootprintGraphic(FootprintGraphicKind.RECTANGLE, FootprintGraphicLayer.FABRICATION, controller), FootprintGraphic(FootprintGraphicKind.TEXT, FootprintGraphicLayer.SILKSCREEN, (Point2D(0, 6_000_000),), text=model), FootprintGraphic(FootprintGraphicKind.CIRCLE, FootprintGraphicLayer.SILKSCREEN, (pad_models[0].local_position,), radius_nm=1_400_000))
        assets = {"raspberry_pi_pico": Asset3DDefinition("raspberry-pi-pico-v1", 1, "/models/mcu/raspberry-pi-pico-v1.glb", "7dfbe66650dea73270e189fe87cad9d4549dfc15cf8af25a11db984e07b380bd", format="glb", scale=(2.54, 2.54, 2.54), source_url="https://github.com/recursivenomad/ki-lime-pi-to-go", source_type="third_party", license="MIT-0 OR CC0-1.0", attribution="Peter S. Hollander / Ki-Lime Pi Pico"), "arduino_nano": Asset3DDefinition("arduino-nano-v1", 1, "/models/mcu/arduino-nano-v1.glb", "4cda39b0f71442e027adc8528f9b3eefbfa8c142e2424c70e9344f5288f61c87", format="glb", scale=(2.54, 2.54, 2.54), source_url="https://github.com/g200kg/kicad-lib-arduino", source_type="third_party", license="CC0-1.0", attribution="g200kg / kicad-lib-arduino")}
        asset = assets.get(kind)
        definitions.append(ComponentDefinition(definition_id, kind, pin_models, manufacturer=manufacturer, name=name, category="MCU modules", reference_prefix="U", default_value=model, family="MCU development module", model=model, description=f"Documented {model} through-hole carrier module.", datasheet_url="https://docs.espressif.com/" if kind.startswith("esp32") else "https://www.raspberrypi.com/documentation/microcontrollers/" if kind == "raspberry_pi_pico" else "https://docs.arduino.cc/hardware/nano/", asset_3d=asset, source_url="built-in documented module pinout", source_license="Documentation-derived geometry", source_attribution=manufacturer))
        footprints.append(FootprintDefinition(footprint_id, f"{kind}_through_hole", pad_models, courtyard=body, display_name=f"{name} carrier footprint", graphics=graphics, body_outline=body, source_url="built-in documented carrier geometry", source_type="derived", license="Documentation-derived geometry", attribution=manufacturer))

    add_module("esp32_devkit_v1", "ESP32 DevKit V1", "Espressif", "ESP32 DevKit V1 (30-pin)", ("3V3", "EN", "GPIO36/VP", "GPIO39/VN", "GPIO34", "GPIO35", "GPIO32", "GPIO33", "GPIO25", "GPIO26", "GPIO27", "GPIO14", "GPIO12", "GND", "VIN", "GND", "GPIO23", "GPIO22", "GPIO1/TX0", "GPIO3/RX0", "GPIO21", "GND", "GPIO19", "GPIO18", "GPIO5", "GPIO17", "GPIO16", "GPIO4", "GPIO0", "GPIO2"), 22_860_000, capabilities={"GPIO1/TX0": ("gpio", "uart", "programming"), "GPIO3/RX0": ("gpio", "uart", "programming"), "GPIO21": ("gpio", "i2c"), "GPIO22": ("gpio", "i2c"), "GPIO18": ("gpio", "spi", "pwm"), "GPIO23": ("gpio", "spi", "pwm"), "GPIO36/VP": ("gpio", "adc"), "GPIO39/VN": ("gpio", "adc"), "EN": ("enable", "reset")}, power={"VIN", "3V3"}, ground={"GND"})
    add_module("raspberry_pi_pico", "Raspberry Pi Pico", "Raspberry Pi", "Raspberry Pi Pico", ("GP0", "GP1", "GND", "GP2", "GP3", "GP4", "GP5", "GND", "GP6", "GP7", "GP8", "GP9", "GND", "GP10", "GP11", "GP12", "GP13", "GND", "GP14", "GP15", "GP16", "GP17", "GND", "GP18", "GP19", "GP20", "GP21", "GND", "GP22", "RUN", "GP26/ADC0", "GP27/ADC1", "AGND", "GP28/ADC2", "ADC_VREF", "3V3_EN", "3V3", "VSYS", "VBUS", "GND"), 20_320_000, capabilities={**{f"GP{i}": ("gpio", "pwm", "uart", "spi", "i2c") for i in range(23)}, "GP26/ADC0": ("gpio", "adc", "pwm"), "GP27/ADC1": ("gpio", "adc", "pwm"), "GP28/ADC2": ("gpio", "adc", "pwm"), "RUN": ("reset",)}, power={"3V3", "VSYS", "VBUS", "3V3_EN", "ADC_VREF"}, ground={"GND", "AGND"})
    add_module("arduino_nano", "Arduino Nano", "Arduino", "Arduino Nano (classic ATmega328P)", ("D13/SCK", "3V3", "AREF", "A0", "A1", "A2", "A3", "A4/SDA", "A5/SCL", "A6", "A7", "5V", "RST", "GND", "VIN", "D12/MISO", "D11/MOSI/PWM", "D10/SS/PWM", "D9/PWM", "D8", "D7", "D6/PWM", "D5/PWM", "D4", "D3/INT1/PWM", "D2/INT0", "GND", "RST", "D0/RX", "D1/TX"), 17_780_000, capabilities={"D13/SCK": ("gpio", "spi"), "D12/MISO": ("gpio", "spi"), "D11/MOSI/PWM": ("gpio", "spi", "pwm"), "A4/SDA": ("gpio", "adc", "i2c"), "A5/SCL": ("gpio", "adc", "i2c"), "D0/RX": ("gpio", "uart", "programming"), "D1/TX": ("gpio", "uart", "programming"), "RST": ("reset",)}, power={"3V3", "5V", "VIN", "AREF"}, ground={"GND"})
    from .package_library import verified_library
    return verified_library(definitions, footprints, layers, version=package_version)

def rectangular_two_layer_board(name: str, width_nm: int, height_nm: int) -> Board:
    if not isinstance(width_nm, int) or not isinstance(height_nm, int) or isinstance(width_nm, bool) or isinstance(height_nm, bool) or not MIN_BOARD_DIMENSION_NM <= width_nm <= MAX_BOARD_DIMENSION_NM or not MIN_BOARD_DIMENSION_NM <= height_nm <= MAX_BOARD_DIMENSION_NM:
        raise ValueError("Board dimensions must be between 1 mm and 1 m")
    front, front_silk, dielectric, back, back_silk, edge = (uuid.uuid4() for _ in range(6))
    layers = [Layer(front, 0, "F.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(front_silk, 1, "F.SilkS", LayerKind.SILKSCREEN), Layer(dielectric, 2, "Core", LayerKind.DIELECTRIC, 1_530_000, material="FR-4", dielectric_constant=4.2), Layer(back, 3, "B.Cu", LayerKind.COPPER_SIGNAL, 35_000, material="copper", copper_thickness_nm=35_000), Layer(back_silk, 4, "B.SilkS", LayerKind.SILKSCREEN), Layer(edge, 5, "Edge.Cuts", LayerKind.EDGE)]
    definitions, footprints = built_in_library(layers)
    return Board(uuid.uuid4(), name, Polygon((Point2D(0, 0), Point2D(width_nm, 0), Point2D(width_nm, height_nm), Point2D(0, height_nm))), layers, component_definitions=definitions, footprint_definitions=footprints)
