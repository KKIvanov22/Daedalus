import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts";
import { rebasedDraftHistory } from "./rebased-history.ts";

test("a rebased draft can be undone to the newer canonical revision as one step", () => {
  const latest = {
    components: [], terminals: [], traces: [], vias: [],
    nets: [{ id: "other-net", name: "Other tab", terminal_ids: [] }],
  } as unknown as CanonicalBoard;
  const localEdit = { operation_id: "edit-1", operation_version: 1, type: "create_net", payload: { net_id: "local-net", name: "Local" } } as PcbOperation;
  const history = rebasedDraftHistory(latest, [localEdit]);
  assert.equal(history.board, latest);
  assert.deepEqual(history.operations, []);
  assert.deepEqual(history.forward, [localEdit]);
  assert.deepEqual(history.inverse?.map(operation => ({ type: operation.type, payload: operation.payload })), [
    { type: "delete_net", payload: { net_id: "local-net" } },
  ]);
});
