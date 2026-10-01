import assert from "node:assert/strict";
import test from "node:test";
import { notifyPreferencesChanged, PREFERENCES_INVALIDATION_KEY } from "./preferences-invalidation.ts";

test("preference change notification carries only a fresh nonce, never account settings", () => {
  const writes: Array<[string, string]> = [];
  const storage = { setItem: (key: string, value: string) => { writes.push([key, value]); } };
  notifyPreferencesChanged(storage, "nonce-1");
  notifyPreferencesChanged(storage, "nonce-2");
  assert.deepEqual(writes, [
    [PREFERENCES_INVALIDATION_KEY, "nonce-1"],
    [PREFERENCES_INVALIDATION_KEY, "nonce-2"],
  ]);
});
