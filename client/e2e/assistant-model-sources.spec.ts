import { expect, test, type Page } from "@playwright/test";
import type { CanonicalBoard } from "../lib/contracts";

type SourceFixture={board_id:string;session_id:string;message_id:string;proposal_id:string;base_revision_id:string;base?:CanonicalBoard};
const configured=process.env.PCB_E2E_MODEL_SOURCES;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;pending:SourceFixture;delayed:SourceFixture;ready:SourceFixture}:null;
const acknowledgement="I have reviewed the exact changes, checks, missing analyses and risks for this preview.";

async function open(page:Page,value:SourceFixture,fromAnswer=false){
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${value.board_id}`);await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  if(fromAnswer){
    const inspect=page.locator(`[data-message-id="${value.message_id}"]`).getByRole("button",{name:"Inspect edit proposal",exact:true});
    await expect(inspect).toHaveCount(1);await inspect.click();
  } else await page.getByRole("button",{name:"Edits",exact:true}).click();
  const dialog=page.getByRole("dialog",{name:"Assistant edits",exact:true});await expect(dialog).toBeVisible();return dialog;
}

test("a running source can be reviewed but cancellation removes its geometry and authority",async({page})=>{
  test.skip(!fixture,"Use server/tools/verify_model_drafts.py --browser; controlled source records run no inference.");test.setTimeout(120_000);
  const f=fixture!.pending,dialog=await open(page,f);
  await expect(dialog.getByText("Waiting for the proposing turn to finish. You can review this draft; approval is unavailable.",{exact:true})).toBeVisible();
  await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toBeVisible();
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toBeDisabled();
  await expect(dialog.getByRole("checkbox",{name:acknowledgement,exact:true})).toBeDisabled();
  expect((await page.request.post(`/api/assistant/sessions/${f.session_id}/cancel`,{headers:{Origin:new URL(page.url()).origin},data:{}})).status()).toBe(200);
  await expect(dialog.getByText("The proposing conversation or turn is no longer available. This draft cannot be approved or committed.",{exact:true})).toBeVisible();
  await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toHaveCount(0);
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toHaveCount(0);
  expect((await page.request.get(`/api/assistant/proposals/${f.proposal_id}/artifact`)).status()).toBe(410);
  expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).revision_id).toBe(f.base_revision_id);
  await page.screenshot({path:test.info().outputPath("source-cancelled-preview.png")});
});

test("delayed real preview delivery cannot restore content after source cancellation",async({page})=>{
  test.skip(!fixture,"Use the source verifier's fresh controlled fixture.");test.setTimeout(120_000);
  const f=fixture!.delayed;let release!:()=>void,observed!:()=>void;
  const released=new Promise<void>(resolve=>{release=resolve;}),held=new Promise<void>(resolve=>{observed=resolve;});
  const route=`**/api/assistant/proposals/${f.proposal_id}/artifact`;
  await page.route(route,async intercepted=>{const actual=await intercepted.fetch();expect(actual.status()).toBe(200);observed();await released;await intercepted.fulfill({response:actual});});
  // Observe genuine WebCrypto verification completion without replacing its
  // result. Two hashes of this exact artifact precede the final state update.
  await page.addInitScript(id=>{
    const state=window as typeof window&{sourceArtifactHashes:number};state.sourceArtifactHashes=0;
    const original=crypto.subtle.digest.bind(crypto.subtle);
    crypto.subtle.digest=async(algorithm,data)=>{
      const bytes=ArrayBuffer.isView(data)?new Uint8Array(data.buffer,data.byteOffset,data.byteLength):new Uint8Array(data);
      const matching=new TextDecoder().decode(bytes).includes(id),result=await original(algorithm,data);
      if(matching)state.sourceArtifactHashes+=1;return result;
    };
  },f.proposal_id);
  const baseResponse=page.waitForResponse(response=>response.url().endsWith(`/proposals/${f.proposal_id}/base`));
  try{
    const dialog=await open(page,f);await held;const base=await baseResponse;expect(base.status()).toBe(200);await base.finished();
    expect((await page.request.post(`/api/assistant/sessions/${f.session_id}/cancel`,{headers:{Origin:new URL(page.url()).origin},data:{}})).status()).toBe(200);
    await expect(dialog.getByText("The proposing conversation or turn is no longer available. This draft cannot be approved or committed.",{exact:true})).toBeVisible();
    const delivered=page.waitForResponse(response=>response.url().endsWith(`/proposals/${f.proposal_id}/artifact`));release();await (await delivered).finished();
    await expect.poll(()=>page.evaluate(()=>(window as typeof window&{sourceArtifactHashes:number}).sourceArtifactHashes)).toBeGreaterThanOrEqual(2);
    await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toHaveCount(0);
    await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toHaveCount(0);
  } finally{release();await page.unroute(route);}
});

test("a completed cited source supports explicit commit and exact undo after conversation deletion",async({page})=>{
  test.skip(!fixture,"Use the production-runtime source verifier fixture.");test.setTimeout(240_000);
  const f=fixture!.ready,dialog=await open(page,f,true);
  await expect(dialog.getByText(`Model draft · verification/no_inference · source turn ${f.message_id}`,{exact:true})).toBeVisible();
  await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toBeVisible();
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  // Deliver the genuine successful response only after its revision event has
  // replaced the proposal's authority-sensitive view. The dialog must still
  // acknowledge this same request and refresh the actual editor.
  let release!:()=>void,observed!:()=>void;
  const released=new Promise<void>(resolve=>{release=resolve;}),held=new Promise<void>(resolve=>{observed=resolve;});
  const commitRoute=`**/api/assistant/proposals/${f.proposal_id}/commit`;
  await page.route(commitRoute,async route=>{const actual=await route.fetch();expect(actual.status()).toBe(201);observed();await released;await route.fulfill({response:actual});});
  try {
    await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();await held;
    await expect(page.getByText("The saved board is now revision 2. Refresh before asking or using earlier board actions.",{exact:true})).toBeVisible({timeout:30_000});
    release();
    await expect(page.getByText("Saved revision 2 · Board overview",{exact:true})).toBeVisible();
    await expect(dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true})).toHaveCount(0);
  } finally {release();await page.unroute(commitRoute);}
  const transaction=dialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
  await expect(transaction.getByText("Actual checks on committed revision 2",{exact:true})).toBeVisible({timeout:90_000});
  expect((await page.request.post(`/api/assistant/sessions/${f.session_id}/delete`,{headers:{Origin:new URL(page.url()).origin},data:{acknowledge:true}})).status()).toBe(202);
  expect((await page.request.get(`/api/assistant/sessions/${f.session_id}`)).status()).toBe(404);
  await transaction.getByText("Review an undo",{exact:true}).click();
  await transaction.getByLabel("Undo rationale",{exact:true}).fill("Reverse this controlled source-bound transaction");
  await transaction.getByLabel("Expected benefit of undo",{exact:true}).fill("Restore the exact original board");
  await transaction.getByRole("button",{name:"Create undo preview",exact:true}).click();
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await dialog.getByRole("button",{name:"Commit approved undo",exact:true}).click();
  await expect(dialog.getByText("Actual checks on committed revision 3",{exact:true})).toBeVisible({timeout:90_000});
  expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board).toEqual({...f.base,revision:3});
  await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();await page.reload();
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board).toEqual({...f.base,revision:3});
});
