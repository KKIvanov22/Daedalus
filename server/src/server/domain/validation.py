"""Rule-driven structural, connectivity, DRC and ERC validation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from math import cos, radians, sin
from typing import Protocol
from shapely.geometry import Point as ShapePoint, Polygon as ShapePolygon

from .pad_geometry import terminal_shapes, shape_bounds
from .zone_fill import copper_shape
from .drill_geometry import board_drills, pad_annular_ring_nm, via_drill_layers

from .board import Board, GraphicKind, LayerKind, PadTerminal, PinElectricalType, Trace, ViaType
from .connectivity import ConnectivityResult, analyze_connectivity, connectivity_payload, copper_bounds
from .zone_fill import filled_zones, zone_geometry_valid
from .geometry import BoundingBox, LineSegment, Point2D, Polygon, SpatialIndex, segments_intersect
from .design_rules import DESIGN_RULE_MINIMUMS, valid_rule_value


class ValidationCategory(StrEnum):
    PARSE = "parse"; STRUCTURAL = "structural"; CONNECTIVITY = "connectivity"; ERC = "erc"; DRC = "drc"; RATINGS = "ratings"; SIMULATION = "simulation"


class Severity(StrEnum):
    INFO = "info"; WARNING = "warning"; ERROR = "error"; FATAL = "fatal"


@dataclass(frozen=True, slots=True)
class Violation:
    rule_id: str; category: ValidationCategory; severity: Severity; message_code: str; human_message: str; entity_ids: tuple[uuid.UUID, ...] = (); measured_value_nm: int | None = None; required_value_nm: int | None = None; location: tuple[int, int] | None = None; evidence: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ValidationReport:
    board_id: uuid.UUID; revision: int; violations: tuple[Violation, ...]

    @property
    def is_valid(self) -> bool:
        return not any(item.severity in {Severity.ERROR, Severity.FATAL} for item in self.violations)


class ValidationRule(Protocol):
    rule_id: str
    category: ValidationCategory
    def evaluate(self, board: Board) -> list[Violation]: ...


class StructuralRule:
    rule_id = "STRUCTURAL.CONSISTENCY"; category = ValidationCategory.STRUCTURAL
    def evaluate(self, board: Board) -> list[Violation]:
        violations: list[Violation] = []
        for rule in DESIGN_RULE_MINIMUMS:
            value = getattr(board.constraints,rule)
            if not valid_rule_value(rule,value):
                violations.append(Violation(self.rule_id,self.category,Severity.ERROR,"invalid_design_constraint",
                    "Board manufacturing constraint has an invalid nanometre value",(board.id,),evidence={"constraint":rule}))
        if board.thickness_nm is not None and not 0 < board.thickness_nm <= 100_000_000:
            violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_board_thickness", "Board thickness must be positive and at most 100 mm", (board.id,)))
        if not board.outline.is_simple():
            violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "malformed_outline", "Board outline is self-intersecting", (board.id,)))
        for index, cutout in enumerate(board.cutouts):
            if not cutout.is_simple():
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "malformed_cutout", "Board cutout is self-intersecting", (board.id,), evidence={"cutout_index": str(index)}))
            elif (not all(board.outline.contains(vertex) for vertex in cutout.vertices) or any(segments_intersect(cutout_edge, outline_edge) for cutout_edge in cutout.edges() for outline_edge in board.outline.edges())):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "cutout_outside_outline", "Board cutout must lie strictly inside the board outline", (board.id,), evidence={"cutout_index": str(index)}))
        for index, first in enumerate(board.cutouts):
            for second in board.cutouts[index + 1:]:
                if any(segments_intersect(first_edge, second_edge) for first_edge in first.edges() for second_edge in second.edges()) or first.contains(second.vertices[0]) or second.contains(first.vertices[0]):
                    violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "overlapping_cutouts", "Board cutouts must not overlap", (board.id,), evidence={"cutout_index": str(index)}))
        entity_lists = (board.layers, board.nets, board.net_classes, board.terminals, board.traces, board.vias, board.keepouts, board.components, board.zones, board.graphics)
        ids = [item.id for items in entity_lists for item in items]
        if len(ids) != len(set(ids)):
            violations.append(Violation(self.rule_id, self.category, Severity.FATAL, "duplicate_entity_id", "Board contains duplicate persistent entity IDs", (board.id,)))
        layers = {layer.id for layer in board.layers}
        if len({layer.order for layer in board.layers}) != len(board.layers):
            violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "duplicate_layer_order", "Board layers must have unique stackup orders", (board.id,)))
        for layer in board.layers:
            if layer.thickness_nm is not None and layer.thickness_nm <= 0 or layer.copper_thickness_nm is not None and layer.copper_thickness_nm <= 0 or layer.dielectric_constant is not None and layer.dielectric_constant <= 0:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_stackup_layer", "Layer physical properties must be positive", (layer.id,)))
        nets = {net.id for net in board.nets}
        net_classes = {net_class.id for net_class in board.net_classes}
        if len({net_class.name.casefold() for net_class in board.net_classes}) != len(board.net_classes):
            violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "duplicate_net_class_name", "Board contains duplicate net class names", (board.id,)))
        for net_class in board.net_classes:
            if min(net_class.track_width_nm, net_class.clearance_nm, net_class.via_diameter_nm, net_class.via_drill_nm) <= 0 or net_class.via_drill_nm >= net_class.via_diameter_nm:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_net_class", "Net class routing dimensions are invalid", (net_class.id,)))
        for net in board.nets:
            if net.class_id is not None and net.class_id not in net_classes:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_net_class_reference", "Net references a missing net class", (net.id,)))
        definitions = {definition.id: definition for definition in board.component_definitions}
        footprints = {footprint.id: footprint for footprint in board.footprint_definitions}
        components = {component.id: component for component in board.components}
        references = [component.reference.casefold() for component in board.components]
        if len(references) != len(set(references)):
            violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "duplicate_component_reference", "Board contains duplicate component references", tuple(component.id for component in board.components)))
        for component in board.components:
            if component.definition_id not in definitions or component.footprint_id not in footprints:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "broken_component_dependency", "Component references a missing definition or footprint", (component.id,)))
            if not board.outline.contains(component.position) or any(cutout.contains(component.position) for cutout in board.cutouts):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "component_outside_board", "Component anchor must lie on the board outside cutouts", (component.id,)))
        for trace in board.traces:
            if trace.layer_id not in layers or trace.net_id not in nets or not trace.segments:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_trace_reference", "Trace references a missing layer/net or has no geometry", (trace.id,)))
            elif (layer := board.layer(trace.layer_id)) is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_trace_layer", "Trace must use an enabled copper layer", (trace.id,)))
        for via in board.vias:
            if via.net_id not in nets or via.start_layer_id not in layers or via.end_layer_id not in layers:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_via_reference", "Via references a missing layer or net", (via.id,)))
            elif (start_layer := board.layer(via.start_layer_id)) is None or (end_layer := board.layer(via.end_layer_id)) is None or start_layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or end_layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not start_layer.enabled or not end_layer.enabled:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_via_layer", "Via must span enabled copper layers", (via.id,)))
            if via.start_layer_id == via.end_layer_id or via.via_type != ViaType.THROUGH:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_via_span", "This editor supports through vias spanning distinct layers only", (via.id,)))
            else:
                copper_layers = sorted((layer for layer in board.layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}), key=lambda layer: layer.order)
                if len(copper_layers) >= 2 and {via.start_layer_id, via.end_layer_id} != {copper_layers[0].id, copper_layers[-1].id}:
                    violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_via_span", "Through vias must span the outermost enabled copper layers", (via.id,)))
        for keepout in board.keepouts:
            if (
                not keepout.layer_ids
                or len(set(keepout.layer_ids)) != len(keepout.layer_ids)
                or any(
                    (layer := board.layer(layer_id)) is None
                    or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}
                    or not layer.enabled
                    for layer_id in keepout.layer_ids
                )
            ):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_keepout_layer_reference", "Keepout must reference enabled copper layers", (keepout.id,)))
            if (
                not keepout.geometry.is_simple()
                or not all(board.outline.contains(vertex) and not any(cutout.contains(vertex) for cutout in board.cutouts) for vertex in keepout.geometry.vertices)
                or any(segments_intersect(keepout_edge, boundary_edge) for keepout_edge in keepout.geometry.edges() for boundary in (board.outline, *board.cutouts) for boundary_edge in boundary.edges())
                or any(keepout.geometry.contains(cutout.vertices[0]) for cutout in board.cutouts)
            ):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_keepout_geometry", "Keepout must be simple and lie inside the board outside cutouts", (keepout.id,)))
        for zone in board.zones:
            if zone.net_id is None and not zone.keepout:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "zone_missing_net", "Copper zone requires a net", (zone.id,)))
            if zone.net_id is not None and zone.net_id not in nets:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_net_reference", "Zone references a missing net", (zone.id,)))
            zone_layers = [board.layer(layer_id) for layer_id in zone.layer_ids]
            if not zone.layer_ids or len(set(zone.layer_ids)) != len(zone.layer_ids) or any(layer is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled for layer in zone_layers):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_layer_reference", "Zone references invalid board layers", (zone.id,)))
            if zone.clearance_nm < 0 or zone.min_thickness_nm <= 0:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_constraints", "Zone clearance or minimum thickness is invalid", (zone.id,)))
            if not zone.outline.is_simple() or not all(board.outline.contains(vertex) for vertex in zone.outline.vertices) or any(segments_intersect(zone_edge, boundary_edge) for zone_edge in zone.outline.edges() for boundary in (board.outline, *board.cutouts) for boundary_edge in boundary.edges()):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_geometry", "Zone outline must be simple and lie inside the board", (zone.id,)))
            for hole in zone.holes:
                if not hole.is_simple() or not all(zone.outline.contains(vertex) for vertex in hole.vertices) or any(segments_intersect(hole_edge, outline_edge) for hole_edge in hole.edges() for outline_edge in zone.outline.edges()):
                    violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_hole", "Zone hole must be simple and lie strictly inside its zone", (zone.id,)))
            if not zone_geometry_valid(zone):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_zone_hole", "Zone holes must not overlap or touch", (zone.id,)))
        for graphic in board.graphics:
            if graphic.layer_id not in layers or graphic.stroke_width_nm <= 0:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_graphic_reference", "Graphic references an invalid layer or stroke width", (graphic.id,)))
            minimum_points = 2 if graphic.kind == GraphicKind.LINE else 3
            graphic_edges = (LineSegment(*graphic.points),) if graphic.kind == GraphicKind.LINE and len(graphic.points) == 2 else Polygon(graphic.points).edges() if len(graphic.points) >= 3 else ()
            if len(graphic.points) != minimum_points or not all(board.outline.contains(point) and not any(cutout.contains(point) for cutout in board.cutouts) for point in graphic.points) or any(segments_intersect(graphic_edge, edge) for graphic_edge in graphic_edges for boundary in (board.outline, *board.cutouts) for edge in boundary.edges()):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_graphic_geometry", "Graphic geometry is invalid or outside the board", (graphic.id,)))
            elif graphic.kind == GraphicKind.POLYGON and not Polygon(graphic.points).is_simple():
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_graphic_geometry", "Graphic polygon is self-intersecting", (graphic.id,)))
        for terminal in board.terminals:
            if terminal.net_id is not None and terminal.net_id not in nets:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "unresolved_net_reference", "Pad terminal references a missing net", (terminal.id,)))
            terminal_layers = [board.layer(layer_id) for layer_id in terminal.layer_ids]
            if terminal.radius_nm <= 0 or not terminal.layer_ids or any(layer is None or layer.kind not in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE} or not layer.enabled for layer in terminal_layers):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_pad_geometry", "Pad terminal must have positive geometry on enabled copper layers", (terminal.id,)))
            if not board.outline.contains(terminal.position) or any(cutout.contains(terminal.position) for cutout in board.cutouts):
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "pad_outside_board", "Pad terminal must lie on the board outside cutouts", (terminal.id,)))
            component = components.get(terminal.component_id)
            definition = definitions.get(component.definition_id) if component else None
            footprint = footprints.get(component.footprint_id) if component else None
            if component is None or definition is None or footprint is None or terminal.pin_id not in {pin.id for pin in definition.pins} or terminal.pad_id not in {pad.id for pad in footprint.pads}:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_pad_mapping", "Pad terminal has an invalid component, pin, or pad mapping", (terminal.id,)))
        for net in board.nets:
            assigned = {terminal.id for terminal in board.terminals if terminal.net_id == net.id}
            if len(net.terminal_ids) != len(set(net.terminal_ids)) or set(net.terminal_ids) != assigned:
                violations.append(Violation(self.rule_id, self.category, Severity.ERROR, "net_terminal_mapping_mismatch", "Net terminal IDs must exactly match terminal assignments", (net.id, *tuple(sorted(assigned, key=str)))))
        return violations


class ConnectivityRule:
    rule_id = "CONNECTIVITY.PHYSICAL_LOGICAL"; category = ValidationCategory.CONNECTIVITY
    def evaluate(self, board: Board, analysis: ConnectivityResult | None = None) -> list[Violation]:
        result: list[Violation] = []
        for issue in (analysis if analysis is not None else analyze_connectivity(board)).issues:
            code = issue.code
            result.append(Violation(self.rule_id, self.category, Severity.ERROR, code, "Expected net is physically open" if code == "open_net" else "Copper electrically connects multiple nets", issue.entity_ids, evidence={"net_ids": ",".join(map(str, issue.net_ids))}))
        return result


def _courtyard(board: Board, component_id: uuid.UUID) -> Polygon | None:
    component = next((item for item in board.components if item.id == component_id), None)
    if component is None: return None
    footprint = next((item for item in board.footprint_definitions if item.id == component.footprint_id), None)
    if footprint is None or footprint.courtyard is None: return None
    angle = radians(component.rotation_degrees)
    def transform(local):
        x = -local.x if component.side == "bottom" else local.x
        return type(local)(component.position.x + round(x * cos(angle) - local.y * sin(angle)), component.position.y + round(x * sin(angle) + local.y * cos(angle)))
    return Polygon(tuple(transform(point) for point in footprint.courtyard.vertices))

def _polygons_overlap(first: Polygon, second: Polygon) -> bool:
    return any(segments_intersect(first_edge, second_edge) for first_edge in first.edges() for second_edge in second.edges()) or first.contains(second.vertices[0]) or second.contains(first.vertices[0])


def _point_overlaps_keepout(point: Point2D, radius: float, outline: Polygon, holes: tuple[Polygon, ...]) -> bool:
    if not outline.contains(point) and all(edge.distance_to_point(point) > radius for edge in outline.edges()):
        return False
    return not any(hole.contains(point) and all(edge.distance_to_point(point) > radius for edge in hole.edges()) for hole in holes)


def _segment_overlaps_keepout(segment: LineSegment, radius: float, outline: Polygon, holes: tuple[Polygon, ...]) -> bool:
    if not (outline.contains(segment.start) or outline.contains(segment.end) or any(segment.distance_to_segment(edge) <= radius for edge in outline.edges())):
        return False
    return not any(hole.contains(segment.start) and hole.contains(segment.end) and all(segment.distance_to_segment(edge) > radius for edge in hole.edges()) for hole in holes)


class DrcRule:
    rule_id = "DRC.BASIC"; category = ValidationCategory.DRC
    def evaluate(self, board: Board) -> list[Violation]:
        items: list[Violation] = []
        copper_edges = tuple(edge for polygon in (board.outline, *board.cutouts) for edge in polygon.edges())
        net_classes = {net_class.id: net_class for net_class in board.net_classes}
        net_by_id = {net.id: net for net in board.nets}
        net_clearance = {net.id: max(board.constraints.min_clearance_nm, net_classes[net.class_id].clearance_nm if net.class_id in net_classes else 0) for net in board.nets}
        max_clearance = max((board.constraints.min_clearance_nm, *net_clearance.values()))
        terminal_index, trace_index, via_index = SpatialIndex(), SpatialIndex(), SpatialIndex()
        pad_shapes = terminal_shapes(board)
        copper_shapes = {item.id: (pad_shapes[item.id] if item.id in pad_shapes else copper_shape(item)) for item in (*board.terminals, *board.traces, *board.vias) if not isinstance(item, Trace) or item.segments} if pad_shapes else {}
        terminal_bounds = {item.id: shape_bounds(pad_shapes[item.id]) if item.id in pad_shapes else copper_bounds(item) for item in board.terminals}
        trace_bounds = {item.id: copper_bounds(item) for item in board.traces if item.segments}
        via_bounds = {item.id: copper_bounds(item, include_drill=True) for item in board.vias}
        terminal_ordinals = {item.id: ordinal for ordinal, item in enumerate(board.terminals)}
        for ordinal, terminal in enumerate(board.terminals):
            terminal_index.insert(terminal_bounds[terminal.id], (ordinal, terminal))
        for ordinal, trace in enumerate(board.traces):
            if trace.segments:
                trace_index.insert(trace_bounds[trace.id], (ordinal, trace))
        for ordinal, via in enumerate(board.vias):
            via_index.insert(via_bounds[via.id], (ordinal, via))
        terminals_by_layer: dict[uuid.UUID, list[PadTerminal]] = {}
        for terminal in board.terminals:
            for layer_id in terminal.layer_ids:
                terminals_by_layer.setdefault(layer_id, []).append(terminal)
        board_area = ShapePolygon([(p.x / 1_000_000, p.y / 1_000_000) for p in board.outline.vertices], [[(p.x / 1_000_000, p.y / 1_000_000) for p in hole.vertices] for hole in board.cutouts])
        for terminal in board.terminals:
            shape = pad_shapes.get(terminal.id)
            if shape is None:
                shape = copper_shape(terminal)
            if not board_area.covers(shape):
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_outside_board", "Pad copper extends outside the board", (terminal.id,)))
            elif shape.distance(board_area.boundary) * 1_000_000 < board.constraints.copper_to_edge_nm:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_to_edge_clearance_too_small", "Pad is too close to the board edge", (terminal.id,)))
        checked_terminal_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for layer_id, layer_terminals in terminals_by_layer.items():
            for first in layer_terminals:
                for ordinal, second in terminal_index.query(terminal_bounds[first.id], max_clearance):
                    if ordinal <= terminal_ordinals[first.id] or layer_id not in second.layer_ids: continue
                    pair = tuple(sorted((first.id, second.id)))
                    if pair in checked_terminal_pairs: continue
                    checked_terminal_pairs.add(pair)
                    if first.net_id is not None and first.net_id == second.net_id: continue
                    required_clearance = max(net_clearance.get(first.net_id, board.constraints.min_clearance_nm), net_clearance.get(second.net_id, board.constraints.min_clearance_nm))
                    distance = copper_shapes[first.id].distance(copper_shapes[second.id]) * 1_000_000 if first.id in pad_shapes or second.id in pad_shapes else ((first.position.x - second.position.x) ** 2 + (first.position.y - second.position.y) ** 2) ** .5 - first.radius_nm - second.radius_nm
                    if distance < required_clearance:
                        items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Pad-to-pad copper clearance is below the configured minimum", (first.id, second.id), max(0, int(distance)), required_clearance))
        for trace in board.traces:
            trace_net = net_by_id.get(trace.net_id)
            net_class = net_classes.get(trace_net.class_id) if trace_net and trace_net.class_id else None
            minimum_width = max(board.constraints.min_trace_width_nm, net_class.track_width_nm) if net_class else board.constraints.min_trace_width_nm
            if trace.width_nm < minimum_width:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "trace_too_thin", "Trace width is below the configured minimum", (trace.id,), trace.width_nm, minimum_width))
            for segment in trace.segments:
                if not board.outline.contains(segment.start) or not board.outline.contains(segment.end):
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_outside_board", "Trace extends outside the board outline", (trace.id,)))
                    break
                if any(cutout.contains(segment.start) or cutout.contains(segment.end) or any(segments_intersect(segment, edge) for edge in cutout.edges()) for cutout in board.cutouts):
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_in_cutout", "Trace intersects a board cutout", (trace.id,)))
                    break
                edge_distance = min(segment.distance_to_segment(edge) for edge in copper_edges) - trace.width_nm / 2
                if edge_distance < board.constraints.copper_to_edge_nm:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_to_edge_clearance_too_small", "Trace is too close to the board edge", (trace.id,), max(0, int(edge_distance)), board.constraints.copper_to_edge_nm))
                    break
            if not trace.segments: continue
            for _, terminal in terminal_index.query(trace_bounds[trace.id], max_clearance):
                if terminal.net_id == trace.net_id or trace.layer_id not in terminal.layer_ids: continue
                required_clearance = max(net_clearance.get(trace.net_id, board.constraints.min_clearance_nm), net_clearance.get(terminal.net_id, board.constraints.min_clearance_nm))
                distance = copper_shapes[trace.id].distance(pad_shapes[terminal.id]) * 1_000_000 if terminal.id in pad_shapes else min(segment.distance_to_point(terminal.position) for segment in trace.segments) - trace.width_nm / 2 - terminal.radius_nm
                if distance < required_clearance:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Trace-to-pad copper clearance is below the configured minimum", (trace.id, terminal.id), max(0, int(distance)), required_clearance))
        for index, first in enumerate(board.traces):
            if not first.segments: continue
            for ordinal, second in trace_index.query(trace_bounds[first.id], max_clearance):
                if ordinal <= index or first.layer_id != second.layer_id or first.net_id == second.net_id: continue
                distance = min(a.distance_to_segment(b) - (first.width_nm + second.width_nm) / 2 for a in first.segments for b in second.segments)
                required_clearance = max(net_clearance.get(first.net_id, board.constraints.min_clearance_nm), net_clearance.get(second.net_id, board.constraints.min_clearance_nm))
                if distance < required_clearance:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Copper clearance is below the configured minimum", (first.id, second.id), max(0, int(distance)), required_clearance))
        for via in board.vias:
            if via.diameter_nm < board.constraints.min_via_diameter_nm or via.drill_nm < board.constraints.min_drill_nm or via.drill_nm >= via.diameter_nm:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "invalid_via_size", "Via diameter/drill violates board constraints", (via.id,)))
            elif (via.diameter_nm - via.drill_nm) // 2 < board.constraints.min_annular_ring_nm:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "annular_ring_too_small", "Via annular ring is below the configured minimum", (via.id,), (via.diameter_nm - via.drill_nm) // 2, board.constraints.min_annular_ring_nm))
            net = net_by_id.get(via.net_id); net_class = net_classes.get(net.class_id) if net and net.class_id else None
            if net_class and via.diameter_nm < net_class.via_diameter_nm:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "via_diameter_too_small", "Via diameter is below the assigned net class minimum", (via.id,), via.diameter_nm, net_class.via_diameter_nm))
            if net_class and via.drill_nm < net_class.via_drill_nm:
                items.append(Violation(self.rule_id, self.category, Severity.ERROR, "via_drill_too_small", "Via drill is below the assigned net class minimum", (via.id,), via.drill_nm, net_class.via_drill_nm))
            if not board.outline.contains(via.position): items.append(Violation(self.rule_id, self.category, Severity.ERROR, "via_outside_board", "Via lies outside board outline", (via.id,)))
            elif any(cutout.contains(via.position) for cutout in board.cutouts): items.append(Violation(self.rule_id, self.category, Severity.ERROR, "via_in_cutout", "Via lies inside a board cutout", (via.id,)))
            else:
                edge_distance = min(edge.distance_to_point(via.position) for edge in copper_edges) - via.diameter_nm / 2
                if edge_distance < board.constraints.copper_to_edge_nm:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_to_edge_clearance_too_small", "Via is too close to the board edge", (via.id,), max(0, int(edge_distance)), board.constraints.copper_to_edge_nm))
            start_order = board.layer(via.start_layer_id).order if board.layer(via.start_layer_id) else 0
            end_order = board.layer(via.end_layer_id).order if board.layer(via.end_layer_id) else 0
            via_copper_layers = {layer.id for layer in board.layers if min(start_order, end_order) <= layer.order <= max(start_order, end_order) and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
            for _, terminal in terminal_index.query(via_bounds[via.id], max_clearance):
                if terminal.net_id == via.net_id or not via_copper_layers.intersection(terminal.layer_ids): continue
                required_clearance = max(net_clearance.get(via.net_id, board.constraints.min_clearance_nm), net_clearance.get(terminal.net_id, board.constraints.min_clearance_nm))
                distance = copper_shapes[via.id].distance(pad_shapes[terminal.id]) * 1_000_000 if terminal.id in pad_shapes else ((via.position.x - terminal.position.x) ** 2 + (via.position.y - terminal.position.y) ** 2) ** .5 - via.diameter_nm / 2 - terminal.radius_nm
                if distance < required_clearance:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Via-to-pad copper clearance is below the configured minimum", (via.id, terminal.id), max(0, int(distance)), required_clearance))
            for _, trace in trace_index.query(via_bounds[via.id], max_clearance):
                if trace.net_id == via.net_id or trace.layer_id not in via_copper_layers: continue
                required_clearance = max(net_clearance.get(via.net_id, board.constraints.min_clearance_nm), net_clearance.get(trace.net_id, board.constraints.min_clearance_nm))
                distance = min(segment.distance_to_point(via.position) - (trace.width_nm + via.diameter_nm) / 2 for segment in trace.segments)
                if distance < required_clearance:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Via-to-track copper clearance is below the configured minimum", (via.id, trace.id), max(0, int(distance)), required_clearance))
        for index, first in enumerate(board.vias):
            for ordinal, second in via_index.query(via_bounds[first.id], max(max_clearance, board.constraints.hole_to_hole_clearance_nm)):
                if ordinal <= index: continue
                if first.net_id != second.net_id:
                    clearance = ((first.position.x - second.position.x) ** 2 + (first.position.y - second.position.y) ** 2) ** .5 - (first.diameter_nm + second.diameter_nm) / 2
                    required_clearance = max(net_clearance.get(first.net_id, board.constraints.min_clearance_nm), net_clearance.get(second.net_id, board.constraints.min_clearance_nm))
                    if clearance < required_clearance:
                        items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_clearance_too_small", "Via-to-via copper clearance is below the configured minimum", (first.id, second.id), max(0, int(clearance)), required_clearance))
        keepout_index = SpatialIndex()
        for keepout in board.keepouts:
            keepout_index.insert(keepout.geometry.bounding_box, (keepout.id, set(keepout.layer_ids), keepout.geometry, ()))
        for zone in board.zones:
            if zone.keepout:
                keepout_index.insert(zone.outline.bounding_box, (zone.id, set(zone.layer_ids), zone.outline, zone.holes))
        for trace in board.traces:
            if not trace.segments: continue
            for keepout_id, layer_ids, outline, holes in keepout_index.query(trace_bounds[trace.id]):
                if trace.layer_id in layer_ids and any(_segment_overlaps_keepout(segment, trace.width_nm / 2, outline, holes) for segment in trace.segments):
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "keepout_violation", "Trace intersects a copper keepout", (trace.id, keepout_id)))
        for via in board.vias:
            start_order = board.layer(via.start_layer_id).order if board.layer(via.start_layer_id) else 0
            end_order = board.layer(via.end_layer_id).order if board.layer(via.end_layer_id) else 0
            covered_layers = {layer.id for layer in board.layers if min(start_order, end_order) <= layer.order <= max(start_order, end_order) and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}}
            for keepout_id, layer_ids, outline, holes in keepout_index.query(via_bounds[via.id]):
                if covered_layers.intersection(layer_ids) and _point_overlaps_keepout(via.position, via.diameter_nm / 2, outline, holes):
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "keepout_violation", "Via intersects a copper keepout", (via.id, keepout_id)))
        for terminal in board.terminals:
            for keepout_id, layer_ids, outline, holes in keepout_index.query(terminal_bounds[terminal.id]):
                overlaps = pad_shapes[terminal.id].intersects(ShapePolygon([(p.x / 1_000_000, p.y / 1_000_000) for p in outline.vertices], [[(p.x / 1_000_000, p.y / 1_000_000) for p in hole.vertices] for hole in holes])) if terminal.id in pad_shapes else _point_overlaps_keepout(terminal.position, terminal.radius_nm, outline, holes)
                if set(terminal.layer_ids).intersection(layer_ids) and overlaps:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "keepout_violation", "Pad intersects a copper keepout", (terminal.id, keepout_id)))
        courtyards = [(component.id, _courtyard(board, component.id)) for component in board.components]
        for index, (first_id, first) in enumerate(courtyards):
            if first is None: continue
            for second_id, second in courtyards[index + 1:]:
                if second is not None and _polygons_overlap(first, second):
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "courtyard_overlap", "Component courtyards overlap", (first_id, second_id)))
        return items


class ErcRule:
    rule_id = "ERC.PIN_SEMANTICS"; category = ValidationCategory.ERC
    def evaluate(self, board: Board) -> list[Violation]:
        result: list[Violation] = []
        terminals_by_net: dict[uuid.UUID, list[PadTerminal]] = {}
        terminals_by_pin: dict[tuple[uuid.UUID, uuid.UUID], list[PadTerminal]] = {}
        components = {component.id: component.definition_id for component in board.components}
        pins = {(definition.id, pin.id): pin for definition in board.component_definitions for pin in definition.pins}
        def pin_for(terminal: PadTerminal):
            return pins.get((components.get(terminal.component_id), terminal.pin_id))
        for terminal in board.terminals:
            if terminal.net_id: terminals_by_net.setdefault(terminal.net_id, []).append(terminal)
            terminals_by_pin.setdefault((terminal.component_id, terminal.pin_id), []).append(terminal)
        for terminals in terminals_by_pin.values():
            pin = pin_for(terminals[0])
            connected = [terminal for terminal in terminals if terminal.net_id is not None]
            if pin and pin.required and not connected:
                result.append(Violation(self.rule_id, self.category, Severity.ERROR, "mandatory_pin_unconnected", "Required component pin has no assigned net", tuple(terminal.id for terminal in terminals)))
            if pin and pin.electrical_type == PinElectricalType.NO_CONNECT and connected:
                result.append(Violation(self.rule_id, self.category, Severity.ERROR, "no_connect_contradicted", "No-connect pin is assigned to a net", tuple(terminal.id for terminal in connected)))
        for net_id, terminals in terminals_by_net.items():
            # Repeated physical pads do not create extra output drivers.
            unique = {(terminal.component_id, terminal.pin_id): terminal for terminal in terminals}
            pin_types = [pin.electrical_type for terminal in unique.values() if (pin := pin_for(terminal))]
            if PinElectricalType.POWER_IN in pin_types and PinElectricalType.POWER_OUT not in pin_types:
                result.append(Violation(self.rule_id, self.category, Severity.ERROR, "power_input_without_source", "Power input has no power-output source on its net", tuple(item.id for item in terminals)))
            if pin_types.count(PinElectricalType.POWER_OUT) > 1:
                result.append(Violation(self.rule_id, self.category, Severity.ERROR, "conflicting_power_outputs", "Multiple power outputs share a net", tuple(item.id for item in terminals)))
            if pin_types.count(PinElectricalType.OUTPUT) > 1:
                result.append(Violation(self.rule_id, self.category, Severity.ERROR, "output_conflict", "Multiple outputs share a net", tuple(item.id for item in terminals)))
        return result


class DrillRule:
    rule_id = "DRC.DRILLS"; category = ValidationCategory.DRC

    def evaluate(self, board: Board) -> list[Violation]:
        drills = board_drills(board)
        if not drills:
            return []
        items: list[Violation] = []
        area = ShapePolygon([(point.x / 1e6, point.y / 1e6) for point in board.outline.vertices], [[(point.x / 1e6, point.y / 1e6) for point in cutout.vertices] for cutout in board.cutouts])
        index = SpatialIndex()
        for ordinal, drill in enumerate(drills):
            index.insert(drill.bounds, (ordinal, drill))
            if drill.pad is not None:
                if drill.diameter_nm < board.constraints.min_drill_nm:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "drill_too_small", "Package drill is below the configured minimum", (drill.owner_id,), drill.diameter_nm, board.constraints.min_drill_nm, (drill.position.x, drill.position.y)))
                if drill.plated:
                    ring = pad_annular_ring_nm(drill.pad)
                    if ring < board.constraints.min_annular_ring_nm:
                        items.append(Violation(self.rule_id, self.category, Severity.ERROR, "annular_ring_too_small", "Package pad annular ring is below the configured minimum", (drill.owner_id,), ring, board.constraints.min_annular_ring_nm, (drill.position.x, drill.position.y)))
                point = ShapePoint(drill.position.x / 1e6, drill.position.y / 1e6)
                if not area.covers(point) or point.distance(area.boundary) * 1e6 + .001 < drill.diameter_nm / 2:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "drill_outside_board", "Package drill extends outside the board or into a cutout", (drill.owner_id,), location=(drill.position.x, drill.position.y)))
        for ordinal, first in enumerate(drills):
            for other_ordinal, second in index.query(first.bounds, board.constraints.hole_to_hole_clearance_nm):
                if other_ordinal <= ordinal or not set(first.layer_ids).intersection(second.layer_ids):
                    continue
                # Coincident identical drills describe one physical hole, e.g.
                # a repeated pad stack or an alternative component footprint.
                if first.position == second.position and first.diameter_nm == second.diameter_nm and first.plated == second.plated and set(first.layer_ids) == set(second.layer_ids):
                    continue
                clearance = ((first.position.x - second.position.x) ** 2 + (first.position.y - second.position.y) ** 2) ** .5 - (first.diameter_nm + second.diameter_nm) / 2
                if clearance < board.constraints.hole_to_hole_clearance_nm:
                    ids = tuple(dict.fromkeys((first.owner_id, second.owner_id)))
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "hole_to_hole_clearance_too_small", "Board drills are too close", ids, max(0, round(clearance)), board.constraints.hole_to_hole_clearance_nm, (first.position.x, first.position.y)))
        mechanical = [drill for drill in drills if drill.pad is not None and not drill.plated and drill.diameter_nm > 0]
        if not mechanical:
            return items
        net_classes = {item.id: item for item in board.net_classes}
        clearances = {net.id: max(board.constraints.min_clearance_nm, net_classes[net.class_id].clearance_nm if net.class_id in net_classes else 0) for net in board.nets}
        maximum_clearance = max((board.constraints.min_clearance_nm, *clearances.values()))
        pad_shapes, copper_index = terminal_shapes(board), SpatialIndex()
        for copper in (*board.terminals, *board.traces, *board.vias):
            if isinstance(copper, Trace) and not copper.segments:
                continue
            shape = pad_shapes.get(copper.id)
            if shape is None:
                shape = copper_shape(copper)
            layers = (copper.layer_id,) if isinstance(copper, Trace) else copper.layer_ids if isinstance(copper, PadTerminal) else via_drill_layers(board, copper)
            copper_index.insert(shape_bounds(shape), (copper, shape, set(layers)))
        for drill in mechanical:
            point = ShapePoint(drill.position.x / 1e6, drill.position.y / 1e6)
            for copper, shape, layers in copper_index.query(drill.bounds, maximum_clearance):
                if not layers.intersection(drill.layer_ids):
                    continue
                clearance = shape.distance(point) * 1e6 - drill.diameter_nm / 2
                required = clearances.get(copper.net_id, board.constraints.min_clearance_nm)
                if clearance < required:
                    items.append(Violation(self.rule_id, self.category, Severity.ERROR, "copper_to_hole_clearance_too_small", "Copper is too close to a non-plated package hole", (copper.id, drill.owner_id), max(0, round(clearance)), required, (drill.position.x, drill.position.y)))
        return items


DEFAULT_RULES: tuple[ValidationRule, ...] = (StructuralRule(), ConnectivityRule(), DrcRule(), DrillRule(), ErcRule())


def validate_board(board: Board, rules: tuple[ValidationRule, ...] = DEFAULT_RULES, *, connectivity: ConnectivityResult | None = None) -> ValidationReport:
    return ValidationReport(board.id, board.revision, tuple(
        violation
        for rule in rules
        for violation in (rule.evaluate(board, connectivity) if isinstance(rule, ConnectivityRule) else rule.evaluate(board))
    ))


def evaluate_editor_board(board: Board) -> tuple[ValidationReport, dict[str, object]]:
    """Compute transient fill and islands once for validation and editor response."""
    pieces = filled_zones(board)
    analysis = analyze_connectivity(board, pieces)
    return validate_board(board, connectivity=analysis), connectivity_payload(board, pieces, analysis)
