import type { CanonicalBoard, PointNm, PcbOperation } from "@/lib/contracts";

export function inversePlacementOperations(board: CanonicalBoard, operations: PcbOperation[]): PcbOperation[] | undefined {
  const inverse: PcbOperation[] = [];
  for (const operation of operations) {
    const component = board.components.find(c => c.id === operation.payload.component_id);
    const base = { ...operation };
    if (operation.type === "place_component") inverse.unshift({ ...base, type: "delete_component", payload: { component_id: operation.payload.component_id } });
    else if (operation.type === "move_component" && component) inverse.unshift({ ...base, payload: { component_id: component.id, position: component.position } });
    else if (operation.type === "rotate_component" && component) inverse.unshift({ ...base, payload: { component_id: component.id, rotation_degrees: component.rotation_degrees } });
    else if (operation.type === "flip_component" && component) inverse.unshift(base);
    else if (operation.type === "set_component_locked" && component) inverse.unshift({ ...base, payload: { component_id: component.id, locked: component.locked } });
    else return undefined;
  }
  return inverse;
}

export function footprintBounds(footprint: CanonicalBoard["footprint_definitions"][number] | undefined) {
  const points = [...(footprint?.body_outline?.vertices ?? []), ...(footprint?.pads ?? []).flatMap(p => [
    { x: p.local_position.x - p.size_x_nm / 2, y: p.local_position.y - p.size_y_nm / 2 },
    { x: p.local_position.x + p.size_x_nm / 2, y: p.local_position.y + p.size_y_nm / 2 },
  ])];
  return points.length ? { minX: Math.min(...points.map(p => p.x)), maxX: Math.max(...points.map(p => p.x)), minY: Math.min(...points.map(p => p.y)), maxY: Math.max(...points.map(p => p.y)) } : { minX: -2_000_000, maxX: 2_000_000, minY: -1_500_000, maxY: 1_500_000 };
}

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

export function placedBoard(board: CanonicalBoard, component: CanonicalBoard["components"][number], terminalIds: Record<string, string>): CanonicalBoard {
  const definition = board.component_definitions.find(item => item.id === component.definition_id);
  const footprint = board.footprint_definitions.find(item => item.id === component.footprint_id);
  if (!definition || !footprint || !footprint.pads) throw new Error("Component library dependency is missing.");
  const terminals = footprint.pads.map(pad => {
    const pin = definition.pins?.find(item => item.number === (pad.terminal_number ?? pad.number) || item.pad_number === pad.number);
    if (!pin || !terminalIds[pad.id]) throw new Error("Component pads do not match the selected definition.");
    return { id: terminalIds[pad.id], component_id: component.id, pin_id: pin.id, pad_id: pad.id, net_id: null, position: terminalPosition(pad.local_position, component.position, component.rotation_degrees, component.side), radius_nm: Math.floor(Math.max(pad.size_x_nm, pad.size_y_nm) / 2), layer_ids: pad.copper_layer_ids ?? [] };
  });
  return { ...board, components: [...board.components, component], terminals: [...board.terminals, ...terminals] };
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
      return pad ? { ...item, position: terminalPosition(pad.local_position, component.position, rotation, side) } : item;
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
