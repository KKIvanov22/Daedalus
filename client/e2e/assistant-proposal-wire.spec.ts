import { expect, test } from "@playwright/test";
import type { CanonicalBoard } from "../lib/contracts";

const configured=process.env.PCB_E2E_PROPOSAL_WIRE;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;board_id:string;proposal_id:string;base:CanonicalBoard;preview:CanonicalBoard}:null;
const acknowledgement="I have reviewed the exact changes, checks, missing analyses and risks for this preview.";

test("typed wire intent preserves canonical meaning through actual editor approval and exact undo",async({page})=>{
  test.skip(!fixture,"Run server/tools/verify_proposal_wire.py --browser with a fresh isolated fixture.");test.setTimeout(240_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();await page.getByRole("button",{name:"Edits",exact:true}).click();
  const dialog=page.getByRole("dialog",{name:"Assistant edits",exact:true});
  await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toBeVisible();
  await expect(dialog.getByRole("button",{name:"Approve this preview",exact:true})).toBeDisabled();
  await dialog.getByRole("button",{name:/^components · R1 ·/}).click();
  const change=dialog.getByLabel("Selected exact change");await expect(change.locator("pre").last()).toContainText("30000001");
  await expect(change.locator("pre").last()).toContainText("Retain this exact source text");
  const unapproved=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(unapproved.board).toEqual(f.base);
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();
  const transaction=dialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
  await expect(transaction.getByText(`Actual checks on committed revision ${f.base.revision+1}`,{exact:true})).toBeVisible({timeout:90_000});
  let saved=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(saved.board).toEqual({...f.preview,revision:f.base.revision+1});
  await transaction.getByText("Review an undo",{exact:true}).click();
  await transaction.getByLabel("Undo rationale",{exact:true}).fill("Reverse this exact transported command batch");
  await transaction.getByLabel("Expected benefit of undo",{exact:true}).fill("Restore all original canonical fields");
  await transaction.getByRole("button",{name:"Create undo preview",exact:true}).click();
  await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await dialog.getByRole("button",{name:"Commit approved undo",exact:true}).click();
  await expect(dialog.getByText(`Actual checks on committed revision ${f.base.revision+2}`,{exact:true})).toBeVisible({timeout:90_000});
  saved=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(saved.board).toEqual({...f.base,revision:f.base.revision+2});
  await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();await page.reload();
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  saved=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(saved.board).toEqual({...f.base,revision:f.base.revision+2});
  await page.screenshot({path:test.info().outputPath("wire-intent-exact-undo.png")});
});
