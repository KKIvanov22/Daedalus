import { packageBounds } from "./package-geometry.ts";
import type { CanonicalBoard, PointNm, PcbOperation, ProjectComponentDefinitionVersion, ProjectFootprintDefinitionVersion } from "@/lib/contracts";
import { outlineOperationPayload } from "./outline-operation.ts";

export function inverseOperations(board: CanonicalBoard, operations: PcbOperation[]): PcbOperation[] | undefined {
  const inverse: PcbOperation[] = [];
  for (const operation of operations) {
    const payload = operation.payload;
    const make = (type: PcbOperation["type"], data: Record<string, unknown>): PcbOperation => ({ ...operation, type, payload: data });
    const component = board.components.find(item => item.id === payload.component_id);
    const net = board.nets.find(item => item.id === payload.net_id);
    const netClass = board.net_classes?.find(item => item.id === payload.net_class_id);
    const terminal = board.terminals.find(item => item.id === payload.terminal_id);
    const track = board.traces.find(item => item.id === payload.track_id);
    const via = board.vias.find(item => item.id === payload.via_id);
    const zone = board.zones?.find(item => item.id === payload.zone_id);
    const graphic = board.graphics?.find(item => item.id === payload.graphic_id);
    let reversed: PcbOperation[] | undefined;
    switch (operation.type) {
      case "create_net": reversed = [make("delete_net", { net_id: payload.net_id })]; break;
      case "delete_net": if (net) reversed = [make("create_net", { net_id: net.id, name: net.name, class_id: net.class_id ?? null })]; break;
      case "rename_net": if (net) reversed = [make("rename_net", { net_id: net.id, name: net.name })]; break;
      case "create_net_class": reversed = [make("delete_net_class", { net_class_id: payload.net_class_id })]; break;
      case "delete_net_class": if (netClass) reversed = [make("create_net_class", { net_class_id: netClass.id, name: netClass.name, track_width_nm: netClass.track_width_nm, clearance_nm: netClass.clearance_nm, via_diameter_nm: netClass.via_diameter_nm, via_drill_nm: netClass.via_drill_nm })]; break;
      case "assign_net_class": if (net) reversed = [make("assign_net_class", { net_id: net.id, class_id: net.class_id ?? null })]; break;
      case "assign_pad_to_net": if (terminal) reversed = [make("assign_pad_to_net", { terminal_id: terminal.id, net_id: terminal.net_id })]; break;
      case "add_track_segment": case "restore_track": reversed = [make("delete_track", { track_id: payload.track_id })]; break;
      case "delete_track": if (track) reversed = [make("restore_track", { track_id: track.id, net_id: track.net_id, layer_id: track.layer_id, width_nm: track.width_nm, segments: track.segments })]; break;
      case "add_via": reversed = [make("delete_via", { via_id: payload.via_id })]; break;
      case "delete_via": if (via?.drill_nm && via.start_layer_id && via.end_layer_id) reversed = [make("add_via", { via_id: via.id, net_id: via.net_id, position: via.position, diameter_nm: via.diameter_nm, drill_nm: via.drill_nm, start_layer_id: via.start_layer_id, end_layer_id: via.end_layer_id, via_type: via.via_type ?? "through" })]; break;
      case "place_component": reversed = [make("delete_component", { component_id: payload.component_id })]; break;
      case "move_component": if (component) reversed = [make("move_component", { component_id: component.id, position: component.position })]; break;
      case "rotate_component": if (component) reversed = [make("rotate_component", { component_id: component.id, rotation_degrees: component.rotation_degrees })]; break;
      case "flip_component": if (component) reversed = [make("flip_component", { component_id: component.id })]; break;
      case "delete_component": if (component) {
        const terminals = board.terminals.filter(item => item.component_id === component.id);
        reversed = [make("place_component", { component_id: component.id, definition_id: component.definition_id, footprint_id: component.footprint_id, reference: component.reference, position: component.position, rotation_degrees: component.rotation_degrees, side: component.side, value: component.value, properties: component.properties, definition_version: component.definition_version ?? undefined, footprint_version: component.footprint_version ?? undefined, terminal_ids: Object.fromEntries(terminals.map(item => [item.pad_id, item.id])) }), ...terminals.filter(item => item.net_id).map(item => make("assign_pad_to_net", { terminal_id: item.id, net_id: item.net_id }))];
        if (component.locked) reversed.push(make("set_component_locked", { component_id: component.id, locked: true }));
      } break;
      case "set_component_locked": if (component) reversed = [make("set_component_locked", { component_id: component.id, locked: component.locked })]; break;
      case "update_component_properties": if (component) reversed = [make("update_component_properties", { component_id: component.id, value: component.value, properties: component.properties })]; break;
      case "replace_component_package": if (component) reversed = [make("replace_component_package", {
        component_id: component.id, source_definition_id: payload.definition_id, source_footprint_id: payload.footprint_id,
        definition_id: component.definition_id, footprint_id: component.footprint_id,
        terminal_map: Object.fromEntries(board.terminals.filter(item => item.component_id === component.id).map(item => [item.id, item.pad_id])),
      })]; break;
      case "edit_board_outline": reversed = [make("edit_board_outline", outlineOperationPayload(board.outline.vertices, board.cutouts))]; break;
      case "add_zone": reversed = [make("delete_zone", { zone_id: payload.zone_id })]; break;
      case "delete_zone": if (zone) reversed = [make("add_zone", { zone_id: zone.id, net_id: zone.net_id, layer_ids: zone.layer_ids, outline: zone.outline.vertices, holes: zone.holes.map(item => item.vertices), clearance_nm: zone.clearance_nm, min_thickness_nm: zone.min_thickness_nm, priority: zone.priority, keepout: zone.keepout })]; break;
      case "add_graphic": reversed = [make("delete_graphic", { graphic_id: payload.graphic_id })]; break;
      case "delete_graphic": if (graphic) reversed = [make("add_graphic", { graphic_id: graphic.id, layer_id: graphic.layer_id, kind: graphic.kind, points: graphic.points, stroke_width_nm: graphic.stroke_width_nm })]; break;
      case "add_builtin_library_entry": case "add_catalog_library_entry": {
        const definitionId = String(payload.component_definition_version_id ?? payload.definition_id ?? (payload.component_definition as { id?: string } | undefined)?.id ?? "");
        const footprintId = String(payload.footprint_definition_version_id ?? payload.footprint_id ?? (payload.footprint_definition as { id?: string } | undefined)?.id ?? "");
        reversed = [make("remove_board_library_entry", { definition_id: definitionId && !board.component_definitions.some(item => item.id === definitionId) ? definitionId : null, footprint_id: footprintId && !board.footprint_definitions.some(item => item.id === footprintId) ? footprintId : null })];
        if (!reversed[0].payload.definition_id && !reversed[0].payload.footprint_id) reversed = [];
      } break;
      case "remove_board_library_entry": return undefined;
    }
    if (!reversed) return undefined;
    inverse.unshift(...reversed);
  }
  // Remove newly introduced library versions only after all component inverses.
  // Several replacements can share one package during recovered/rebased history.
  const seenDefinitions = new Set<string>(), seenFootprints = new Set<string>();
  const removals: PcbOperation[] = [];
  for (const operation of inverse.filter(item => item.type === "remove_board_library_entry")) {
    const definitionId = typeof operation.payload.definition_id === "string" && !seenDefinitions.has(operation.payload.definition_id) ? operation.payload.definition_id : null;
    const footprintId = typeof operation.payload.footprint_id === "string" && !seenFootprints.has(operation.payload.footprint_id) ? operation.payload.footprint_id : null;
    if (definitionId) seenDefinitions.add(definitionId);
    if (footprintId) seenFootprints.add(footprintId);
    if (definitionId || footprintId) removals.push({ ...operation, payload: { definition_id: definitionId, footprint_id: footprintId } });
  }
  return [...inverse.filter(item => item.type !== "remove_board_library_entry"), ...removals];
}

export const footprintBounds = packageBounds;

export function componentContains(board: CanonicalBoard, component: CanonicalBoard["components"][number], point: PointNm) {
  const b = footprintBounds(board.footprint_definitions.find(f => f.id === component.footprint_id));
  const angle = -component.rotation_degrees * Math.PI / 180;
  const dx = point.x - component.position.x, dy = point.y - component.position.y;
  const x = (dx * Math.cos(angle) - dy * Math.sin(angle)) * (component.side === "bottom" ? -1 : 1);
  const y = dx * Math.sin(angle) + dy * Math.cos(angle);
  return x >= b.minX - 300_000 && x <= b.maxX + 300_000 && y >= b.minY - 300_000 && y <= b.maxY + 300_000;
}

export function movedBoard(board: CanonicalBoard, id: string, position: PointNm): CanonicalBoard {
  const component = board.components.find(c => c.id === id);
  if (!component || component.locked) return board;
  const dx = position.x - component.position.x, dy = position.y - component.position.y;
  return { ...board, components: board.components.map(c => c.id === id ? { ...c, position } : c), terminals: board.terminals.map(t => t.component_id === id ? { ...t, position: { x: t.position.x + dx, y: t.position.y + dy } } : t) };
}

export function terminalPosition(local: PointNm, origin: PointNm, rotation: number, side: string): PointNm {
  const x = side === "bottom" ? -local.x : local.x;
  const angle = rotation * Math.PI / 180;
  return { x: origin.x + Math.round(x * Math.cos(angle) - local.y * Math.sin(angle)), y: origin.y + Math.round(x * Math.sin(angle) + local.y * Math.cos(angle)) };
}

export function componentPadLayers(board: CanonicalBoard, layers: string[], side: string) {
  const copper = board.layers.filter(layer => layer.enabled && layer.kind.startsWith("copper")).sort((a, b) => a.order - b.order);
  if (side !== "bottom" || copper.length < 2) return layers;
  return layers.map(id => id === copper[0].id ? copper.at(-1)!.id : id === copper.at(-1)!.id ? copper[0].id : id);
}

export function placedBoard(board: CanonicalBoard, component: CanonicalBoard["components"][number], terminalIds: Record<string, string>): CanonicalBoard {
  const definition = board.component_definitions.find(item => item.id === component.definition_id);
  const footprint = board.footprint_definitions.find(item => item.id === component.footprint_id);
  if (!definition || !footprint || !footprint.pads) throw new Error("Component library dependency is missing.");
  const terminals = footprint.pads.filter(pad => pad.plated !== false).map(pad => {
    const direct = definition.pins?.filter(item => item.number === (pad.terminal_number || pad.number)) ?? [];
    const matches = direct.length ? direct : definition.pins?.filter(item => item.pad_number === pad.number) ?? [];
    if (matches.length !== 1 || !terminalIds[pad.id]) throw new Error("Component pads must map to exactly one terminal in the selected definition.");
    const pin = matches[0];
    return { id: terminalIds[pad.id], component_id: component.id, pin_id: pin.id, pad_id: pad.id, net_id: null, position: terminalPosition(pad.local_position, component.position, component.rotation_degrees, component.side), radius_nm: Math.floor(Math.max(pad.size_x_nm, pad.size_y_nm) / 2), layer_ids: componentPadLayers(board, pad.copper_layer_ids ?? [], component.side) };
  });
  return { ...board, components: [...board.components, component], terminals: [...board.terminals, ...terminals] };
}

export function catalogPlacementBoard(
  board: CanonicalBoard,
  catalogComponent: ProjectComponentDefinitionVersion,
  catalogFootprint: ProjectFootprintDefinitionVersion,
  component: CanonicalBoard["components"][number],
  terminalIds: Record<string, string>,
): CanonicalBoard {
  const definitionId = catalogComponent.component_definition_version_id;
  const footprintId = catalogFootprint.footprint_definition_version_id;
  const copper = board.layers
    .filter(layer => layer.enabled && (layer.kind === "copper_signal" || layer.kind === "copper_plane"))
    .sort((left, right) => left.order - right.order);
  if (copper.length < 2) throw new Error("Board has no top and bottom copper layers.");
  const bySide = { top: copper[0].id, bottom: copper[copper.length - 1].id };
  const definitions: CanonicalBoard = {
    ...board,
    component_definitions: board.component_definitions.some(item => item.id === definitionId)
      ? board.component_definitions
      : [...board.component_definitions, {
          id: definitionId, generic_type: catalogComponent.payload.generic_type,
          name: catalogComponent.payload.generic_type,
          manufacturer: catalogComponent.payload.manufacturer ?? null,
          mpn: catalogComponent.payload.mpn ?? null,
          category: "General", reference_prefix: "U", default_value: "", version: 1,
          pins: catalogComponent.payload.pins.map(pin => ({
            id: pin.pin_id, number: pin.number, name: pin.name ?? "",
            electrical_type: pin.electrical_type ?? "unspecified", required: pin.required ?? false,
          })),
        }],
    footprint_definitions: board.footprint_definitions.some(item => item.id === footprintId)
      ? board.footprint_definitions
      : [...board.footprint_definitions, {
          ...catalogFootprint.payload, id: footprintId, name: catalogFootprint.payload.name, version: 1,
          pads: catalogFootprint.payload.pads.map(pad => ({
            ...pad, id: pad.pad_id, number: pad.number, terminal_number: pad.terminal_number ?? pad.number,
            local_position: { x: pad.x_nm, y: pad.y_nm },
            size_x_nm: pad.size_x_nm, size_y_nm: pad.size_y_nm,
            drill_nm: pad.drill_nm ?? null,
            copper_layer_ids: pad.copper_sides.map(side => bySide[side as keyof typeof bySide]),
          })),
        }],
  };
  return placedBoard(definitions, component, terminalIds);
}

export function transformedBoard(board: CanonicalBoard, id: string, rotation: number, side: string): CanonicalBoard {
  const component = board.components.find(item => item.id === id);
  if (!component) return board;
  const footprint = board.footprint_definitions.find(item => item.id === component.footprint_id);
  const pads = new Map((footprint?.pads ?? []).map(pad => [pad.id, pad]));
  return { ...board,
    components: board.components.map(item => item.id === id ? { ...item, rotation_degrees: rotation, side } : item),
    terminals: board.terminals.map(item => {
      if (item.component_id !== id) return item;
      const pad = pads.get(item.pad_id);
      return pad ? { ...item, position: terminalPosition(pad.local_position, component.position, rotation, side), layer_ids: componentPadLayers(board, pad.copper_layer_ids ?? item.layer_ids, side) } : item;
    }),
  };
}

export function deletedBoard(board: CanonicalBoard, ids: ReadonlySet<string>): CanonicalBoard {
  const removedTerminals = new Set(board.terminals.filter(item => ids.has(item.component_id)).map(item => item.id));
  return { ...board,
    components: board.components.filter(item => !ids.has(item.id)),
    terminals: board.terminals.filter(item => !removedTerminals.has(item.id)),
    nets: board.nets.map(net => ({ ...net, terminal_ids: net.terminal_ids.filter(id => !removedTerminals.has(id)) })),
  };
}
