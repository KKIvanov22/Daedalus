"""Canonical PCB aggregate.  This module intentionally has no ORM/API imports."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from .geometry import LineSegment, Point2D, Polygon


def entity_id() -> uuid.UUID:
    return uuid.uuid4()


class LayerKind(StrEnum):
    COPPER_SIGNAL = "copper_signal"; COPPER_PLANE = "copper_plane"; DIELECTRIC = "dielectric"; SOLDER_MASK = "solder_mask"; SOLDER_PASTE = "solder_paste"; SILKSCREEN = "silkscreen"; COURTYARD = "courtyard"; FABRICATION = "fabrication"; ASSEMBLY = "assembly"; EDGE = "edge"; MECHANICAL = "mechanical"; KEEPOUT = "keepout"; USER = "user"


class PinElectricalType(StrEnum):
    INPUT = "input"; OUTPUT = "output"; BIDIRECTIONAL = "bidirectional"; TRI_STATE = "tri_state"; PASSIVE = "passive"; POWER_IN = "power_in"; POWER_OUT = "power_out"; GROUND = "ground"; NO_CONNECT = "no_connect"; UNSPECIFIED = "unspecified"


class ViaType(StrEnum):
    THROUGH = "through"; BLIND = "blind"; BURIED = "buried"; MICROVIA = "microvia"


class GraphicKind(StrEnum):
    LINE = "line"; POLYGON = "polygon"


class FootprintGraphicKind(StrEnum):
    LINE = "line"; RECTANGLE = "rectangle"; POLYGON = "polygon"; CIRCLE = "circle"; TEXT = "text"


class FootprintGraphicLayer(StrEnum):
    SILKSCREEN = "silkscreen"; FABRICATION = "fabrication"; COURTYARD = "courtyard"; ASSEMBLY = "assembly"


@dataclass(frozen=True, slots=True)
class Layer:
    id: uuid.UUID; order: int; name: str; kind: LayerKind; thickness_nm: int | None = None; enabled: bool = True; material: str | None = None; copper_thickness_nm: int | None = None; dielectric_constant: float | None = None


@dataclass(frozen=True, slots=True)
class PinDefinition:
    id: uuid.UUID; number: str; name: str = ""; electrical_type: PinElectricalType = PinElectricalType.UNSPECIFIED; required: bool = False; voltage_min_mv: int | None = None; voltage_max_mv: int | None = None; pad_number: str | None = None; aliases: tuple[str, ...] = (); capabilities: tuple[str, ...] = (); voltage_domain: str | None = None; notes: str | None = None


@dataclass(frozen=True, slots=True)
class PadDefinition:
    id: uuid.UUID; number: str; local_position: Point2D; size_x_nm: int; size_y_nm: int; copper_layer_ids: tuple[uuid.UUID, ...]; drill_nm: int | None = None; terminal_number: str | None = None; shape: str = "circle"; rotation_degrees: int = 0; plated: bool = True; mask_expansion_nm: int | None = None; paste_enabled: bool = False; roundrect_ratio: float = 0.25; custom_outline: tuple[Point2D, ...] = ()


@dataclass(frozen=True, slots=True)
class FootprintGraphic:
    kind: FootprintGraphicKind; layer: FootprintGraphicLayer; points: tuple[Point2D, ...] = (); stroke_width_nm: int = 150_000; text: str | None = None; radius_nm: int | None = None; rotation_degrees: int = 0; text_size_nm: int = 1_000_000; hidden: bool = False


@dataclass(frozen=True, slots=True)
class Asset3DDefinition:
    id: str; version: int; uri: str; sha256: str; format: str = "glb"; translation_mm: tuple[float, float, float] = (0.0, 0.0, 0.0); rotation_deg: tuple[float, float, float] = (0.0, 0.0, 0.0); scale: tuple[float, float, float] = (1.0, 1.0, 1.0); source_url: str | None = None; source_type: str = "generated"; license: str | None = None; attribution: str | None = None


@dataclass(frozen=True, slots=True)
class FootprintDefinition:
    id: uuid.UUID; name: str; pads: tuple[PadDefinition, ...]; courtyard: Polygon | None = None; version: int = 1; display_name: str | None = None; graphics: tuple[FootprintGraphic, ...] = (); body_outline: Polygon | None = None; source_url: str | None = None; source_type: str = "generated"; license: str | None = None; attribution: str | None = None; models: tuple[Asset3DDefinition, ...] = ()


@dataclass(frozen=True, slots=True)
class ComponentDefinition:
    id: uuid.UUID; generic_type: str; pins: tuple[PinDefinition, ...]; manufacturer: str | None = None; mpn: str | None = None; name: str = ""; category: str = "General"; reference_prefix: str = "U"; default_value: str = ""; version: int = 1; family: str | None = None; model: str | None = None; description: str | None = None; datasheet_url: str | None = None; product_url: str | None = None; footprint_version: int = 1; asset_3d: Asset3DDefinition | None = None; source_url: str | None = None; source_license: str | None = None; source_attribution: str | None = None


@dataclass(frozen=True, slots=True)
class ComponentInstance:
    id: uuid.UUID; definition_id: uuid.UUID; footprint_id: uuid.UUID; reference: str; position: Point2D; rotation_degrees: int = 0; side: str = "top"; fitted: bool = True; locked: bool = False; value: str = ""; properties: dict[str, str] = field(default_factory=dict); definition_version: int | None = None; footprint_version: int | None = None


@dataclass(frozen=True, slots=True)
class PadTerminal:
    id: uuid.UUID; component_id: uuid.UUID; pin_id: uuid.UUID; pad_id: uuid.UUID; net_id: uuid.UUID | None; position: Point2D; layer_ids: tuple[uuid.UUID, ...]; radius_nm: int


@dataclass(frozen=True, slots=True)
class Net:
    id: uuid.UUID; name: str; terminal_ids: tuple[uuid.UUID, ...] = (); class_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class NetClass:
    id: uuid.UUID; name: str; track_width_nm: int; clearance_nm: int; via_diameter_nm: int; via_drill_nm: int


@dataclass(frozen=True, slots=True)
class Trace:
    id: uuid.UUID; net_id: uuid.UUID; layer_id: uuid.UUID; width_nm: int; segments: tuple[LineSegment, ...]


@dataclass(frozen=True, slots=True)
class Via:
    id: uuid.UUID; net_id: uuid.UUID; position: Point2D; via_type: ViaType; diameter_nm: int; drill_nm: int; start_layer_id: uuid.UUID; end_layer_id: uuid.UUID; plated: bool = True


@dataclass(frozen=True, slots=True)
class Keepout:
    id: uuid.UUID; layer_ids: tuple[uuid.UUID, ...]; geometry: Polygon


@dataclass(frozen=True, slots=True)
class Zone:
    """Declarative copper-pour intent; fill geometry is derived per revision."""
    id: uuid.UUID; net_id: uuid.UUID | None; layer_ids: tuple[uuid.UUID, ...]; outline: Polygon; holes: tuple[Polygon, ...] = (); clearance_nm: int = 150_000; min_thickness_nm: int = 150_000; priority: int = 0; keepout: bool = False


@dataclass(frozen=True, slots=True)
class Graphic:
    """Renderer-independent user artwork; it never contributes to copper connectivity."""
    id: uuid.UUID; layer_id: uuid.UUID; kind: GraphicKind; points: tuple[Point2D, ...]; stroke_width_nm: int = 150_000


@dataclass(frozen=True, slots=True)
class DesignConstraints:
    min_trace_width_nm: int = 150_000; min_clearance_nm: int = 150_000; min_via_diameter_nm: int = 450_000; min_drill_nm: int = 250_000; min_annular_ring_nm: int = 100_000; hole_to_hole_clearance_nm: int = 250_000; copper_to_edge_nm: int = 250_000


@dataclass(slots=True)
class Board:
    id: uuid.UUID; name: str; outline: Polygon; layers: list[Layer]; nets: list[Net] = field(default_factory=list); terminals: list[PadTerminal] = field(default_factory=list); traces: list[Trace] = field(default_factory=list); vias: list[Via] = field(default_factory=list); keepouts: list[Keepout] = field(default_factory=list); components: list[ComponentInstance] = field(default_factory=list); component_definitions: list[ComponentDefinition] = field(default_factory=list); footprint_definitions: list[FootprintDefinition] = field(default_factory=list); constraints: DesignConstraints = field(default_factory=DesignConstraints); schema_version: int = 1; revision: int = 1; cutouts: list[Polygon] = field(default_factory=list); zones: list[Zone] = field(default_factory=list); graphics: list[Graphic] = field(default_factory=list); net_classes: list[NetClass] = field(default_factory=list)

    thickness_nm: int | None = None

    def layer(self, layer_id: uuid.UUID) -> Layer | None:
        return next((layer for layer in self.layers if layer.id == layer_id), None)

    def net(self, net_id: uuid.UUID) -> Net | None:
        return next((net for net in self.nets if net.id == net_id), None)

    def pin_for_terminal(self, terminal: PadTerminal) -> PinDefinition | None:
        instance = next((item for item in self.components if item.id == terminal.component_id), None)
        if instance is None:
            return None
        definition = next((item for item in self.component_definitions if item.id == instance.definition_id), None)
        return next((pin for pin in definition.pins if pin.id == terminal.pin_id), None) if definition else None


@dataclass(slots=True)
class PcbProject:
    id: uuid.UUID; name: str; board: Board; revision: int = 1; source_format: str = "daedalus"
