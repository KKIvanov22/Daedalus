import assert from "node:assert/strict";
import test from "node:test";
import { EDITOR_LIST_PAGE_SIZE, pagedResults } from "./paged-results.ts";

test("pages a large editor list without losing or duplicating entries", () => {
  const all = Array.from({ length: EDITOR_LIST_PAGE_SIZE * 2 + 7 }, (_, index) => index);
  const pages = [0, 1, 2].map(page => pagedResults(all, page));
  assert.deepEqual(pages.flatMap(page => page.items), all);
  assert.deepEqual(pages.map(page => page.items.length), [50, 50, 7]);
  assert.deepEqual(pages.map(page => page.start), [0, 50, 100]);
  assert.equal(pages[0].pageCount, 3);
});

test("clamps stale page indexes after filtering or deletion", () => {
  assert.deepEqual(pagedResults(["only"], 100).items, ["only"]);
  assert.equal(pagedResults(["only"], 100).page, 0);
  assert.deepEqual(pagedResults([], 100), { items: [], page: 0, pageCount: 1, total: 0, start: 0 });
  assert.equal(pagedResults(["item"], Number.NaN).page, 0);
  assert.throws(() => pagedResults(["item"], 0, 0), /positive/);
});
