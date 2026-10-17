import type { CanonicalBoard, PcbOperation } from "../lib/contracts";
import { inverseOperations } from "./placement-geometry.ts";

type Entity = { id: string };
type Target = { key: string; before: readonly Entity[]; after: readonly Entity[]; kind: "create" | "delete" | "edit" };

function target(board: CanonicalBoard, finalBoard: CanonicalBoard, operation: PcbOperation): Target | null {
  const payload = operation.payload;
  const collection = (
    key: string,
    id: unknown,
    before: readonly Entity[] | undefined,
    after: readonly Entity[] | undefined,
    kind: Target["kind"],
  ): Target | null => typeof id === "string" ? { key: `${key}:${id}`, before: before ?? [], after: after ?? [], kind } : null;
  switch (operation.type) {
    case "create_net": return collection("net", payload.net_id, board.nets, finalBoard.nets, "create");
    case "delete_net": return collection("net", payload.net_id, board.nets, finalBoard.nets, "delete");
    case "rename_net": case "assign_net_class": return collection("net", payload.net_id, board.nets, finalBoard.nets, "edit");
    case "create_net_class": return collection("class", payload.net_class_id, board.net_classes, finalBoard.net_classes, "create");
    case "delete_net_class": return collection("class", payload.net_class_id, board.net_classes, finalBoard.net_classes, "delete");
    case "place_component": return collection("component", payload.component_id, board.components, finalBoard.components, "create");
    case "delete_component": return collection("component", payload.component_id, board.components, finalBoard.components, "delete");
    case "replace_component_package": case "move_component": case "rotate_component": case "flip_component": case "set_component_locked": case "update_component_properties":
      return collection("component", payload.component_id, board.components, finalBoard.components, "edit");
    case "add_track_segment": case "restore_track": return collection("track", payload.track_id, board.traces, finalBoard.traces, "create");
    case "delete_track": return collection("track", payload.track_id, board.traces, finalBoard.traces, "delete");
    case "add_via": return collection("via", payload.via_id, board.vias, finalBoard.vias, "create");
    case "delete_via": return collection("via", payload.via_id, board.vias, finalBoard.vias, "delete");
    case "add_zone": return collection("zone", payload.zone_id, board.zones, finalBoard.zones, "create");
    case "delete_zone": return collection("zone", payload.zone_id, board.zones, finalBoard.zones, "delete");
    case "add_graphic": return collection("graphic", payload.graphic_id, board.graphics, finalBoard.graphics, "create");
    case "delete_graphic": return collection("graphic", payload.graphic_id, board.graphics, finalBoard.graphics, "delete");
    case "assign_pad_to_net": return collection("terminal", payload.terminal_id, board.terminals, finalBoard.terminals, "edit");
    default: return null;
  }
}

function rebasedInverse(baseBoard: CanonicalBoard, finalBoard: CanonicalBoard, operations: PcbOperation[]) {
  const targets = operations.map(operation => target(baseBoard, finalBoard, operation));
  const firstCreates = new Set<string>();
  const lastDeletes = new Map<string, number>();
  const lastPackages = new Map<string, number>();
  targets.forEach((item, index) => { if (item?.kind === "delete") lastDeletes.set(item.key, index); });
  operations.forEach((operation, index) => { if (operation.type === "replace_component_package") lastPackages.set(String(operation.payload.component_id), index); });
  const filtered: PcbOperation[] = [];
  operations.forEach((operation, index) => {
    const item = targets[index];
    if (operation.type === "add_catalog_library_entry" || operation.type === "add_builtin_library_entry") {
      const definitionId = String(operation.payload.component_definition_version_id ?? operation.payload.definition_id ?? "");
      const footprintId = String(operation.payload.footprint_definition_version_id ?? operation.payload.footprint_id ?? "");
      const addedDefinition = definitionId && !baseBoard.component_definitions.some(definition => definition.id === definitionId) && finalBoard.component_definitions.some(definition => definition.id === definitionId);
      const addedFootprint = footprintId && !baseBoard.footprint_definitions.some(footprint => footprint.id === footprintId) && finalBoard.footprint_definitions.some(footprint => footprint.id === footprintId);
      if (addedDefinition || addedFootprint) filtered.push({ ...operation, payload: operation.type === "add_builtin_library_entry"
        ? { ...operation.payload, definition_id: addedDefinition ? definitionId : null, footprint_id: addedFootprint ? footprintId : null }
        : { ...operation.payload, component_definition_version_id: addedDefinition ? definitionId : null, footprint_definition_version_id: addedFootprint ? footprintId : null } });
      return;
    }
    if (operation.type === "replace_component_package") {
      const id = String(operation.payload.component_id);
      const before = baseBoard.components.find(item => item.id === id), after = finalBoard.components.find(item => item.id === id);
      if (before && after && lastPackages.get(id) === index && (before.definition_id !== after.definition_id || before.footprint_id !== after.footprint_id)) {
        filtered.push({ ...operation, payload: { ...operation.payload, definition_id: after.definition_id, footprint_id: after.footprint_id } });
      }
      return;
    }
    if (operation.type === "remove_board_library_entry") {
      const definitionId = operation.payload.definition_id;
      const footprintId = operation.payload.footprint_id;
      const removedExisting = [
        [definitionId, baseBoard.component_definitions, finalBoard.component_definitions],
        [footprintId, baseBoard.footprint_definitions, finalBoard.footprint_definitions],
      ].some(([id, before, after]) => typeof id === "string" && (before as Entity[]).some(entity => entity.id === id) && !(after as Entity[]).some(entity => entity.id === id));
      if (removedExisting) filtered.push(operation);
      return;
    }
    if (!item) { filtered.push(operation); return; }
    const id = item.key.slice(item.key.indexOf(":") + 1);
    const existed = item.before.some(entity => entity.id === id);
    const existsNow = item.after.some(entity => entity.id === id);
    if (!existed && !existsNow) return;
    if (!existed) {
      if (item.kind === "create" && !firstCreates.has(item.key)) { filtered.push(operation); firstCreates.add(item.key); }
      return;
    }
    if (!existsNow) {
      if (item.kind === "delete" && lastDeletes.get(item.key) === index) filtered.push(operation);
      return;
    }
    filtered.push(operation);
  });
  return inverseOperations(baseBoard, filtered);
}

/** Treat replay onto a newer revision as one edit; stale snapshots are never reused. */
export function rebasedDraftHistory(baseBoard: CanonicalBoard, finalBoard: CanonicalBoard, operations: PcbOperation[]) {
  return {
    board: baseBoard,
    operations: [] as PcbOperation[],
    forward: [...operations],
    inverse: rebasedInverse(baseBoard, finalBoard, operations),
  };
}
