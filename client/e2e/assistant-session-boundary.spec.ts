import AxeBuilder from "@axe-core/playwright";
import {expect,test} from "@playwright/test";

type Fixture={project_id:string;board_id:string;part_id:string;pending_id:string;pending_sha256:string;private_note:string;email:string;password:string;alternate_email:string;alternate_password:string;alternate_project_id:string;alternate_project_name:string};
const configured=process.env.PCB_E2E_SESSION_BOUNDARY;
const fixture=configured?JSON.parse(configured) as Fixture:null;

test("another tab's real logout/login removes cached source views before fresh account navigation",async({page,context})=>{
  test.skip(!fixture,"Run verify_catalog.py --browser-session-boundary with the explicit source case.");
  test.setTimeout(180_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  const boardPath=`/projects/${f.project_id}/boards/${f.board_id}`,submissions=`/api/assistant/boards/${f.board_id}/catalog/submissions`;
  await page.goto(boardPath);await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();await page.getByRole("button",{name:"Catalog",exact:true}).click();
  const catalog=page.getByRole("dialog",{name:"Project component catalog",exact:true});
  await catalog.getByRole("button",{name:`Inspect saved submission ${f.pending_id}`,exact:true}).click();
  const saved=catalog.getByRole("region",{name:"Exact saved catalog submission",exact:true});
  await saved.getByText("Inspect complete original request",{exact:true}).click();await expect(saved.getByText(f.private_note,{exact:false})).toBeVisible();
  const other=await context.newPage();
  await other.goto("/");await expect(other.getByRole("button",{name:"Sign out",exact:true})).toBeVisible();
  let release!:()=>void,arrived!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;}),captured=new Promise<void>(resolve=>{arrived=resolve;});
  await other.route("**/api/auth/logout",async route=>{
    const actual=await route.fetch();expect(actual.status()).toBe(204);arrived();await gate;await route.fulfill({response:actual});
  },{times:1});
  try{
    await other.getByRole("button",{name:"Sign out",exact:true}).click();await captured;
    await expect(page.getByRole("status",{name:"Session changed",exact:true})).toBeVisible();
    await expect(page.getByText(f.private_note,{exact:false})).toHaveCount(0);
    await expect(catalog).toHaveCount(0);await expect(page.locator("canvas")).toHaveCount(0);
    expect(new URL(page.url()).pathname).toBe(boardPath);
    const locks=await page.evaluate(async()=>await navigator.locks.query());
    expect(locks.held?.some(lock=>lock.name==="pcb-session-v1"&&lock.mode==="exclusive")).toBe(true);
    expect(locks.pending?.some(lock=>lock.name==="pcb-session-v1"&&lock.mode==="shared")).toBe(true);
    await page.setViewportSize({width:390,height:844});
    expect((await new AxeBuilder({page}).analyze()).violations).toEqual([]);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
    await page.screenshot({path:test.info().outputPath("session-boundary-mobile.png")});
  }finally{release();}
  await expect(other).toHaveURL(/\/auth/);await expect(page).toHaveURL(/\/auth/);
  await other.getByRole("textbox",{name:"Email address",exact:true}).fill(f.alternate_email);
  await other.getByLabel("Password",{exact:true}).fill("Invalid password only for this controlled failed-login check");
  await other.getByRole("checkbox").check();await other.getByRole("button",{name:"Sign in",exact:true}).click();
  await expect(other.locator(".form-error")).toBeVisible();
  await other.bringToFront();await other.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(other.locator(".form-error")).toBeVisible();
  await other.getByLabel("Password",{exact:true}).fill(f.alternate_password);
  await other.getByRole("button",{name:"Sign in",exact:true}).click();
  for(const current of [other,page]){
    await expect(current).toHaveURL(origin+"/");
    await expect(current.getByText(f.alternate_project_name,{exact:true})).toBeVisible();
    await expect(current.getByText(f.private_note,{exact:false})).toHaveCount(0);
  }
  expect((await page.request.get(`${submissions}/${f.pending_id}`)).status()).toBe(404);
  expect((await page.request.post(`${submissions}/${f.pending_id}/execute`,{headers:{Origin:origin},data:{payload_sha256:f.pending_sha256}})).status()).toBe(404);
  const refused=page.waitForResponse(response=>response.url().endsWith(`/api/boards/${f.board_id}`)&&response.request().method()==="GET");
  await page.goto(boardPath);expect((await refused).status()).toBe(404);await expect(page.getByText("Board not found",{exact:true})).toBeVisible();
  await expect(page.locator("canvas")).toHaveCount(0);await expect(page.getByText(f.private_note,{exact:false})).toHaveCount(0);
  await expect(page.getByRole("heading",{name:"Board unavailable",exact:true})).toBeVisible();
  expect((await new AxeBuilder({page}).analyze()).violations).toEqual([]);
  await page.screenshot({path:test.info().outputPath("session-boundary-foreign-board.png")});
  await test.info().attach("session-boundary",{body:JSON.stringify({project_id:f.project_id,board_id:f.board_id,part_id:f.part_id,pending_id:f.pending_id,alternate_project_id:f.alternate_project_id,old_views_unmounted:true,lock_held_navigation_waited:true,failed_local_login_preserved_error:true,fresh_account_navigation:true,cross_account_replay_rejected:true,old_board_refused:true,accessibility:true,mobile_overflow:false,inference_used:false}),contentType:"application/json"});
});
