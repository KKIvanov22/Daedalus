import assert from "node:assert/strict";
import test from "node:test";
import { nextEditorPanelTab } from "./editor-panel-tabs.ts";

test("editor panel tabs support arrow navigation with wrapping", () => {
  assert.equal(nextEditorPanelTab("parts", "ArrowLeft"), "assistant");
  assert.equal(nextEditorPanelTab("assistant", "ArrowRight"), "parts");
  assert.equal(nextEditorPanelTab("board", "ArrowRight"), "assistant");
  assert.equal(nextEditorPanelTab("parts", "ArrowRight"), "connectivity");
});

test("home and end select endpoints without swallowing unrelated keys", () => {
  assert.equal(nextEditorPanelTab("connectivity", "Home"), "parts");
  assert.equal(nextEditorPanelTab("connectivity", "End"), "assistant");
  assert.equal(nextEditorPanelTab("connectivity", "Tab"), null);
});
