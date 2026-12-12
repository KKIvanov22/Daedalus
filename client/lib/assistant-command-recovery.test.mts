import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import {
  ASSISTANT_RECOVERY_PREFIX,
  ASSISTANT_RECOVERY_DRAFT_TTL_MS,
  ASSISTANT_RECOVERY_REQUEST_TTL_MS,
  LEGACY_ASSISTANT_UNDO_PREFIX,
  clearAllAssistantRecovery,
  clearAssistantRecoveryForBoard,
  readAssistantRecovery,
  removeAssistantRecovery,
  saveAssistantRecovery,
} from "./assistant-command-recovery.ts";

class MemoryStorage {
  #values = new Map<string, string>();
  get length() { return this.#values.size; }
  clear() { this.#values.clear(); }
  getItem(key: string) { return this.#values.get(key) ?? null; }
  key(index: number) { return [...this.#values.keys()][index] ?? null; }
  removeItem(key: string) { this.#values.delete(key); }
  setItem(key: string, value: string) { this.#values.set(key, value); }
}

test("command recovery round trips exact request bytes in owner and board scope", () => {
  const storage = new MemoryStorage() as unknown as Storage;
  const owner = randomUUID(), board = randomUUID(), otherOwner = randomUUID(), request = randomUUID();
  const input = { source_id: "public-docs", url: "https://parts.example/datasheet.pdf?lang=en", policy_sha256: "a".repeat(64) };
  saveAssistantRecovery(storage, owner, board, { kind: "document", key: "create", request_id: request, revision: 3, input }, { now: 1000 });
  assert.deepEqual(readAssistantRecovery(storage, owner, board, 1500), [{ kind: "document", key: "create", request_id: request, revision: 3, input, updated_at: 1000, expires_at: 1000 + ASSISTANT_RECOVERY_REQUEST_TTL_MS }]);
  assert.deepEqual(readAssistantRecovery(storage, otherOwner, board, 1500), []);
  assert.deepEqual(readAssistantRecovery(storage, owner, randomUUID(), 1500), []);
});

test("recovery replaces only the matching command, preserves other unresolved work and expires old requests", () => {
  const storage = new MemoryStorage() as unknown as Storage, owner = randomUUID(), board = randomUUID();
  const first = randomUUID(), second = randomUUID();
  saveAssistantRecovery(storage, owner, board, { kind: "parse", key: "doc-a", request_id: first, revision: 4, input: { pages: [1, 3, 5] } }, { now: 100 });
  saveAssistantRecovery(storage, owner, board, { kind: "analysis", key: "run", request_id: second, revision: 4, input: { scenario_id: "scenario-a", run: { analysis: { kind: "dc" } } } }, { now: 200 });
  const replaced = saveAssistantRecovery(storage, owner, board, { kind: "parse", key: "doc-a", request_id: first, revision: 4, input: { pages: null } }, { now: 300 });
  assert.equal(replaced.length, 2);
  assert.deepEqual(replaced.find(row => row.kind === "parse")?.input, { pages: null });
  assert.deepEqual(readAssistantRecovery(storage, owner, board, 300).map(row => row.kind), ["analysis", "parse"]);
  assert.deepEqual(readAssistantRecovery(storage, owner, board, 200 + ASSISTANT_RECOVERY_REQUEST_TTL_MS + 1).map(row => row.kind), ["parse"]);
  assert.deepEqual(readAssistantRecovery(storage, owner, board, 300 + ASSISTANT_RECOVERY_REQUEST_TTL_MS + 1), []);
  assert.deepEqual(removeAssistantRecovery(storage, owner, board, "analysis", "run"), []);
});

test("draft retention follows an absent request identity while submitted requests expire sooner", () => {
  const storage = new MemoryStorage() as unknown as Storage, owner = randomUUID(), board = randomUUID(), now = 1000;
  const draft = saveAssistantRecovery(storage, owner, board, { kind: "proposal_command", key: "undo-draft", request_id: null, revision: 3, input: { rationale: "Restore the reviewed preimage" } }, { now })[0];
  const request = saveAssistantRecovery(storage, owner, board, { kind: "proposal_command", key: "undo-request", request_id: randomUUID(), revision: 3, input: { rationale: "Restore the reviewed preimage" } }, { now })[1];
  assert.equal(draft.expires_at, now + ASSISTANT_RECOVERY_DRAFT_TTL_MS);
  assert.equal(request.expires_at, now + ASSISTANT_RECOVERY_REQUEST_TTL_MS);
  assert.deepEqual(readAssistantRecovery(storage, owner, board, now + ASSISTANT_RECOVERY_REQUEST_TTL_MS + 1).map(row => row.key), ["undo-draft"]);
});

test("recovery refuses credentials, malformed envelopes, oversized data and invalid identities", () => {
  const storage = new MemoryStorage() as unknown as Storage, owner = randomUUID(), board = randomUUID();
  assert.throws(() => saveAssistantRecovery(storage, owner, board, { kind: "proposal_command", key: "edit", request_id: randomUUID(), revision: 1, input: { approval_token: "must not persist" } }));
  assert.throws(() => saveAssistantRecovery(storage, owner, board, { kind: "analysis", key: "run", request_id: null, revision: 0, input: {} }));
  const raw = `${ASSISTANT_RECOVERY_PREFIX}${owner}:${board}`;
  storage.setItem(raw, "not-json");
  assert.throws(() => readAssistantRecovery(storage, owner, board));
  storage.setItem(raw, JSON.stringify({ schema: "assistant_command_recovery/1", owner_id: randomUUID(), board_id: board, records: [] }));
  assert.throws(() => readAssistantRecovery(storage, owner, board));
});

test("board and identity cleanup remove only the intended assistant recovery records", () => {
  const storage = new MemoryStorage() as unknown as Storage, firstOwner = randomUUID(), secondOwner = randomUUID(), board = randomUUID(), otherBoard = randomUUID();
  saveAssistantRecovery(storage, firstOwner, board, { kind: "scenario", key: "draft", request_id: null, revision: 1, input: { name: "Private draft" } }, { now: 10 });
  saveAssistantRecovery(storage, secondOwner, board, { kind: "spice_scenario", key: "draft", request_id: null, revision: 1, input: { name: "Other owner" } }, { now: 10 });
  saveAssistantRecovery(storage, firstOwner, otherBoard, { kind: "scenario", key: "draft", request_id: null, revision: 1, input: { name: "Other board" } }, { now: 10 });
  storage.setItem(`${LEGACY_ASSISTANT_UNDO_PREFIX}${firstOwner}:${board}`, JSON.stringify({ source: "prior-client" }));
  clearAssistantRecoveryForBoard(storage, board);
  assert.equal(readAssistantRecovery(storage, firstOwner, otherBoard, 20).length, 1);
  assert.equal(storage.getItem(`${LEGACY_ASSISTANT_UNDO_PREFIX}${firstOwner}:${board}`), null);
  saveAssistantRecovery(storage, firstOwner, board, { kind: "scenario", key: "draft", request_id: null, revision: 1, input: {} }, { now: 30 });
  storage.setItem(`${LEGACY_ASSISTANT_UNDO_PREFIX}${firstOwner}:${board}`, JSON.stringify({ source: "prior-client" }));
  clearAllAssistantRecovery(storage);
  assert.equal(readAssistantRecovery(storage, firstOwner, board, 40).length, 0);
  assert.equal(readAssistantRecovery(storage, firstOwner, otherBoard, 40).length, 0);
  assert.equal(storage.getItem(`${LEGACY_ASSISTANT_UNDO_PREFIX}${firstOwner}:${board}`), null);
});
