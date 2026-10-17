import type { CanonicalBoard, PcbOperation } from "../lib/contracts";

const idFields = ["component_id", "net_id", "terminal_id", "track_id", "via_id", "zone_id", "graphic_id", "net_class_id", "definition_id", "footprint_id"] as const;

function entities(board: CanonicalBoard): Map<string, unknown> {
  const result = new Map<string, unknown>();
  const collections = [board.components, board.nets, board.terminals, board.traces, board.vias, board.zones ?? [], board.graphics ?? [], board.net_classes ?? [], board.component_definitions, board.footprint_definitions];
  for (const collection of collections) for (const entity of collection) result.set(entity.id, entity);
  result.set("board:outline", { outline: board.outline, cutouts: board.cutouts ?? [] });
  return result;
}

export function overlappingDraftChanges(base: CanonicalBoard | null, latest: CanonicalBoard, operations: PcbOperation[]): string[] {
  if (!base) return ["unknown base revision"];
  const previous = entities(base), current = entities(latest);
  const modified = new Set<string>();
  for (const id of new Set([...previous.keys(), ...current.keys()])) {
    if (JSON.stringify(previous.get(id)) !== JSON.stringify(current.get(id))) modified.add(id);
  }
  const touched = new Set<string>();
  for (const operation of operations) {
    for (const field of idFields) {
      const value = operation.payload[field];
      if (typeof value === "string") touched.add(value);
    }
    if (operation.type === "edit_board_outline") touched.add("board:outline");
    if (operation.type === "replace_component_package") {
      for (const id of Object.keys(operation.payload.terminal_map as Record<string, string> ?? {})) touched.add(id);
      for (const field of ["source_definition_id", "source_footprint_id"]) {
        const value = operation.payload[field];
        if (typeof value === "string") touched.add(value);
      }
    }
    if (operation.type === "add_catalog_library_entry") {
      for (const field of ["component_definition_version_id", "footprint_definition_version_id"]) {
        const value = operation.payload[field];
        if (typeof value === "string") touched.add(value);
      }
    }
  }
  return [...touched].filter(id => modified.has(id));
}
