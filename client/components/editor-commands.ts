export const editorCommands = [
  { id: "tool.select", label: "Select objects", group: "Tools", shortcut: "" },
  { id: "tool.place", label: "Place component", group: "Tools", shortcut: "" },
  { id: "tool.route", label: "Route copper", group: "Tools", shortcut: "" },
  { id: "tool.erase", label: "Erase track, via, or graphic", group: "Tools", shortcut: "E" },
  { id: "tool.via", label: "Place via", group: "Tools", shortcut: "" },
  { id: "tool.zone", label: "Draw or edit copper zone", group: "Tools", shortcut: "" },
  { id: "tool.outline", label: "Edit outline", group: "Tools", shortcut: "" },
  { id: "tool.measure", label: "Measure distance", group: "Tools", shortcut: "" },
  { id: "board.save", label: "Save board revision", group: "Board", shortcut: "" },
  { id: "board.validate", label: "Validate board", group: "Board", shortcut: "" },
  { id: "history.undo", label: "Undo edit", group: "History", shortcut: "" },
  { id: "history.redo", label: "Redo edit", group: "History", shortcut: "" },
  { id: "view.toggle3D", label: "Toggle 2D / 3D view", group: "View", shortcut: "3" },
  { id: "view.fit", label: "Fit board in view", group: "View", shortcut: "" },
  { id: "view.zoomIn", label: "Zoom in", group: "View", shortcut: "" },
  { id: "view.zoomOut", label: "Zoom out", group: "View", shortcut: "" },
] as const;

export type EditorCommandId = (typeof editorCommands)[number]["id"];
export type BoundEditorCommand = (typeof editorCommands)[number] & { enabled: boolean; run: () => void };

export function searchEditorCommands<T extends { label: string; group: string; id: string }>(commands: readonly T[], query: string): T[] {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return commands.filter(command => terms.every(term => `${command.label} ${command.group} ${command.id}`.toLocaleLowerCase().includes(term)));
}
