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
  expect((await browserFetch(page,`${path}/commit`,{})).status).toBe(404);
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
