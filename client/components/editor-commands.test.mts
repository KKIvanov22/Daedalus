import assert from "node:assert/strict";
import test from "node:test";
import { editorCommands, searchEditorCommands } from "./editor-commands.ts";

test("command IDs are unique and searchable by action and category", () => {
  assert.equal(new Set(editorCommands.map(command => command.id)).size, editorCommands.length);
  assert.deepEqual(searchEditorCommands(editorCommands, "BOard sav").map(command => command.id), ["board.save"]);
  assert.deepEqual(searchEditorCommands(editorCommands, "view 3d").map(command => command.id), ["view.toggle3D"]);
  assert.deepEqual(searchEditorCommands(editorCommands, "erase track").map(command => command.id), ["tool.erase"]);
  assert.equal(searchEditorCommands(editorCommands, " ").length, editorCommands.length);
  assert.equal(searchEditorCommands(editorCommands, "not a command").length, 0);
});
