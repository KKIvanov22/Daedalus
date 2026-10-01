import assert from "node:assert/strict";
import test from "node:test";
import { advanceDraftGeneration, currentDraftGeneration, draftGenerationMatches } from "./draft-generation.ts";

test("clearing a draft synchronously invalidates older and legacy in-flight writes", () => {
  const values = new Map<string, string>();
  const storage = { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => { values.set(key, value); } };
  assert.equal(currentDraftGeneration(storage, "board"), null);
  assert.equal(draftGenerationMatches(undefined, null), true);
  advanceDraftGeneration(storage, "board", "generation-2");
  assert.equal(draftGenerationMatches(undefined, currentDraftGeneration(storage, "board")), false);
  assert.equal(draftGenerationMatches("generation-1", currentDraftGeneration(storage, "board")), false);
  assert.equal(draftGenerationMatches("generation-2", currentDraftGeneration(storage, "board")), true);
  assert.equal(currentDraftGeneration(storage, "other-board"), null);
});
