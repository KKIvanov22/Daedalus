import { createHash, randomBytes, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

async function setup(page:Page) {
  const origin=new URL(test.info().project.use.baseURL as string).origin;
  const suffix=randomUUID().replaceAll("-", "");
  const login={email:`proposal-${suffix}@example.com`,password:randomBytes(32).toString("base64url"),cookie_consent:true};
  expect((await page.request.post("/api/auth/register",{headers:{Origin:origin},data:{...login,username:`proposal_${suffix.slice(0,20)}`,display_name:"Proposal preview QA"}})).status()).toBe(201);
  const project=await page.request.post("/api/projects",{headers:{Origin:origin},data:{name:"Proposal browser QA",description:"Real immutable preview lifecycle"}});
  expect(project.status()).toBe(201);
  const projectId=(await project.json()).project.project_id;
  const response=await page.request.post(`/api/projects/${projectId}/boards`,{headers:{Origin:origin},data:{name:"Preview board",width_nm:100_000_000,height_nm:80_000_000}});
  expect(response.status()).toBe(201);
  const board=await response.json();
  await page.goto(`/projects/${projectId}/boards/${board.board_id}`);
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  return {origin,login,board};
}

async function browserFetch(page:Page,path:string,body?:unknown) {
  return page.evaluate(async ({path,body})=>{
    const response=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    return {status:response.status,text:await response.text(),etag:response.headers.get("etag"),cache:response.headers.get("cache-control")};
  },{path,body});
}

test("owned immutable proposal previews recover, dismiss and erase on actual logout",async ({page,browser})=>{
  test.setTimeout(120_000);
  const {origin,login,board}=await setup(page);
  const collection=`/api/assistant/boards/${board.board_id}/proposals`;
  const body={client_request_id:randomUUID(),expected_revision_id:board.revision_id,rationale:"Inspect a proposed net",expected_benefit:"Explicit user request; no proven engineering benefit",risks:["Unapproved preview"],operations:[{type:"create_net",payload:{net_id:randomUUID(),name:"PREVIEW_ONLY"}}]};
  const first=await browserFetch(page,collection,body);
  expect(first.status).toBe(201);
  const receipt=JSON.parse(first.text);
  expect(receipt.status).toBe("draft");
  const path=`/api/assistant/proposals/${receipt.proposal_id}`;
  const artifact=await browserFetch(page,`${path}/artifact`);
  expect(artifact.status).toBe(200);
  expect(artifact.cache).toBe("no-store");
  expect(createHash("sha256").update(artifact.text).digest("hex")).toBe(receipt.payload_sha256);
  expect(artifact.etag).toBe(`"${receipt.payload_sha256}"`);
  const saved=JSON.parse(artifact.text);
  expect(saved.preview.nets.map((net:{name:string})=>net.name)).toContain("PREVIEW_ONLY");
  expect(saved.checks.post_commit).toBe("not_run");
  const changes=await browserFetch(page,`${path}/changes?limit=1`);
  expect(changes.status).toBe(200);
  expect(JSON.parse(changes.text).changes).toHaveLength(1);
  const change=await browserFetch(page,`${path}/changes/0`);
  expect(change.status).toBe(200);
  expect(JSON.parse(change.text).before).toBeNull();
  expect(JSON.parse(change.text).after.name).toBe("PREVIEW_ONLY");
  const retry=await browserFetch(page,collection,body);
  expect(retry.status).toBe(201);
  expect(JSON.parse(retry.text)).toEqual(receipt);
  expect((await browserFetch(page,`${path}/artifact`)).text).toBe(artifact.text);
  expect((await browserFetch(page,collection,{...body,rationale:"Different intent"})).status).toBe(409);
  expect((await browserFetch(page,collection,{...body,client_request_id:randomUUID(),approved:true})).status).toBe(422);
  expect((await page.request.post(collection,{headers:{Origin:"https://foreign.invalid"},data:body})).status()).toBe(403);
  expect((await browserFetch(page,`${path}/commit`,{client_request_id:randomUUID(),approval_id:randomUUID(),expected_revision_id:board.revision_id,payload_sha256:receipt.payload_sha256})).status).toBe(403);
  const other=await browser.newContext({baseURL:origin});
  try {
    const foreign=await other.newPage();
    await setup(foreign);
    expect((await browserFetch(foreign,path)).status).toBe(404);
    expect((await browserFetch(foreign,`${path}/artifact`)).status).toBe(404);
    expect((await browserFetch(foreign,`${path}/dismiss`,{payload_sha256:receipt.payload_sha256})).status).toBe(404);
  } finally {await other.close();}
  expect((await browserFetch(page,`${path}/dismiss`,{payload_sha256:"0".repeat(64)})).status).toBe(409);
  const dismissed=await browserFetch(page,`${path}/dismiss`,{payload_sha256:receipt.payload_sha256});
  expect(dismissed.status).toBe(200);
  expect(JSON.parse(dismissed.text).status).toBe("dismissed");
  expect((await browserFetch(page,`${path}/artifact`)).status).toBe(410);
  expect(JSON.parse((await browserFetch(page,collection,body)).text).status).toBe("dismissed");
  const another=await browserFetch(page,collection,{...body,client_request_id:randomUUID()});
  expect(another.status).toBe(201);
  const retained=JSON.parse(another.text);
  expect((await page.request.post("/api/auth/logout",{headers:{Origin:origin}})).status()).toBe(204);
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:login})).status()).toBe(200);
  expect(JSON.parse((await browserFetch(page,`/api/assistant/proposals/${retained.proposal_id}`)).text).status).toBe("logout");
  expect((await browserFetch(page,`/api/assistant/proposals/${retained.proposal_id}/artifact`)).status).toBe(410);
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();
  expect(current.revision_id).toBe(board.revision_id);
  expect(current.board.nets.map((net:{name:string})=>net.name)).not.toContain("PREVIEW_ONLY");
});

test("canonical rule preview carries actual DRC and persists through an editor commit",async ({page})=>{
  test.setTimeout(120_000);
  const {board}=await setup(page);
  const net=randomUUID(),track=randomUUID();
  const op=(type:string,payload:unknown)=>({operation_id:randomUUID(),operation_version:1,type,payload});
  const seeded=await browserFetch(page,`/api/boards/${board.board_id}/commits`,{
    base_revision_id:board.revision_id,client_commit_id:randomUUID(),operations:[
      op("create_net",{net_id:net,name:"RULE_CHECK"}),
      op("add_track_segment",{track_id:track,net_id:net,layer_id:board.board.layers[0].id,width_nm:200_000,start:{x:5_000_000,y:5_000_000},end:{x:10_000_000,y:5_000_000}}),
    ],
  });
  expect(seeded.status).toBe(201);
  const seed=JSON.parse(seeded.text);
  const collection=`/api/assistant/boards/${board.board_id}/proposals`;
  const edit={type:"set_rule",payload:{rule:"min_trace_width_nm",value_nm:250_001}};
  const request={client_request_id:randomUUID(),expected_revision_id:seed.revision_id,rationale:"Inspect a manufacturing-rule change",expected_benefit:"Explicit user-selected rule; no inferred compliance",risks:["Existing copper may violate this new minimum"],operations:[edit]};
  const created=await browserFetch(page,collection,request);
  expect(created.status).toBe(201);
  const receipt=JSON.parse(created.text);
  const path=`/api/assistant/proposals/${receipt.proposal_id}`;
  const artifact=await browserFetch(page,`${path}/artifact`);
  expect(artifact.status).toBe(200);
  const preview=JSON.parse(artifact.text);
  expect(createHash("sha256").update(artifact.text).digest("hex")).toBe(receipt.payload_sha256);
  expect(preview.preview.constraints.min_trace_width_nm).toBe(250_001);
  type Finding={message_code:string;entity_ids:string[];measured_value_nm:number;required_value_nm:number};
  expect(preview.checks.baseline.violations.some((item:Finding)=>item.message_code==="trace_too_thin")).toBe(false);
  const finding=preview.checks.proposed.violations.find((item:Finding)=>item.message_code==="trace_too_thin") as Finding;
  expect(finding.entity_ids).toContain(track);
  expect(finding.measured_value_nm).toBe(200_000);
  expect(finding.required_value_nm).toBe(250_001);
  expect(preview.checks.post_commit).toBe("not_run");
  const change=await browserFetch(page,`${path}/changes/0`);
  expect(change.status).toBe(200);
  expect(JSON.parse(change.text).before.min_trace_width_nm).toBe(seed.board.constraints.min_trace_width_nm);
  expect(JSON.parse(change.text).after.min_trace_width_nm).toBe(250_001);
  expect((await browserFetch(page,collection,{...request,client_request_id:randomUUID(),operations:[{type:"set_rule",payload:{rule:"min_trace_width_nm",value_nm:0}}]})).status).toBe(422);
  // This ordinary editor commit does not consume or approve the draft above.
  const committed=await browserFetch(page,`/api/boards/${board.board_id}/commits`,{base_revision_id:seed.revision_id,client_commit_id:randomUUID(),operations:[op(edit.type,edit.payload)]});
  expect(committed.status).toBe(201);
  const result=JSON.parse(committed.text);
  expect(result.board.constraints.min_trace_width_nm).toBe(250_001);
  await page.reload();
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();
  expect(current.revision_id).toBe(result.revision_id);
  expect(current.board.constraints.min_trace_width_nm).toBe(250_001);
  expect((await browserFetch(page,`${path}/artifact`)).text).toBe(artifact.text);
  expect((await browserFetch(page,collection,{...request,client_request_id:randomUUID()})).status).toBe(409);
  expect(JSON.parse((await browserFetch(page,collection,request)).text).proposal_id).toBe(receipt.proposal_id);
});
