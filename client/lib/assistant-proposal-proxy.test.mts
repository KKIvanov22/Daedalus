import assert from "node:assert/strict";
import test from "node:test";
import { assistantArtifact, assistantProxyPath, assistantRequestBodyLimit } from "./assistant-proxy-path.ts";

test("proposal gateway admits only bounded preview lifecycle routes", () => {
  const id = "12345678-1234-1234-1234-123456789012";
  const query = new URLSearchParams("limit=2&before=" + id + "&owner_user_id=foreign");
  assert.equal(assistantProxyPath(["boards",id,"proposals"],"GET",query), `/assistant/boards/${id}/proposals?before=${id}&limit=2`);
  for (const [path, method] of [
    [["boards",id,"proposals"],"POST"], [["proposals",id],"GET"],
    [["boards",id,"transactions"],"GET"],
    [["proposals",id,"artifact"],"GET"], [["proposals",id,"dismiss"],"POST"],
    [["proposals",id,"spice"],"GET"], [["proposals",id,"spice"],"POST"], [["proposals",id,"spice",id,"cancel"],"POST"],
    [["proposals",id,"base"],"GET"],
    [["proposals",id,"changes"],"GET"], [["proposals",id,"changes","0"],"GET"],
    [["proposals",id,"approve"],"POST"], [["proposals",id,"commit"],"POST"], [["proposals",id,"revoke-approval"],"POST"],
    [["transactions",id,"undo-proposals"],"POST"], [["transactions",id],"GET"], [["transactions",id,"audit"],"GET"], [["transactions",id,"post-checks"],"GET"], [["transactions",id,"spice"],"GET"],
  ] as const) assert.ok(assistantProxyPath([...path],method,new URLSearchParams()));
  for (const path of [["proposals"],["proposals",id,"undo"],["proposals","../unsafe","artifact"],["transactions",id,"commit"],["transactions",id,"undo"]]) {
    for (const method of ["GET","POST"]) assert.equal(assistantProxyPath(path,method,new URLSearchParams()),null);
  }
  assert.equal(assistantProxyPath(["transactions",id,"undo-proposals"],"GET",new URLSearchParams()),null);
  assert.equal(assistantRequestBodyLimit(["transactions",id,"undo-proposals"]),128*1024);
  assert.equal(assistantProxyPath(["proposals",id],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"dismiss"],"GET",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"base"],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"spice"],"DELETE",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"spice",id,"cancel"],"GET",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["transactions",id,"spice"],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"spice","../cancel"],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["boards",id,"transactions"],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["boards",id,"transactions"],"GET",query),`/assistant/boards/${id}/transactions?before=${id}&limit=2`);
  assert.equal(assistantRequestBodyLimit(["boards",id,"proposals"]),128*1024);
  assert.deepEqual(assistantArtifact(["proposals",id,"artifact"]),{contentType:"application/json",filename:`edit-proposal-${id}.json`});
  assert.deepEqual(assistantArtifact(["proposals",id,"base"]),{contentType:"application/json",filename:`edit-base-${id}.json`});
  assert.deepEqual(assistantArtifact(["transactions",id,"post-checks"]),{contentType:"application/json",filename:`edit-post-checks-${id}.json`});
});
