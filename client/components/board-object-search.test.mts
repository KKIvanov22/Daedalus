import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard } from "../lib/contracts";
import { searchBoardObjects } from "./board-object-search.ts";

const board = {
  nets: [{ id: "signal", name: "QA_SIGNAL" }],
  layers: [{ id: "front", name: "F.Cu" }],
  traces: Array.from({ length: 100 }, (_, index) => ({ id: index === 0 ? "track-1-12-in-id" : `track-${index + 1}`, net_id: "signal", layer_id: "front" })),
  vias: [{ id: "via-1", net_id: "signal" }],
  graphics: [{ id: "graphic-1", layer_id: "front" }],
  zones: [{ id: "zone-1", net_id: "signal", layer_ids: ["front"] }],
} as CanonicalBoard;

test("object finder searches type, number, net, layer, and stable ID", () => {
  assert.deepEqual(searchBoardObjects(board, "track 12").map(item => item.id), ["track-12"]);
  assert.deepEqual(searchBoardObjects(board, "via qa_signal").map(item => item.id), ["via-1"]);
  assert.deepEqual(searchBoardObjects(board, "graphic f.cu").map(item => item.id), ["graphic-1"]);
  assert.deepEqual(searchBoardObjects(board, "zone qa_signal").map(item => item.id), ["zone-1"]);
  assert.equal(searchBoardObjects(board, "track-7")[0]?.id, "track-7");
});

test("object finder renders no list until queried and caps results", () => {
  assert.deepEqual(searchBoardObjects(board, ""), []);
  assert.equal(searchBoardObjects(board, "track").length, 20);
  assert.equal(searchBoardObjects(board, "track", 3).length, 3);
});
