import AxeBuilder from "@axe-core/playwright";
import { expect,test } from "@playwright/test";
import type { AssistantEvidence,AssistantHistory } from "../lib/assistant-contracts";
import type { CatalogReviewContent } from "../lib/assistant-catalog-contracts";

test("real catalog tool evidence opens exact source pins and rejects mismatched delivery",async({page})=>{
  test.skip(!process.env.PCB_E2E_CATALOG_TOOLS,"Use verify_catalog.py --browser-catalog-tools for actual source/tool evidence without inference.");
  test.setTimeout(180_000);
  const f=JSON.parse(process.env.PCB_E2E_CATALOG_TOOLS!) as {board_id:string;project_id:string;part_id:string;session_id:string;message_id:string;rev:number;pinned_revision_id:string;pinned_sha256:string;content:CatalogReviewContent;quantity:{key:string};model_backed?:boolean;comparison_identity?:CatalogReviewContent["identity"];comparison_candidates?:{part_id:string;revision_id:string}[];email:string;password:string};
  const origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  const path=`/api/assistant/sessions/${f.session_id}`,evidencePath=`${path}/messages/${f.message_id}/evidence`;
  const history=await(await page.request.get(path)).json() as AssistantHistory;
  const turn=history.messages.find(item=>item.message_id===f.message_id)!;
  expect(turn.status).toBe(f.model_backed ? "completed" : "cancelled");if(!f.model_backed) expect(turn.response).toBeNull();
  const actual=await(await page.request.get(evidencePath)).json() as {runs:AssistantEvidence[]};
  expect(actual.runs.some(item=>item.tool==="get_component_specs")).toBe(true);
  expect(actual.runs.some(item=>item.tool==="search_component_catalog")).toBe(true);
  if(!f.model_backed) expect(actual.runs.filter(item=>item.tool==="get_component_spec_detail").length).toBeGreaterThan(1);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  const panel=page.getByRole("region",{name:"Board assistant",exact:true});
  await panel.getByRole("combobox",{name:"Assistant conversation",exact:true}).selectOption(f.session_id);
  const card=panel.locator(`[data-message-id="${f.message_id}"]`);
  const evidence=page.getByRole("dialog",{name:"Assistant evidence inspector",exact:true});
  const catalog=page.getByRole("dialog",{name:"Project component catalog",exact:true});
  async function requestEvidence(tool="get component specs") {
    if(f.model_backed) {
      const run=actual.runs.find(item=>item.tool===tool.replaceAll(" ","_") && turn.response!.evidence_ids.includes(item.call_id) && Array.isArray(item.result.data.catalog_records) && item.result.data.catalog_records.length)!;
      expect(run).toBeTruthy();await card.getByRole("button",{name:run.call_id,exact:true}).click();
    } else await card.getByRole("button",{name:"Inspect tool evidence",exact:true}).click();
  }
  async function inspect(tool="get component specs",comparison=false) {
    await requestEvidence(tool);
    const article=evidence.locator("article").filter({has:page.getByRole("heading",{name:tool,exact:true})});
    const identity=comparison?f.comparison_identity!:f.content.identity;
    await article.getByRole("button",{name:`Inspect catalog review ${identity.mpn} version 1 · ${identity.manufacturer} · ${identity.package}`,exact:true}).click();
  }
  if(f.comparison_candidates){
    await page.setViewportSize({width:390,height:844});
    await requestEvidence("compare component specs");
    const comparisonEvidence=evidence.locator("article").filter({has:page.getByRole("heading",{name:"compare component specs",exact:true})});
    for(const identity of [f.content.identity,f.comparison_identity!]){
      await expect(comparisonEvidence.getByRole("button",{name:`Inspect catalog review ${identity.mpn} version 1 · ${identity.manufacturer} · ${identity.package}`,exact:true})).toBeVisible();
    }
    expect(await evidence.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
    expect((await new AxeBuilder({page}).include('.pcb-assistant-evidence-dialog').analyze()).violations).toEqual([]);
    await page.screenshot({path:test.info().outputPath("catalog-comparison-evidence-mobile.png")});
    await evidence.getByRole("button",{name:"Close evidence",exact:true}).click();
    await page.setViewportSize({width:1280,height:720});
  }
  await inspect();
  await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toBeFocused();
  const quantity=f.content.attributes.find(item=>item.key===f.quantity.key)!;
  await expect(catalog.getByText(`${quantity.value} ${quantity.kind==="quantity"?quantity.unit:""}`,{exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  expect(await catalog.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  expect((await new AxeBuilder({page}).include('[aria-labelledby="catalog-library-heading"]').analyze()).violations).toEqual([]);
  await page.screenshot({path:test.info().outputPath("catalog-tool-pin-mobile.png")});
  await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  await page.setViewportSize({width:1280,height:720});
  await inspect("search component catalog");
  await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toBeFocused();
  await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  if(f.comparison_candidates){
    expect(actual.runs.some(item=>item.tool==="compare_component_specs"&&(!f.model_backed||turn.response!.evidence_ids.includes(item.call_id)))).toBe(true);
    for(const comparison of [false,true]){
      await inspect("compare component specs",comparison);
      await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toBeFocused();
      const part=comparison?f.comparison_candidates![1].part_id:f.part_id;
      await expect(catalog.getByRole("button",{name:`Inspect catalog part ${part}`,exact:true})).toHaveAttribute("aria-pressed","true");
      await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
    }
  }
  // Corrupt only a genuine evidence response's delivered pin. The saved tool
  // trace and canonical source record remain untouched.
  await page.route(`**${evidencePath}*`,async route=>{
    const response=await route.fetch();expect(response.status()).toBe(200);
    const body=await response.json() as {runs:AssistantEvidence[]};
    const run=body.runs.find(item=>item.tool==="get_component_specs")!;
    (run.result.data.catalog_records as {sha256:string}[])[0].sha256="0".repeat(64);
    await route.fulfill({response,json:body});
  },{times:1});
  await inspect();
  await expect(catalog.getByRole("alert").filter({hasText:"does not match its cited evidence pin and project"})).toBeVisible();
  await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toHaveCount(0);
  await expect(catalog.getByRole("button",{name:"Withdraw current review",exact:true})).toHaveCount(0);
  await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  await inspect();
  await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toBeFocused();
  await catalog.getByRole("textbox",{name:"Withdrawal reason",exact:true}).fill("Explicit source-tool evidence QA: current claims withdrawn, original tool pin remains historical.");
  await catalog.getByRole("button",{name:"Withdraw current review",exact:true}).click();
  await expect(catalog.getByRole("heading",{name:"Review version 2",exact:true})).toBeVisible();
  await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  await inspect();
  await expect(catalog.getByRole("heading",{name:"Review version 1",exact:true})).toBeFocused();
  await expect(catalog.getByText("Historical review selected.",{exact:false})).toBeVisible();
  await expect(catalog.getByText("Current catalog state:",{exact:false})).toContainText("withdrawn");
  await page.screenshot({path:test.info().outputPath("catalog-tool-historical-pin.png")});
  await catalog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  let release!:()=>void,captured!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;}),held=new Promise<void>(resolve=>{captured=resolve;});
  await page.route(`**${evidencePath}*`,async route=>{const response=await route.fetch();expect(response.status()).toBe(200);captured();await gate;await route.fulfill({response});},{times:1});
  try {
    await requestEvidence();await held;
    await panel.getByRole("button",{name:"New conversation",exact:true}).click();
    const delivered=page.waitForResponse(response=>new URL(response.url()).pathname.endsWith(`/messages/${f.message_id}/evidence`));
    release();await delivered;
    await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    await expect(evidence).not.toBeVisible();await expect(catalog).not.toBeVisible();
  } finally {release();}
  await test.info().attach("catalog-tools",{body:JSON.stringify({board_id:f.board_id,session_id:f.session_id,message_id:f.message_id,part_id:f.part_id,pinned_revision_id:f.pinned_revision_id,pinned_sha256:f.pinned_sha256,actual_tool_runs:actual.runs.length,comparison_pins_inspected:Boolean(f.comparison_candidates),mismatched_pin_rejected:true,historical_pin_inspected:true,delayed_old_evidence_discarded:true,inference_used:Boolean(f.model_backed)}),contentType:"application/json"});
});
