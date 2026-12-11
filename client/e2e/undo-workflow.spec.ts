import { createHash, randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import { setup, request, preview } from "./support/assistant-edit";

test("approved undo restores exact saved content in a new revision and rejects stale authority",async ({page,browser})=>{
  test.setTimeout(180_000);
  const {origin,board}=await setup(page);
  const forward=await preview(page,board);
  const grant=JSON.parse((await request(page,`${forward.path}/approve`,forward.approve)).text);
  const saved=await request(page,`${forward.path}/commit`,{client_request_id:randomUUID(),approval_id:grant.approval_id,
    expected_revision_id:board.revision_id,payload_sha256:forward.receipt.payload_sha256,approval_token:grant.approval_token});
  expect(saved.status).toBe(201);
  const source=JSON.parse(saved.text);
  const undoRequest={client_request_id:randomUUID(),expected_revision_id:source.committed_revision_id,inverse_sha256:source.inverse_sha256,
    rationale:"Undo this exact assistant placement",expected_benefit:"Restore the inspected source content",risks:["SPICE and thermal have not been run"]};
  const undoPath=`/api/assistant/transactions/${source.transaction_id}/undo-proposals`;
  expect((await request(page,undoPath,{...undoRequest,inverse_sha256:"0".repeat(64)})).status).toBe(409);
  const other=await browser.newContext({baseURL:origin});
  try {
    const foreign=await other.newPage();await setup(foreign);
    expect((await request(foreign,undoPath,undoRequest)).status).toBe(404);
    const admitted=await request(page,undoPath,undoRequest);
    expect(admitted.status).toBe(201);
    const receipt=JSON.parse(admitted.text);
    expect(receipt.transaction_kind).toBe("undo");
    expect(receipt.source_transaction_id).toBe(source.transaction_id);
    const proposal=`/api/assistant/proposals/${receipt.proposal_id}`;
    const body=await request(page,`${proposal}/artifact`);
    expect(body.status).toBe(200);
    expect(createHash("sha256").update(body.text).digest("hex")).toBe(receipt.payload_sha256);
    const artifact=JSON.parse(body.text);
    expect(artifact.preview).toEqual({...board.board,revision:source.committed_revision});
    expect(artifact.prepared_operations[0].type).toBe("apply_inverse");
    expect(artifact.source_inverse_sha256).toBe(source.inverse_sha256);
    expect((await request(page,`${proposal}/changes?limit=1`)).status).toBe(200);
    expect((await request(page,`${proposal}/changes/0`)).status).toBe(200);
    const issued=await request(page,`${proposal}/approve`,{client_request_id:randomUUID(),expected_revision_id:source.committed_revision_id,
      payload_sha256:receipt.payload_sha256,checks_sha256:artifact.checks_sha256,acknowledge_risks:true});
    expect(issued.status).toBe(201);
    const approval=JSON.parse(issued.text);
    const commit={client_request_id:randomUUID(),approval_id:approval.approval_id,expected_revision_id:source.committed_revision_id,
      payload_sha256:receipt.payload_sha256,approval_token:approval.approval_token};
    expect((await request(page,`${proposal}/commit`,{...commit,approval_token:undefined})).status).toBe(403);
    const results=await Promise.all([request(page,`${proposal}/commit`,commit),request(page,`${proposal}/commit`,commit)]);
    expect(results.map(item=>item.status)).toEqual([201,201]);
    const reversed=JSON.parse(results[0].text);
    expect(JSON.parse(results[1].text).transaction_id).toBe(reversed.transaction_id);
    expect(reversed.source_transaction_id).toBe(source.transaction_id);
    expect(reversed.transaction_kind).toBe("undo");
    expect(reversed.committed_revision).toBe(3);
    const tx=`/api/assistant/transactions/${reversed.transaction_id}`;
    await expect.poll(async()=>JSON.parse((await request(page,tx)).text).post_checks.status,{timeout:60_000,intervals:[1000,2000]}).toBe("completed");
    const checks=await request(page,`${tx}/post-checks`);
    expect(checks.status).toBe(200);
    expect(JSON.parse(checks.text).revision_id).toBe(reversed.committed_revision_id);
    const audit=await request(page,`${tx}/audit`);
    expect(audit.status).toBe(200);
    expect(JSON.parse(audit.text).source_transaction_id).toBe(source.transaction_id);
    expect(audit.text.includes(approval.approval_token)).toBe(false);
    const retry=await request(page,undoPath,undoRequest);
    expect(retry.status).toBe(201);
    expect(JSON.parse(retry.text).proposal_id).toBe(receipt.proposal_id);
    expect((await request(page,undoPath,{...undoRequest,client_request_id:randomUUID()})).status).toBe(409);
    const pending=await request(page,`${tx}/undo-proposals`,{...undoRequest,client_request_id:randomUUID(),expected_revision_id:reversed.committed_revision_id,inverse_sha256:reversed.inverse_sha256});
    expect(pending.status).toBe(201);
    const next=JSON.parse(pending.text),nextPath=`/api/assistant/proposals/${next.proposal_id}`;
    const nextArtifact=JSON.parse((await request(page,`${nextPath}/artifact`)).text);
    const nextGrant=JSON.parse((await request(page,`${nextPath}/approve`,{client_request_id:randomUUID(),expected_revision_id:reversed.committed_revision_id,payload_sha256:next.payload_sha256,
      checks_sha256:nextArtifact.checks_sha256,acknowledge_risks:true})).text);
    const advanced=await page.request.post(`/api/boards/${board.board_id}/commits`,{headers:{Origin:origin},data:{base_revision_id:reversed.committed_revision_id,
      client_commit_id:randomUUID(),operations:[{operation_id:randomUUID(),operation_version:1,type:"set_rule",payload:{rule:"min_clearance_nm",value_nm:123_457}}]}});
    expect(advanced.status()).toBe(201);
    expect((await request(page,`${nextPath}/commit`,{client_request_id:randomUUID(),approval_id:nextGrant.approval_id,expected_revision_id:reversed.committed_revision_id,
      payload_sha256:next.payload_sha256,approval_token:nextGrant.approval_token})).status).toBe(409);
    const recovered=await request(page,`${proposal}/commit`,{...commit,approval_token:undefined});
    expect(recovered.status).toBe(201);
    expect(JSON.parse(recovered.text).transaction_id).toBe(reversed.transaction_id);
    expect(JSON.parse(recovered.text).is_current).toBe(false);
    await page.reload();
    await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
    const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();
    expect(current.board).toEqual({...board.board,revision:4,constraints:{...board.board.constraints,min_clearance_nm:123_457}});
  } finally {await other.close();}
});
