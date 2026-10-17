"""Physical drill centers shared by package DRC and copper pours."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from math import cos, radians, sin

from .board import Board, LayerKind, PadDefinition, Via
from .geometry import BoundingBox, Point2D
from .pad_geometry import local_pad_shape
from shapely.geometry import Point


@dataclass(frozen=True, slots=True)
class BoardDrill:
    id: uuid.UUID
    owner_id: uuid.UUID
    position: Point2D
    diameter_nm: int
    layer_ids: tuple[uuid.UUID, ...]
    plated: bool
    pad: PadDefinition | None = None

    @property
    def bounds(self) -> BoundingBox:
        radius = (max(0, self.diameter_nm) + 1) // 2
        return BoundingBox(self.position.x - radius, self.position.y - radius, self.position.x + radius, self.position.y + radius)


def via_drill_layers(board: Board, via: Via) -> tuple[uuid.UUID, ...]:
    start, end = board.layer(via.start_layer_id), board.layer(via.end_layer_id)
    if start is None or end is None:
        return ()
    low, high = sorted((start.order, end.order))
    return tuple(layer.id for layer in board.layers if low <= layer.order <= high and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE})


def board_drills(board: Board, *, include_vias: bool = True) -> tuple[BoardDrill, ...]:
    footprints = {footprint.id: footprint for footprint in board.footprint_definitions}
    terminals = {(terminal.component_id, terminal.pad_id): terminal.id for terminal in board.terminals}
    copper = tuple(layer.id for layer in board.layers if layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE})
    drills = []
    for component in board.components:
        footprint = footprints.get(component.footprint_id)
        if footprint is None:
            continue
        angle = radians(component.rotation_degrees)
        for pad in footprint.pads:
            if pad.drill_nm is None:
                continue
            x = -pad.local_position.x if component.side == "bottom" else pad.local_position.x
            y = pad.local_position.y
            position = Point2D(component.position.x + round(x * cos(angle) - y * sin(angle)), component.position.y + round(x * sin(angle) + y * cos(angle)))
            terminal_id = terminals.get((component.id, pad.id))
            identifier = terminal_id or uuid.uuid5(component.id, f"drill:{pad.id}")
            drills.append(BoardDrill(identifier, terminal_id or component.id, position, pad.drill_nm, copper, pad.plated, pad))
    if include_vias:
        drills.extend(BoardDrill(via.id, via.id, via.position, via.drill_nm, via_drill_layers(board, via), via.plated) for via in board.vias)
    return tuple(drills)


def pad_annular_ring_nm(pad: PadDefinition) -> int:
    if pad.shape != "custom":
        return (min(pad.size_x_nm, pad.size_y_nm) - (pad.drill_nm or 0)) // 2
    shape = local_pad_shape(pad)
    center = Point(0, 0)
    radius = shape.boundary.distance(center) * 1_000_000 if not shape.is_empty and shape.covers(center) else 0
    return round(radius - (pad.drill_nm or 0) / 2)
