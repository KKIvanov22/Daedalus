import { expect, test } from "@playwright/test";
import type { CanonicalBoard } from "../lib/contracts";

type ProviderCase={case:string;board_id:string;session_id:string;message_id:string;proposal_id:string;model_origin:string};
const configured=process.env.PCB_E2E_PROVIDER_PROPOSALS;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;cases:ProviderCase[]}:null;
const acknowledgement="I have reviewed the exact changes, checks, missing analyses and risks for this preview.";

for(const kind of fixture?.cases.map(value=>value.case)??["single","mixed"]){
  test(`real configured provider ${kind} draft opens from its answer and supports explicit commit and undo`,async({page})=>{
    test.skip(!fixture,"Run server/tools/verify_assistant_proposals.py --browser with an available configured provider; no answer is substituted.");
    test.setTimeout(240_000);
    const f=fixture!.cases.find(value=>value.case===kind)!,origin=new URL(test.info().project.use.baseURL as string).origin;
    expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:fixture!.email,password:fixture!.password,cookie_consent:true}})).status()).toBe(200);
    const base=(await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board as CanonicalBoard;
    const artifact=await (await page.request.get(`/api/assistant/proposals/${f.proposal_id}/artifact`)).json();
    await page.goto(`/projects/${fixture!.project_id}/boards/${f.board_id}`);
    await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
    await page.getByRole("tab",{name:"Assistant",exact:true}).click();
    const turn=page.locator(`[data-message-id="${f.message_id}"]`);
    await expect(turn).toHaveAttribute("data-message-status","completed");
    const inspect=turn.getByRole("button",{name:"Inspect edit proposal",exact:true});await expect(inspect).toHaveCount(1);await inspect.click();
    const dialog=page.getByRole("dialog",{name:"Assistant edits",exact:true});
    await expect(dialog.getByText(`Model draft · ${f.model_origin} · source turn ${f.message_id}`,{exact:true})).toBeVisible();
    await expect(dialog.getByRole("img",{name:"Proposed board geometry"})).toBeVisible();
    await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
    await dialog.getByRole("button",{name:"Commit approved edit",exact:true}).click();
    const transaction=dialog.getByRole("region",{name:"Committed assistant transaction",exact:true});
    await expect(transaction.getByText("Actual checks on committed revision 2",{exact:true})).toBeVisible({timeout:90_000});
    expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board).toEqual({...artifact.preview,revision:2});
    expect((await page.request.post(`/api/assistant/sessions/${f.session_id}/delete`,{headers:{Origin:origin},data:{acknowledge:true}})).status()).toBe(202);
    expect((await page.request.get(`/api/assistant/sessions/${f.session_id}`)).status()).toBe(404);
    await transaction.getByText("Review an undo",{exact:true}).click();
    await transaction.getByLabel("Undo rationale",{exact:true}).fill("Reverse the exact inspected provider draft");
    await transaction.getByLabel("Expected benefit of undo",{exact:true}).fill("Restore the actual saved preimage");
    await transaction.getByRole("button",{name:"Create undo preview",exact:true}).click();
    await dialog.getByRole("checkbox",{name:acknowledgement,exact:true}).check();await dialog.getByRole("button",{name:"Approve this preview",exact:true}).click();
    await dialog.getByRole("button",{name:"Commit approved undo",exact:true}).click();
    await expect(dialog.getByText("Actual checks on committed revision 3",{exact:true})).toBeVisible({timeout:90_000});
    expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board).toEqual({...base,revision:3});
    await dialog.getByRole("button",{name:"Close assistant edits",exact:true}).click();await page.reload();
    await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
    expect((await (await page.request.get(`/api/boards/${f.board_id}`)).json()).board).toEqual({...base,revision:3});
  });
}
