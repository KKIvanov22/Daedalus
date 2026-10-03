import assert from "node:assert/strict";
import test from "node:test";
import { nextEditorPanelTab } from "./editor-panel-tabs.ts";

test("editor panel tabs support arrow navigation with wrapping", () => {
  assert.equal(nextEditorPanelTab("parts", "ArrowLeft"), "board");
  assert.equal(nextEditorPanelTab("board", "ArrowRight"), "parts");
  assert.equal(nextEditorPanelTab("parts", "ArrowRight"), "connectivity");
});

test("home and end select endpoints without swallowing unrelated keys", () => {
  assert.equal(nextEditorPanelTab("connectivity", "Home"), "parts");
  assert.equal(nextEditorPanelTab("connectivity", "End"), "board");
  assert.equal(nextEditorPanelTab("connectivity", "Tab"), null);
});
