export const editorPanelTabs = ["parts", "connectivity", "board", "assistant"] as const;
export type EditorPanelTab = (typeof editorPanelTabs)[number];

export function nextEditorPanelTab(current: EditorPanelTab, key: string): EditorPanelTab | null {
  const index = editorPanelTabs.indexOf(current);
  if (key === "Home") return editorPanelTabs[0];
  if (key === "End") return editorPanelTabs[editorPanelTabs.length - 1];
  if (key === "ArrowRight") return editorPanelTabs[(index + 1) % editorPanelTabs.length];
  if (key === "ArrowLeft") return editorPanelTabs[(index + editorPanelTabs.length - 1) % editorPanelTabs.length];
  return null;
}
