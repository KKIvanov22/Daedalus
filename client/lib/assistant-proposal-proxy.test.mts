import assert from "node:assert/strict";
import test from "node:test";
import { assistantArtifact, assistantProxyPath, assistantRequestBodyLimit } from "./assistant-proxy-path.ts";

test("proposal gateway admits only bounded preview lifecycle routes", () => {
  const id = "12345678-1234-1234-1234-123456789012";
  const query = new URLSearchParams("limit=2&before=" + id + "&owner_user_id=foreign");
  assert.equal(assistantProxyPath(["boards",id,"proposals"],"GET",query), `/assistant/boards/${id}/proposals?before=${id}&limit=2`);
  for (const [path, method] of [
    [["boards",id,"proposals"],"POST"], [["proposals",id],"GET"],
    [["proposals",id,"artifact"],"GET"], [["proposals",id,"dismiss"],"POST"],
    [["proposals",id,"changes"],"GET"], [["proposals",id,"changes","0"],"GET"],
  ] as const) assert.ok(assistantProxyPath([...path],method,new URLSearchParams()));
  for (const path of [["proposals"],["proposals",id,"approve"],["proposals",id,"commit"],["proposals",id,"undo"],["proposals","../unsafe","artifact"]]) {
    for (const method of ["GET","POST"]) assert.equal(assistantProxyPath(path,method,new URLSearchParams()),null);
  }
  assert.equal(assistantProxyPath(["proposals",id],"POST",new URLSearchParams()),null);
  assert.equal(assistantProxyPath(["proposals",id,"dismiss"],"GET",new URLSearchParams()),null);
  assert.equal(assistantRequestBodyLimit(["boards",id,"proposals"]),128*1024);
  assert.deepEqual(assistantArtifact(["proposals",id,"artifact"]),{contentType:"application/json",filename:`edit-proposal-${id}.json`});
});
