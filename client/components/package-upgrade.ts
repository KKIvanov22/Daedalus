import type { CanonicalBoard, PackageLibrary, PcbOperation } from "../lib/contracts";

export type UpgradePackage = PackageLibrary["packages"][number];
const semanticName = (name: string) => name.toUpperCase().replace(/^GPIO/, "GP").replace(/_ADC\d+$/, "").split("/")[0].replace(/[^A-Z0-9]/g, "").replace(/^RST$/, "RESET").replace(/^33V$/, "3V3");

export function targetPadLabel(target: UpgradePackage, padId: string) {
  const pad = target.footprint_definition.pads?.find(item => item.id === padId);
  const pin = target.component_definition.pins?.find(item => item.number === (pad?.terminal_number ?? pad?.number));
  return pad ? `${pad.number}: ${pin?.name || pin?.number || "Unnamed"} (${(pad.local_position.x / 1e6).toFixed(2)}, ${(pad.local_position.y / 1e6).toFixed(2)} mm)` : "Choose a pad";
}

/** Only unique semantic matches are suggested; duplicate grounds/reset pins require review. */
export function suggestPackageMapping(board: CanonicalBoard, componentId: string, target: UpgradePackage) {
  const component = board.components.find(item => item.id === componentId);
  const source = board.component_definitions.find(item => item.id === component?.definition_id);
  const pads = target.footprint_definition.pads?.filter(item => item.plated !== false) ?? [];
  const mapping: Record<string, string> = {}, used = new Set<string>();
  for (const terminal of board.terminals.filter(item => item.component_id === componentId)) {
    const pin = source?.pins?.find(item => item.id === terminal.pin_id);
    const name = semanticName(pin?.name || pin?.number || "");
    const matches = pads.filter(pad => {
      const targetPin = target.component_definition.pins?.find(item => item.number === (pad.terminal_number ?? pad.number));
      return name && targetPin && semanticName(targetPin.name || targetPin.number) === name;
    });
    mapping[terminal.id] = matches.length === 1 && !used.has(matches[0].id) ? matches[0].id : "";
    if (mapping[terminal.id]) used.add(mapping[terminal.id]);
  }
  return mapping;
}

export function packageReplacementOperations(board: CanonicalBoard, componentId: string, target: UpgradePackage, mapping: Record<string, string>, newId: () => string = () => crypto.randomUUID()): PcbOperation[] {
  const component = board.components.find(item => item.id === componentId);
  if (!component || component.locked) throw new Error("Select an unlocked component.");
  const terminals = board.terminals.filter(item => item.component_id === componentId);
  const pads = target.footprint_definition.pads?.filter(item => item.plated !== false) ?? [];
  const values = Object.values(mapping);
  if (Object.keys(mapping).length !== terminals.length || pads.length !== terminals.length || terminals.some(item => !mapping[item.id]) || new Set(values).size !== pads.length || pads.some(pad => !values.includes(pad.id))) throw new Error("Map every terminal to a distinct target pad before previewing.");
  const make = (type: PcbOperation["type"], payload: Record<string, unknown>): PcbOperation => ({ operation_id: newId(), operation_version: 1, type, payload });
  return [make("add_builtin_library_entry", { generic_type: target.component_definition.generic_type, definition_id: target.component_definition.id, footprint_id: target.footprint_definition.id }),
    make("replace_component_package", { component_id: component.id, source_definition_id: component.definition_id, source_footprint_id: component.footprint_id,
      definition_id: target.component_definition.id, footprint_id: target.footprint_definition.id, terminal_map: mapping })];
}
