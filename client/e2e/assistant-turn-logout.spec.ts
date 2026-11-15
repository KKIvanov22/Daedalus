import { expect, test } from "@playwright/test";

const configured=process.env.PCB_E2E_TURN_LOGOUT;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;board_id:string;session_id:string;message_id:string}:null;

test("real cross-tab logout removes a running conversation and fences its server turn",async({page,context})=>{
  test.skip(!fixture,"Run server/tools/verify_turn_publication.py --browser with its controlled running record; no inference is used.");
  test.setTimeout(120_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  const panel=page.getByRole("region",{name:"Board assistant",exact:true});
  await panel.getByRole("combobox",{name:"Assistant conversation",exact:true}).selectOption(f.session_id);
  await expect(panel.locator(`[data-message-id="${f.message_id}"]`)).toHaveAttribute("data-message-status","running");
  await expect(panel.getByRole("button",{name:"Stop",exact:true})).toBeVisible();
  const other=await context.newPage();await other.goto("/");await other.getByRole("button",{name:"Sign out",exact:true}).click();
  await expect(page).toHaveURL(/\/auth/);await expect(page.locator("canvas")).toHaveCount(0);
  await expect(page.getByRole("region",{name:"Board assistant",exact:true})).toHaveCount(0);
  expect((await page.request.get(`/api/assistant/sessions/${f.session_id}`)).status()).toBe(401);
  await page.screenshot({path:test.info().outputPath("running-turn-logout.png")});
});
