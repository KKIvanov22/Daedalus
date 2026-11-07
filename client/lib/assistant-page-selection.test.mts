import assert from "node:assert/strict";
import test from "node:test";
import { pageSelection } from "./assistant-page-selection.ts";
import { assistantProxyPath } from "./assistant-proxy-path.ts";

test("page selection bounds expansion, preserves exact IDs and rejects overlaps", () => {
  const limits = { document_pages: 10000, selected_pages: 5 };
  assert.deepEqual(pageSelection("5, 1, 3-4", limits), [1, 3, 4, 5]);
  for (const invalid of ["", "0", "10001", "1-10000", "3-1", "1,1", "1-3,2", "1,,3", "true", "1.5", "1e2", "-1", "NaN", "1,".repeat(3000)]) assert.throws(() => pageSelection(invalid, limits));
  assert.throws(() => pageSelection("1", { ...limits, selected_pages: 0 }));
});

test("parse gateway is closed to arbitrary paths and unsupported methods", () => {
  const id = "12345678-1234-1234-1234-123456789012";
  for (const method of ["GET", "POST"]) assert.equal(assistantProxyPath(["documents", id, "parses"], method, new URLSearchParams()), `/assistant/documents/${id}/parses`);
  for (const suffix of [[], ["events"], ["pages"], ["pages", "1"], ["pages", "10000"]]) assert.ok(assistantProxyPath(["document-parses", id, ...suffix], "GET", new URLSearchParams()));
  for (const bad of ["0", "-1", "10001", "../1", "01", "1.2"]) assert.equal(assistantProxyPath(["document-parses", id, "pages", bad], "GET", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["document-parses", id, "cancel"], "POST", new URLSearchParams()), `/assistant/document-parses/${id}/cancel`);
  assert.equal(assistantProxyPath(["document-parses", id, "pages"], "POST", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["document-parses", id, "pages", "1"], "GET", new URLSearchParams("offset=8&limit=16&key=private")), `/assistant/document-parses/${id}/pages/1?limit=16&offset=8`);
});
