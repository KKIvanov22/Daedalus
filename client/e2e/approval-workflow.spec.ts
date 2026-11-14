import { createHash, randomBytes, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

async function setup(page:Page) {
  const origin=new URL(test.info().project.use.baseURL as string).origin;
  const suffix=randomUUID().replaceAll("-","");
  const login={email:`approval-${suffix}@example.com`,password:randomBytes(32).toString("base64url"),cookie_consent:true};
  expect((await page.request.post("/api/auth/register",{headers:{Origin:origin},data:{...login,username:`approval_${suffix.slice(0,20)}`,display_name:"Approval gateway QA"}})).status()).toBe(201);
  const project=await page.request.post("/api/projects",{headers:{Origin:origin},data:{name:"Approval browser QA",description:"Actual authorization and post-check workflow"}});
  expect(project.status()).toBe(201);
  const projectId=(await project.json()).project.project_id;
  const created=await page.request.post(`/api/projects/${projectId}/boards`,{headers:{Origin:origin},data:{name:"Approval board",width_nm:100_000_000,height_nm:80_000_000}});
  expect(created.status()).toBe(201);
  const board=await created.json();
  await page.goto(`/projects/${projectId}/boards/${board.board_id}`);
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  return {origin,login,board};
}

async function request(page:Page,path:string,body?:unknown) {
  return page.evaluate(async ({path,body})=>{
    const result=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    return {status:result.status,text:await result.text(),etag:result.headers.get("etag"),cache:result.headers.get("cache-control")};
  },{path,body});
}

async function preview(page:Page,board:{board_id:string;revision_id:string;board:{component_definitions:{id:string}[];footprint_definitions:{id:string}[]}}) {
  const created=await request(page,`/api/assistant/boards/${board.board_id}/proposals`,{client_request_id:randomUUID(),expected_revision_id:board.revision_id,
    rationale:"Review an explicit part placement",expected_benefit:"User-selected placement; no inferred electrical compliance",risks:["SPICE and thermal analyses are not run"],
    operations:[{type:"place_component",payload:{component_id:randomUUID(),definition_id:board.board.component_definitions[0].id,footprint_id:board.board.footprint_definitions[0].id,
      reference:"R1",position:{x:30_000_001,y:40_000_003}}}]});
  expect(created.status).toBe(201);
  const receipt=JSON.parse(created.text);
  const path=`/api/assistant/proposals/${receipt.proposal_id}`;
  const response=await request(page,`${path}/artifact`);
  expect(response.status).toBe(200);
  expect(createHash("sha256").update(response.text).digest("hex")).toBe(receipt.payload_sha256);
  const artifact=JSON.parse(response.text);
  const approve={expected_revision_id:board.revision_id,payload_sha256:receipt.payload_sha256,checks_sha256:artifact.checks_sha256,acknowledge_risks:true};
  return {receipt,path,artifact,approve};
}

test("approval gateway binds an exact preview, commits once and exposes actual post-check evidence",async ({page,browser})=>{
  test.setTimeout(150_000);
  const {origin,board}=await setup(page);
  const {receipt,path,artifact,approve}=await preview(page,board);
  expect((await request(page,`${path}/approve`,{...approve,acknowledge_risks:false})).status).toBe(422);
  const issued=await request(page,`${path}/approve`,approve);
  expect(issued.status).toBe(201);
  expect(issued.cache).toBe("no-store");
  const old=JSON.parse(issued.text);
  const rotated=await request(page,`${path}/approve`,approve);
  expect(rotated.status).toBe(201);
  const grant=JSON.parse(rotated.text);
  const body={client_request_id:randomUUID(),approval_id:grant.approval_id,expected_revision_id:board.revision_id,payload_sha256:receipt.payload_sha256,approval_token:grant.approval_token};
  expect((await request(page,`${path}/commit`,{...body,approval_id:old.approval_id,approval_token:old.approval_token})).status).toBe(403);
  expect((await request(page,`${path}/commit`,{...body,approval_token:undefined})).status).toBe(403);
  expect((await request(page,`${path}/commit`,{...body,approval_token:"X".repeat(43)})).status).toBe(403);
  const invalid=await request(page,`${path}/commit`,{...body,approval_token:`${grant.approval_token} `});
  expect(invalid.status).toBe(422);
  expect(invalid.text.includes(grant.approval_token)).toBe(false);
  expect((await request(page,`${path}/commit`,{...body,expected_revision_id:randomUUID()})).status).toBe(409);
  const other=await browser.newContext({baseURL:origin});
  try {
    const foreign=await other.newPage();
    await setup(foreign);
    expect((await request(foreign,`${path}/commit`,body)).status).toBe(404);
    const responses=await Promise.all([request(page,`${path}/commit`,body),request(page,`${path}/commit`,body)]);
    expect(responses.map(item=>item.status)).toEqual([201,201]);
    const first=JSON.parse(responses[0].text),second=JSON.parse(responses[1].text);
    expect(first.transaction_id).toBe(second.transaction_id);
    expect(first.committed_revision_id).toBe(second.committed_revision_id);
    const transaction=`/api/assistant/transactions/${first.transaction_id}`;
    expect((await request(foreign,transaction)).status).toBe(404);
    expect((await request(foreign,`${transaction}/audit`)).status).toBe(404);
    await expect.poll(async()=>{
      const response=await request(page,transaction);
      expect(response.status).toBe(200);
      const result=JSON.parse(response.text);
      return result.post_checks.status==="failed"?`failed:${result.post_checks.error_code}`:result.post_checks.status;
    },{timeout:60_000,intervals:[1000,2000]}).toBe("completed");
    const meta=JSON.parse((await request(page,transaction)).text);
    const checked=await request(page,`${transaction}/post-checks`);
    expect(checked.status).toBe(200);
    expect(createHash("sha256").update(checked.text).digest("hex")).toBe(meta.post_checks.result_sha256);
    const result=JSON.parse(checked.text);
    expect(result.phase).toBe("post_commit");
    expect(result.revision_id).toBe(first.committed_revision_id);
    expect(result.report.revision).toBe(first.committed_revision);
    expect(result.engine_sha256).toBe(artifact.checks.engine_sha256);
    expect(result.not_run.map((item:{analysis:string})=>item.analysis).sort()).toEqual(["spice","thermal"]);
    const audit=await request(page,`${transaction}/audit`);
    expect(audit.status).toBe(200);
    expect(createHash("sha256").update(audit.text).digest("hex")).toBe(meta.audit_sha256);
    expect(audit.text.includes(grant.approval_token)||audit.text.includes(old.approval_token)).toBe(false);
    const recovered=await request(page,`${path}/commit`,{...body,approval_token:undefined});
    expect(recovered.status).toBe(201);
    expect(JSON.parse(recovered.text).transaction_id).toBe(first.transaction_id);
    const summary=JSON.parse((await request(page,path)).text);
    expect(summary.status).toBe("committed");
    expect(summary.transaction_id).toBe(first.transaction_id);
    await page.reload();
    await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
    const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();
    expect(current.revision_id).toBe(first.committed_revision_id);
    expect(current.board).toEqual({...artifact.preview,revision:first.committed_revision});
  } finally {await other.close();}
});

test("explicit revocation and actual logout invalidate pending approval credentials",async ({page})=>{
  test.setTimeout(90_000);
  const {origin,login,board}=await setup(page);
  const {receipt,path,approve}=await preview(page,board);
  const first=await request(page,`${path}/approve`,approve);
  expect(first.status).toBe(201);
  const grant=JSON.parse(first.text);
  const body={client_request_id:randomUUID(),approval_id:grant.approval_id,expected_revision_id:board.revision_id,payload_sha256:receipt.payload_sha256,approval_token:grant.approval_token};
  expect((await request(page,`${path}/revoke-approval`,{payload_sha256:receipt.payload_sha256})).status).toBe(200);
  expect((await request(page,`${path}/commit`,body)).status).toBe(403);
  const second=await request(page,`${path}/approve`,approve);
  expect(second.status).toBe(201);
  const pending=JSON.parse(second.text);
  expect((await page.request.post("/api/auth/logout",{headers:{Origin:origin}})).status()).toBe(204);
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:login})).status()).toBe(200);
  expect((await request(page,`${path}/commit`,{...body,approval_id:pending.approval_id,approval_token:pending.approval_token})).status).toBe(403);
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();
  expect(current.revision_id).toBe(board.revision_id);
});
