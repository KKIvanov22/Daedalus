import { createHash, randomBytes, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

export async function setup(page:Page) {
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

export async function request(page:Page,path:string,body?:unknown) {
  return page.evaluate(async ({path,body})=>{
    const result=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    return {status:result.status,text:await result.text(),etag:result.headers.get("etag"),cache:result.headers.get("cache-control")};
  },{path,body});
}

export async function preview(page:Page,board:{board_id:string;revision_id:string;board:{component_definitions:{id:string}[];footprint_definitions:{id:string}[]}}) {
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
  const approve={client_request_id:randomUUID(),expected_revision_id:board.revision_id,payload_sha256:receipt.payload_sha256,checks_sha256:artifact.checks_sha256,acknowledge_risks:true};
  return {receipt,path,artifact,approve};
}
