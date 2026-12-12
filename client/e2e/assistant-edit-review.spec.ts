import AxeBuilder from "@axe-core/playwright";
import { createHash, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { EDIT_PROPOSAL_RISK_ACKNOWLEDGEMENT as acknowledgement } from "../lib/assistant-proposal-contracts";
import { setup, preview, request } from "./support/assistant-edit";

async function openEdits(page:Page) {
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  await page.getByRole("button",{name:"Edits",exact:true}).click();
  const dialog=page.getByRole("dialog",{name:"Assistant edits",exact:true});
  await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toBeVisible();
  return dialog;
}

test("editor review recovers a lost undo preview and explicitly commits the exact inverse",async({page})=>{
  test.setTimeout(240_000);
  const {board}=await setup(page),draft=await preview(page,board);
  const base=await request(page,`${draft.path}/base`);
  expect(base.status).toBe(200);expect(base.etag).toBe(`"${draft.receipt.base_sha256}"`);
  expect(createHash("sha256").update(base.text).digest("hex")).toBe(draft.receipt.base_sha256);
  expect(JSON.parse(base.text)).toEqual(board.board);
  let dialog=await openEdits(page);
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toBeDisabled();
  await dialog.getByRole("button",{name:/^components · R1 ·/}).click();
  await expect(dialog.getByLabel("Selected exact change").locator("pre").last()).toContainText("30000001");
  await expect(dialog.getByRole("region",{name:"Proposed checks",exact:true})).toContainText("errors or fatal findings");
  await expect(dialog.getByText("spice: No bound analysis scenario was executed",{exact:true})).toBeVisible();
  await page.screenshot({path:test.info().outputPath("edit-review-desktop.png")});
  await page.setViewportSize({width:390,height:844});
  await expect(dialog).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  expect((await new AxeBuilder({page}).include(".pcb-edit-library").analyze()).violations).toEqual([]);
  await page.screenshot({path:test.info().outputPath("edit-review-mobile.png")});
  await page.setViewportSize({width:1440,height:1000});
  let lostGrantId="",lostToken="",approvalRequestId="";
  let completeLostResponse!:()=>void;const lostResponse=new Promise<void>(resolve=>{completeLostResponse=resolve;});
  await page.route(`**/api/assistant/proposals/${draft.receipt.proposal_id}/approve`,async route=>{
    const response=await route.fetch();expect(response.status()).toBe(201);const issued=await response.json();
    lostGrantId=issued.approval_id;lostToken=issued.approval_token;approvalRequestId=route.request().postDataJSON().client_request_id;
    await route.abort("failed");completeLostResponse();
  },{times:1});
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await lostResponse;
  expect(lostGrantId).toBeTruthy();expect(approvalRequestId).toBeTruthy();
  await expect(dialog.getByRole("region",{name:"Unconfirmed approval request",exact:true})).toBeVisible();
  expect(await page.evaluate(token=>Object.keys(sessionStorage).every(key=>!sessionStorage.getItem(key)?.includes(token)),lostToken)).toBe(true);
  await page.reload();await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  dialog=await openEdits(page);
  await expect(dialog.getByRole("region",{name:"Unconfirmed approval request",exact:true})).toBeVisible();
  const approvalRetry=page.waitForResponse(response=>response.url().endsWith(`${draft.receipt.proposal_id}/approve`)&&response.request().method()==="POST");
  await dialog.getByRole("button",{name:"Retry saved approval request",exact:true}).click();
  const retriedApproval=await approvalRetry;expect(retriedApproval.status()).toBe(201);expect(retriedApproval.request().postDataJSON().client_request_id).toBe(approvalRequestId);
  const grant=await retriedApproval.json();expect(grant.approval_id).toBe(lostGrantId);expect(grant.approval_token).toBe(lostToken);
  expect(await page.evaluate(token=>Object.keys(sessionStorage).every(key=>!sessionStorage.getItem(key)?.includes(token)),grant.approval_token)).toBe(true);
  await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();
  const transaction=dialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
  await expect(transaction.getByText("Actual checks on committed revision 2",{exact:true})).toBeVisible({timeout:90_000});
  let current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();expect(current.board).toEqual({...draft.artifact.preview,revision:2});
  await transaction.getByText("Review an undo",{exact:true}).click();
  const transactionId=(await transaction.locator("dd").nth(0).textContent())!.trim();
  await transaction.getByLabel("Undo rationale",{exact:true}).fill("Reverse this exact inspected placement");
  await transaction.getByLabel("Expected benefit of undo",{exact:true}).fill("Restore the original saved geometry");
  await transaction.getByLabel("Undo risks, one per line",{exact:true}).fill("SPICE and thermal analyses have not run");
  const recoveryTtl=async(key:string)=>page.evaluate(expectedKey=>{
    const stored=Object.entries(sessionStorage).find(([storageKey])=>storageKey.startsWith("pcb-assistant-command-recovery-v1:"))?.[1];
    if(!stored)return null;
    const row=JSON.parse(stored).records.find((item:{kind:string;key:string;updated_at:number;expires_at:number})=>item.kind==="proposal_command"&&item.key===expectedKey);
    return row?row.expires_at-row.updated_at:null;
  },key);
  await expect.poll(()=>recoveryTtl(`undo-draft:${transactionId}`)).toBe(7*24*60*60*1000);
  let undoReceiptId="",undoRequestId="";
  await page.route(`**/api/assistant/transactions/${transactionId}/undo-proposals`,async route=>{const response=await route.fetch();expect(response.status()).toBe(201);undoReceiptId=(await response.json()).proposal_id;undoRequestId=route.request().postDataJSON().client_request_id;await route.abort("failed");},{times:1});
  await transaction.getByRole("button",{name:"Create undo preview",exact:true}).click();
  await expect(transaction.getByRole("alert")).toBeVisible();expect(undoReceiptId).toBeTruthy();expect(undoRequestId).toBeTruthy();
  await expect(transaction.getByRole("region",{name:"Unconfirmed undo request",exact:true})).toBeVisible();
  await expect.poll(()=>recoveryTtl(`undo:${transactionId}`)).toBe(24*60*60*1000);
  await page.reload();await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  const recoveredDialog=await openEdits(page);
  await recoveredDialog.getByRole("region",{name:"Committed edit history",exact:true}).getByRole("button",{name:/^Inspect edit revision 2/}).click();
  const recoveredTransaction=recoveredDialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
  await expect(recoveredTransaction.getByRole("region",{name:"Unconfirmed undo request",exact:true})).toBeVisible();
  const retry=page.waitForResponse(response=>response.url().endsWith(`/transactions/${transactionId}/undo-proposals`)&&response.request().method()==="POST");
  await recoveredTransaction.getByRole("button",{name:"Retry saved undo",exact:true}).click();
  const retried=await retry;expect(retried.status()).toBe(201);expect(retried.request().postDataJSON().client_request_id).toBe(undoRequestId);expect((await retried.json()).proposal_id).toBe(undoReceiptId);
  dialog=recoveredDialog;
  await expect(dialog.getByRole("group",{name:"Explicit edit authorization",exact:true}).getByRole("button",{name:"Approve this preview",exact:true})).toBeVisible();
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await dialog.getByRole("button",{name:"Commit approved undo",exact:true}).click();
  await expect(dialog.getByText("Actual checks on committed revision 3",{exact:true})).toBeVisible({timeout:90_000});
  current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();expect(current.board).toEqual({...board.board,revision:3});
  await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();
  await page.reload();await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${board.board_id}`)).json()).board).toEqual({...board.board,revision:3});
});

test("closing drops an approval and stale authority cannot overwrite an intervening editor commit",async({page})=>{
  test.setTimeout(150_000);
  const {origin,board}=await setup(page),draft=await preview(page,board);
  let dialog=await openEdits(page);
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await expect(dialog.getByRole("button",{name:"Commit approved edit",exact:true})).toBeVisible();
  await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();
  dialog=await openEdits(page);await expect(dialog.getByRole("checkbox",{name:acknowledgement,exact:true})).not.toBeChecked();
  await expect(dialog.getByRole("button",{name:"Commit approved edit",exact:true})).toHaveCount(0);
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await expect(dialog.getByRole("button",{name:"Commit approved edit",exact:true})).toBeVisible();
  const saved=await page.request.post(`/api/boards/${board.board_id}/commits`,{headers:{Origin:origin},data:{base_revision_id:board.revision_id,client_commit_id:randomUUID(),
    operations:[{operation_id:randomUUID(),operation_version:1,type:"set_rule",payload:{rule:"min_clearance_nm",value_nm:123_457}}]}});
  expect(saved.status()).toBe(201);
  await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();
  await expect(dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true})).toBeVisible();
  await dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true}).getByRole("button",{name:"Revoke pending approval",exact:true}).click();
  await dialog.getByRole("button",{name:"Refresh editor board",exact:true}).click();
  await expect(dialog.getByText("This preview belongs to another saved revision.",{exact:false})).toBeVisible();
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toBeDisabled();
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();expect(current.revision).toBe(2);expect(current.board.components).toHaveLength(0);
  expect((await request(page,draft.path)).status).toBe(200);
});

test("a lost real commit response recovers after reload with the original request and no stored credential",async({page})=>{
  test.setTimeout(180_000);
  const {board}=await setup(page);await preview(page,board);
  let dialog=await openEdits(page);
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  let published=false;
  await page.route("**/api/assistant/proposals/*/commit",async route=>{const actual=await route.fetch();expect(actual.status()).toBe(201);published=true;await route.abort("failed");},{times:1});
  await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();
  await expect.poll(()=>published).toBe(true);
  await expect(dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true})).toBeVisible();
  expect(await page.evaluate(()=>Object.keys(sessionStorage).filter(key=>key.startsWith("pcb-assistant-commit-v1:")).every(key=>!sessionStorage.getItem(key)?.includes("approval_token")))).toBe(true);
  await page.reload();dialog=await openEdits(page);
  await dialog.getByRole("button",{name:"Check saved commit",exact:true}).click();
  await expect(dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true})).toHaveCount(0);
  await expect(dialog.getByRole("region",{name:"Committed assistant transaction",exact:true})).toBeVisible();
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();expect(current.revision).toBe(2);expect(current.board.components).toHaveLength(1);
});

test("a real cross-tab logout removes cached approval controls and preview geometry",async({page,context})=>{
  test.setTimeout(120_000);
  const {board}=await setup(page),draft=await preview(page,board),dialog=await openEdits(page);
  let grantToken="",requestFinished=false;
  await page.route(`**/api/assistant/proposals/${draft.receipt.proposal_id}/approve`,async route=>{
    const actual=await route.fetch();expect(actual.status()).toBe(201);grantToken=(await actual.json()).approval_token;requestFinished=true;await route.abort("failed");
  },{times:1});
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await expect.poll(()=>requestFinished).toBe(true);
  const pending=dialog.getByRole("region",{name:"Unconfirmed approval request",exact:true});await expect(pending).toBeVisible();
  await expect(pending.getByRole("button",{name:"Retry saved approval request",exact:true})).toBeVisible();
  const recovery=await page.evaluate(()=>Object.entries(sessionStorage).find(([key])=>key.startsWith("pcb-assistant-command-recovery-v1:"))?.[1]??"");
  expect(recovery).toContain(draft.receipt.proposal_id);expect(recovery).not.toContain(grantToken);
  const other=await context.newPage();await other.goto("/");await other.getByRole("button",{name:"Sign out",exact:true}).click();
  await expect(page.getByRole("dialog",{name:"Assistant edits",exact:true})).toHaveCount(0);await expect(page.locator("canvas")).toHaveCount(0);
  await expect(page).toHaveURL(/\/auth/);
  await expect.poll(()=>page.evaluate(()=>Object.keys(sessionStorage).filter(key=>key.startsWith("pcb-assistant-command-recovery-v1:")))).toEqual([]);
});

test("a real unsaved local draft pauses authorization without changing the immutable preview",async({page})=>{
  test.setTimeout(120_000);
  const {origin,board}=await setup(page);
  expect((await page.request.patch("/api/auth/preferences",{headers:{Origin:origin},data:{save_mode:"manual"}})).status()).toBe(200);
  await page.reload();await preview(page,board);
  await page.getByRole("tab",{name:"Nets",exact:true}).click();
  await page.getByRole("textbox",{name:"New net name",exact:true}).fill("UNSAVED_LOCAL_NET");await page.getByRole("button",{name:"Add net",exact:true}).click();
  await expect(page.getByRole("button",{name:"Save 1",exact:true})).toBeVisible();
  let dialog=await openEdits(page);
  await expect(dialog.getByText("Local edits or a save are pending.",{exact:false})).toBeVisible();
  await expect(dialog.getByRole("checkbox",{name:acknowledgement,exact:true})).toBeDisabled();
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toBeDisabled();
  await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();
  await page.getByRole("button",{name:"Undo",exact:true}).click();
  dialog=await openEdits(page);
  await expect(dialog.getByRole("checkbox",{name:acknowledgement,exact:true})).toBeEnabled();
  await expect(dialog.getByRole("checkbox",{name:acknowledgement,exact:true})).not.toBeChecked();
  const current=await (await page.request.get(`/api/boards/${board.board_id}`)).json();expect(current.revision).toBe(1);expect(current.board.nets).toHaveLength(0);
});
