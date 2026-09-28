import assert from "node:assert/strict";
import test from "node:test";
import { chooseDraftTabIdentity } from "./draft-tab-identity.ts";

const original = "11111111-1111-4111-8111-111111111111";
const forked = "22222222-2222-4222-8222-222222222222";

test("an existing tab keeps its leased key across editor reloads", async () => {
  let stored = "";
  const result = await chooseDraftTabIdentity(original, async id => { assert.equal(id, original); return () => {}; }, () => forked, id => { stored = id; });
  assert.deepEqual(result, { id: original, copiedFrom: undefined });
  assert.equal(stored, original);
});

test("a duplicated tab forks before editing and remembers the source draft", async () => {
  let stored = "";
  const claims: string[] = [];
  const result = await chooseDraftTabIdentity(original, async id => { claims.push(id); return id === original ? null : () => {}; }, () => forked, id => { stored = id; });
  assert.deepEqual(claims, [original, forked]);
  assert.deepEqual(result, { id: forked, copiedFrom: original });
  assert.equal(stored, forked);
});

test("new tabs do not reuse an existing ID and invalid stored IDs are ignored", async () => {
  const result = await chooseDraftTabIdentity("unsafe:stale", async id => { assert.equal(id, forked); return () => {}; }, () => forked, () => {});
  assert.deepEqual(result, { id: forked, copiedFrom: undefined });
});

test("storage errors release the acquired lease before failing", async () => {
  let released = false;
  await assert.rejects(chooseDraftTabIdentity(original, async () => () => { released = true; }, () => forked, () => { throw new Error("Storage unavailable"); }), /Storage unavailable/);
  assert.equal(released, true);
});
