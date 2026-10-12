import assert from "node:assert/strict";
import test from "node:test";
import type {
  BoardEnvelope,
  ProjectComponentDefinitionVersion,
  ProjectFootprintDefinitionVersion,
  UserPreferences,
} from "../lib/contracts";
import { confirmedSaveMode, EDITOR_DEFAULT_WARNING, loadEditorResources, SAVE_PREFERENCE_WARNING, withSavePreferenceWarning } from "./editor-resource-loading.ts";

const board = { revision_id: "revision-1" } as BoardEnvelope;
const components = [{ name: "Resistor" }] as ProjectComponentDefinitionVersion[];
const footprints = [{ name: "R_0805" }] as ProjectFootprintDefinitionVersion[];
const preferences = { theme: "dark", save_mode: "auto", grid_nm: 250_000, route_angle: "90" } as UserPreferences;
const requests = () => ({
  board: Promise.resolve(board),
  components: Promise.resolve(components),
  footprints: Promise.resolve(footprints),
  preferences: Promise.resolve(preferences),
});

test("editor loads the canonical board and confirmed account save mode", async () => {
  assert.deepEqual(await loadEditorResources(requests()), {
    board, components, footprints, saveMode: "auto", gridNm: 250_000, routeAngle: "90", warnings: [],
  });
});

test("preference outages do not strand the board or enable unconfirmed autosave", async () => {
  const loaded = await loadEditorResources({ ...requests(), preferences: Promise.reject(new Error("offline")) });
  assert.equal(loaded.board, board);
  assert.equal(loaded.saveMode, "manual");
  assert.equal(loaded.gridNm, 100_000);
  assert.equal(loaded.routeAngle, "45");
  assert.match(loaded.warnings.join(" "), /Autosave is off/);
  assert.ok(loaded.warnings.includes(EDITOR_DEFAULT_WARNING));
  const invalid = await loadEditorResources({ ...requests(), preferences: Promise.resolve({ ...preferences, save_mode: "unexpected" } as unknown as UserPreferences) });
  assert.equal(invalid.saveMode, "manual");
  assert.match(invalid.warnings.join(" "), /Autosave is off/);
  const invalidDefaults = await loadEditorResources({ ...requests(), preferences: Promise.resolve({ ...preferences, grid_nm: 0, route_angle: "30" } as unknown as UserPreferences) });
  assert.equal(invalidDefaults.gridNm, 100_000);
  assert.equal(invalidDefaults.routeAngle, "45");
  assert.ok(invalidDefaults.warnings.includes(EDITOR_DEFAULT_WARNING));
});

test("catalog outages retain board editing while disabling unavailable library placement", async () => {
  const loaded = await loadEditorResources({ ...requests(), components: Promise.reject(new Error("offline")) });
  assert.equal(loaded.board, board);
  assert.deepEqual(loaded.components, []);
  assert.equal(loaded.saveMode, "auto");
  assert.match(loaded.warnings.join(" "), /Project library/);
});

test("board failures and any unauthorized resource still fail closed", async () => {
  const boardError = new Error("board unavailable");
  await assert.rejects(loadEditorResources({ ...requests(), board: Promise.reject(boardError) }), boardError);
  const unauthorized = Object.assign(new Error("session expired"), { status: 401 });
  await assert.rejects(loadEditorResources({ ...requests(), preferences: Promise.reject(unauthorized) }), unauthorized);
  await assert.rejects(loadEditorResources({ ...requests(), components: Promise.reject(unauthorized) }), unauthorized);
});

test("save-mode verification and warning updates preserve unrelated resource warnings", () => {
  assert.equal(confirmedSaveMode(preferences), "auto");
  assert.equal(confirmedSaveMode({ ...preferences, save_mode: "invalid" } as unknown as UserPreferences), null);
  const libraryWarning = "Project library unavailable";
  assert.deepEqual(withSavePreferenceWarning([libraryWarning], true), [libraryWarning, SAVE_PREFERENCE_WARNING]);
  assert.deepEqual(withSavePreferenceWarning([libraryWarning, SAVE_PREFERENCE_WARNING], false), [libraryWarning]);
  assert.deepEqual(withSavePreferenceWarning([libraryWarning, SAVE_PREFERENCE_WARNING], true), [libraryWarning, SAVE_PREFERENCE_WARNING]);
});
