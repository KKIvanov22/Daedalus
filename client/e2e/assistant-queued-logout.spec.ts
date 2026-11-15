import { randomBytes, randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("logout cancels a genuinely queued turn and the owner can inspect it after login",async({page,context,browser})=>{
  test.skip(process.env.PCB_E2E_INFERENCE_PAUSED!=="1","Use the idle-worker privacy verifier so this real queued request cannot invoke a provider.");test.setTimeout(120_000);
  const origin=new URL(test.info().project.use.baseURL as string).origin,headers={Origin:origin},suffix=randomUUID().replaceAll("-","");
  const account={email:`queue-logout-${suffix}@example.com`,username:`logout_${suffix.slice(0,18)}`,display_name:"Queued logout QA",password:randomBytes(32).toString("base64url"),cookie_consent:true};
  expect((await page.request.post("/api/auth/register",{headers,data:account})).status()).toBe(201);
  const project=await page.request.post("/api/projects",{headers,data:{name:"Queued logout QA"}});expect(project.status()).toBe(201);
  const projectId=(await project.json()).project.project_id as string;
  const created=await page.request.post(`/api/projects/${projectId}/boards`,{headers,data:{name:"Queued cancellation",width_nm:40_000_000,height_nm:30_000_000}});expect(created.status()).toBe(201);
  const boardId=(await created.json()).board_id as string,editor=`/projects/${projectId}/boards/${boardId}`;
  const createdSession=await page.request.post("/api/assistant/sessions",{headers,data:{board_id:boardId,expected_rev:1,provider_consent:true}});expect(createdSession.status()).toBe(201);
  const sessionId=(await createdSession.json()).session_id as string;
  try {
  await page.goto(editor);await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  let panel=page.getByRole("region",{name:"Board assistant",exact:true});
  await panel.getByRole("combobox",{name:"Assistant conversation",exact:true}).selectOption(sessionId);
  await panel.getByRole("checkbox").check();await panel.getByLabel("Ask about this board",{exact:true}).fill("Actual queued logout verification; the inference worker is paused.");
  const posted=page.waitForResponse(response=>response.url().endsWith("/messages")&&response.request().method()==="POST");
  await panel.getByRole("button",{name:"Ask assistant",exact:true}).click();const queued=await posted;expect(queued.status()).toBe(202);
  const message=await queued.json() as {session_id:string;message_id:string;status:string};expect(message.status).toBe("pending");
  expect(message.session_id).toBe(sessionId);
  await expect(panel.locator(`[data-message-id="${message.message_id}"]`)).toHaveAttribute("data-message-status","pending");
  const other=await context.newPage();await other.goto("/");await other.getByRole("button",{name:"Sign out",exact:true}).click();
  await expect(page).toHaveURL(/\/auth/);await expect(page.locator("canvas")).toHaveCount(0);
  expect((await page.request.get(`/api/assistant/sessions/${message.session_id}`)).status()).toBe(401);
  expect((await page.request.post("/api/auth/login",{headers,data:{email:account.email,password:account.password,cookie_consent:true}})).status()).toBe(200);
  const history=await (await page.request.get(`/api/assistant/sessions/${message.session_id}`)).json();
  const cancelled=history.messages.find((row:{message_id:string})=>row.message_id===message.message_id);
  expect(cancelled.status).toBe("cancelled");expect(cancelled.response).toBeNull();expect(history.provider_consent).toBe(true);
  await page.goto(editor);await page.getByRole("tab",{name:"Assistant",exact:true}).click();panel=page.getByRole("region",{name:"Board assistant",exact:true});
  await panel.getByRole("combobox",{name:"Assistant conversation",exact:true}).selectOption(message.session_id);
  const card=panel.locator(`[data-message-id="${message.message_id}"]`);await expect(card).toHaveAttribute("data-message-status","cancelled");
  await expect(card.getByRole("button",{name:"Ask again",exact:true})).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).revision).toBe(1);
  await test.info().attach("queued-logout-report",{body:JSON.stringify({boardId,projectId,sessionId:message.session_id,messageId:message.message_id,actualQueueCancelled:true,ownerHistoryAfterLogin:true,inferenceUsed:false}),contentType:"application/json"});
  await page.screenshot({path:test.info().outputPath("queued-logout-after-login.png")});
  } finally {
    // Cancel only this QA conversation through the independent cancellation
    // endpoint, even if the logout assertion fails, before inference resumes.
    const cleanup=await browser.newContext({baseURL:origin});
    try {
      expect((await cleanup.request.post("/api/auth/login",{headers,data:{email:account.email,password:account.password,cookie_consent:true}})).status()).toBe(200);
      expect((await cleanup.request.post(`/api/assistant/sessions/${sessionId}/cancel`,{headers,data:{}})).status()).toBe(200);
      await cleanup.request.post("/api/auth/logout",{headers,data:{}});
    } finally { await cleanup.close(); }
  }
});
