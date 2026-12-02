import assert from "node:assert/strict";
import test from "node:test";
import { assistantArtifact, assistantProxyPath, assistantRequestBodyLimit } from "./assistant-proxy-path.ts";

test("catalog gateway exposes only owned catalog command and read shapes", () => {
  const id = "12345678-1234-1234-1234-123456789012";
  const search = new URLSearchParams("state=withdrawn&limit=2&owner_user_id=foreign");
  assert.equal(assistantProxyPath(["boards", id, "catalog"], "GET", search), `/assistant/boards/${id}/catalog?limit=2&state=withdrawn`);
  const exact=new URLSearchParams({mpn:"Part+%_é",owner_user_id:"foreign"});
  assert.equal(assistantProxyPath(["boards",id,"catalog"],"GET",exact),`/assistant/boards/${id}/catalog?mpn=Part%2B%25_%C3%A9`);
  assert.equal(assistantProxyPath(["catalog","parts",id],"GET",exact),`/assistant/catalog/parts/${id}`);
  assert.ok(assistantProxyPath(["boards", id, "catalog", "reviews"], "POST", new URLSearchParams()));
  assert.ok(assistantProxyPath(["boards", id, "catalog", "reviews", "check"], "POST", new URLSearchParams()));
  assert.ok(assistantProxyPath(["boards", id, "catalog", "lookup"], "POST", new URLSearchParams()));
  assert.equal(assistantProxyPath(["boards", id, "catalog", "lookup"], "GET", new URLSearchParams()), null);
  assert.ok(assistantProxyPath(["boards", id, "catalog", "search"], "POST", new URLSearchParams()));
  assert.equal(assistantProxyPath(["boards", id, "catalog", "search"], "GET", new URLSearchParams()), null);
  assert.ok(assistantProxyPath(["boards", id, "catalog", "compare"], "POST", new URLSearchParams()));
  assert.equal(assistantProxyPath(["boards", id, "catalog", "compare"], "GET", new URLSearchParams()), null);
  assert.ok(assistantProxyPath(["boards", id, "catalog", "optimize"], "POST", new URLSearchParams()));
  assert.equal(assistantProxyPath(["boards", id, "catalog", "optimize"], "GET", new URLSearchParams()), null);
  for(const suffix of [[],[id]])assert.ok(assistantProxyPath(["boards",id,"catalog","submissions",...suffix],"GET",new URLSearchParams()));
  assert.ok(assistantProxyPath(["boards",id,"catalog","submissions"],"POST",new URLSearchParams()));
  for(const action of ["execute","dismiss"]){
    assert.ok(assistantProxyPath(["boards",id,"catalog","submissions",id,action],"POST",new URLSearchParams()));
    assert.equal(assistantProxyPath(["boards",id,"catalog","submissions",id,action],"GET",new URLSearchParams()),null);
  }
  assert.equal(assistantProxyPath(["boards",id,"catalog","submissions",id],"POST",new URLSearchParams()),null);
  assert.ok(assistantProxyPath(["boards", id, "catalog", "review-options"], "GET", new URLSearchParams()));
  assert.equal(assistantProxyPath(["boards", id, "catalog", "reviews", "check"], "GET", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["boards", id, "catalog", "review-options"], "POST", new URLSearchParams()), null);
  for (const suffix of [[], ["revisions"], ["revisions", id], ["revisions", id, "artifact"]]) assert.ok(assistantProxyPath(["catalog", "parts", id, ...suffix], "GET", new URLSearchParams()));
  assert.ok(assistantProxyPath(["catalog", "parts", id, "withdraw"], "POST", new URLSearchParams()));
  for (const path of [["catalog"], ["catalog", "parts"], ["catalog", "parts", id, "delete"], ["catalog", "parts", id, "revisions", id, "sources"], ["boards", id, "catalog", "arbitrary"]]) for (const method of ["GET", "POST"]) assert.equal(assistantProxyPath(path, method, new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["catalog", "parts", id], "POST", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["catalog", "parts", id, "withdraw"], "GET", new URLSearchParams()), null);
});

test("pinned catalog artifacts stream exact JSON with a UUID-only filename", () => {
  const part = "12345678-1234-1234-1234-123456789012", revision = "87654321-4321-4321-4321-210987654321";
  assert.deepEqual(assistantArtifact(["catalog", "parts", part, "revisions", revision, "artifact"]), { contentType: "application/json", filename: `component-spec-${revision}.json` });
  assert.equal(assistantArtifact(["catalog", "parts", part, "revisions", "../unsafe", "artifact"]), null);
  assert.equal(assistantArtifact(["catalog", "parts", part, "revisions", revision]), null);
  assert.equal(assistantRequestBodyLimit(["boards", part, "catalog", "reviews"]), 128*1024);
});
