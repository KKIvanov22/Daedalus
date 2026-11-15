import { expect, test } from "@playwright/test";

const configured=process.env.PCB_E2E_EDIT_TARGETS;
const fixture=configured?JSON.parse(configured) as {email:string;password:string;project_id:string;board_id:string;rev:number;component_id:string;expected:object;session_id?:string;message_id?:string}:null;

test("canonical reads retain exact saved precision through the browser gateway",async({page})=>{
  test.skip(!fixture,"Run server/tools/verify_edit_targets.py --browser with a fresh isolated fixture.");
  test.setTimeout(150_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin,headers={Origin:origin};
  expect((await page.request.post("/api/auth/login",{headers,data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);
  await expect(page.getByRole("application",{name:"PCB editor canvas"})).toBeVisible();
  const before=await (await page.request.get(`/api/boards/${f.board_id}`)).json();
  const path=`/api/assistant/boards/${f.board_id}/tools`;
  const body={expected_rev:f.rev,tool:"get_edit_target",collection:"components",target:f.component_id,fields:["position","rotation_degrees","locked"],max_characters:4096};
  const exact=await page.request.post(path,{headers,data:body});expect(exact.status()).toBe(200);
  const packet=await exact.json();expect(packet.status).toBe("ok");expect(packet.data.fragment_is_full_section).toBe(true);
  expect(JSON.parse(packet.data.content_fragment)).toEqual(f.expected);expect(packet.data.authority).toBe("read_only");
  const hash=await page.evaluate(async text=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(text)))).map(byte=>byte.toString(16).padStart(2,"0")).join(""),packet.data.content_fragment);
  expect(hash).toBe(packet.data.section_sha256);
  expect((await page.request.post(path,{headers,data:{...body,owner_user_id:crypto.randomUUID()}})).status()).toBe(422);
  const denied=await page.request.post(path,{headers,data:{...body,fields:["*"]}});expect((await denied.json()).status).toBe("invalid_request");
  if(f.session_id){
    await page.getByRole("tab",{name:"Assistant",exact:true}).click();
    const panel=page.getByRole("region",{name:"Board assistant",exact:true});
    await panel.getByRole("combobox",{name:"Assistant conversation",exact:true}).selectOption(f.session_id);
    const card=panel.locator(`[data-message-id="${f.message_id}"]`);
    await expect(card).toHaveAttribute("data-message-status","completed");
    await expect(card).toContainText(/30[, ]?000[, ]?001/);await expect(card).toContainText(/40[, ]?000[, ]?003/);
    await card.getByRole("button",{name:"Inspect tool evidence",exact:true}).click();
    const inspector=page.getByRole("dialog",{name:"Assistant evidence inspector",exact:true});
    await expect(inspector).toBeVisible();
    const article=inspector.getByRole("article").filter({has:page.getByRole("heading",{name:"get edit target",exact:true})}).last();
    await expect(article).toContainText("30000001");await expect(article).toContainText("40000003");
    await expect(article).toContainText("read_only");
  }
  const after=await (await page.request.get(`/api/boards/${f.board_id}`)).json();expect(after.revision_id).toBe(before.revision_id);expect(after.board).toEqual(before.board);
  await page.screenshot({path:test.info().outputPath("exact-canonical-evidence.png")});
});
