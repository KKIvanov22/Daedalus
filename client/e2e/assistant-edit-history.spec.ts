import { expect, test } from "@playwright/test";

const configured=process.env.PCB_E2E_EDIT_HISTORY;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;board_id:string;transaction_id:string;original_width_nm:number;recovery:{owner_user_id:string;board_id:string;[key:string]:string}}:null;

test("retained transaction history supports inspection and explicitly approved undo after preview receipts are removed",async({page})=>{
  test.skip(!fixture,"Run server/tools/verify_edit_history.py --browser with its fresh isolated fixture.");test.setTimeout(180_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  await page.evaluate(identity=>sessionStorage.setItem(`pcb-assistant-commit-v1:${identity.owner_user_id}:${identity.board_id}`,JSON.stringify(identity)),f.recovery);
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();await page.getByRole("button",{name:"Edits",exact:true}).click();
  const dialog=page.getByRole("dialog",{name:"Assistant edits",exact:true});
  await expect(dialog.getByText("No saved proposals for this board.",{exact:true})).toBeVisible();
  await dialog.getByRole("button",{name:"Check saved commit",exact:true}).click();
  await expect(dialog.getByRole("region",{name:"Uncertain commit recovery",exact:true})).toHaveCount(0);
  const history=dialog.getByRole("region",{name:"Committed edit history",exact:true});
  await history.getByRole("button",{name:`Inspect edit revision 3 · ${f.transaction_id.slice(0,8)}`,exact:true}).click();
  const transaction=dialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
  await expect(transaction.getByText("Actual checks on committed revision 3",{exact:true})).toBeVisible({timeout:90_000});
  const download=page.waitForEvent("download");await transaction.getByRole("button",{name:"Download transaction audit",exact:true}).click();
  expect((await download).suggestedFilename()).toBe(`edit-audit-${f.transaction_id}.json`);
  await transaction.getByText("Review an undo",{exact:true}).click();
  await transaction.getByLabel("Undo rationale",{exact:true}).fill("Reverse this retained historical transaction");
  await transaction.getByLabel("Expected benefit of undo",{exact:true}).fill("Restore the prior exact trace rule");
  await transaction.getByRole("button",{name:"Create undo preview",exact:true}).click();
  const ack="I have reviewed the exact changes, checks, missing analyses and risks for this preview.";
  await dialog.getByRole("checkbox",{name:ack,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
  await dialog.getByRole("button",{name:"Commit approved undo",exact:true}).click();
  await expect(dialog.getByText("Actual checks on committed revision 4",{exact:true})).toBeVisible({timeout:90_000});
  const saved=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(saved.revision).toBe(4);expect(saved.board.constraints.min_trace_width_nm).toBe(f.original_width_nm);
  await page.screenshot({path:test.info().outputPath("retained-edit-history-undo.png")});
});
