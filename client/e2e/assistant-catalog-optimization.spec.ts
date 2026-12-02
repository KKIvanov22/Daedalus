import AxeBuilder from "@axe-core/playwright";
import { expect,test } from "@playwright/test";
import type { CatalogReviewContent } from "../lib/assistant-catalog-contracts";

type Fixture={project_id:string;board_id:string;part_id:string;variant_part_id:string;optimization_candidates:{manufacturer:string;mpn:string;package:string;version:number}[];optimization_path:string;content:CatalogReviewContent;quantity:{key:string;target_unit:string;expected_value:string};text_case:{key:string;value:string;condition_key:string;condition_value:string};email:string;password:string};
const configured=process.env.PCB_E2E_CATALOG_OPTIMIZE;
const fixture=configured?JSON.parse(configured) as Fixture:null;

test("multi-case optimization keeps exact pins and unknown source claims visible",async({page})=>{
  test.skip(!fixture,"Run verify_catalog.py --browser-optimize-only with the explicit publisher source case.");
  test.setTimeout(180_000);
  const f=fixture!,origin=new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login",{headers:{Origin:origin},data:{email:f.email,password:f.password,cookie_consent:true}})).status()).toBe(200);
  await page.goto(`/projects/${f.project_id}/boards/${f.board_id}`);
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab",{name:"Assistant",exact:true}).click();
  await page.getByRole("button",{name:"Catalog",exact:true}).click();
  const dialog=page.getByRole("dialog",{name:"Project component catalog",exact:true});
  await dialog.getByRole("button",{name:"Evaluate alternatives across conditions",exact:true}).click();
  const panel=dialog.getByRole("region",{name:"Evaluate component alternatives",exact:true});
  await expect(panel.getByRole("heading",{name:"Evaluate component alternatives",exact:true})).toBeFocused();
  const path=`/api/assistant/boards/${f.board_id}/catalog/optimize`;
  expect((await page.request.get(path)).status()).toBe(404);
  expect((await page.request.post(path,{headers:{Origin:"https://foreign.invalid"},data:{}})).status()).toBe(403);
  expect((await page.request.post(path,{headers:{Origin:origin},data:{padding:"x".repeat(128*1024)}})).status()).toBe(413);
  const filter=panel.getByRole("textbox",{name:"Exact MPN filter (optional)",exact:true});
  await filter.fill(f.content.identity.mpn.toLowerCase());
  await expect(panel.getByText("No current reviewed identities match this filter and page.",{exact:true})).toBeVisible();
  await filter.fill(f.content.identity.mpn);
  for(const candidate of f.optimization_candidates){
    await panel.getByRole("button",{name:`Add exact candidate ${candidate.manufacturer} ${candidate.mpn} ${candidate.package} version ${candidate.version}`,exact:true}).click();
  }

  const pinCount=f.content.attributes.find(item=>item.key==="pin_count");
  const textClaim=f.content.attributes.find(item=>item.key===f.text_case.key);
  expect(pinCount?.kind).toBe("quantity");expect(textClaim?.kind).toBe("text");
  if(pinCount?.kind!=="quantity"||textClaim?.kind!=="text")throw new Error("The explicit publisher source control does not contain its declared optimization claims.");
  const scenario=(number:number)=>panel.getByRole("group",{name:`Condition case ${number}`,exact:true});
  const condition=(number:number,index:number)=>scenario(number).getByRole("group",{name:`Case ${number} condition ${index}`,exact:true});
  const constraint=(number:number)=>scenario(number).getByRole("group",{name:"Constraint 1",exact:true});
  const objective=(number:number)=>scenario(number).getByRole("group",{name:"Objective 1",exact:true});

  for(const number of [1,2]){
    await scenario(number).getByRole("button",{name:`Add case ${number} text condition`,exact:true}).click();
  }
  await condition(1,1).getByRole("textbox",{name:"Case 1 condition key",exact:true}).fill(pinCount.conditions[0].key);
  await condition(1,1).getByRole("textbox",{name:"Case 1 condition value",exact:true}).fill(pinCount.conditions[0].value);
  await condition(2,1).getByRole("textbox",{name:"Case 2 condition key",exact:true}).fill(f.text_case.condition_key);
  await condition(2,1).getByRole("textbox",{name:"Case 2 condition value",exact:true}).fill(f.text_case.condition_value);

  await constraint(1).getByRole("textbox",{name:"Constraint source key",exact:true}).fill(pinCount.key);
  await constraint(1).getByRole("combobox",{name:"Constraint rating",exact:true}).selectOption(pinCount.rating_kind);
  await constraint(1).getByRole("combobox",{name:"Constraint bound",exact:true}).selectOption(pinCount.bound);
  await constraint(1).getByRole("combobox",{name:"Constraint relation",exact:true}).selectOption("eq");
  await constraint(1).getByRole("textbox",{name:"Constraint target value",exact:true}).fill(pinCount.value);
  await constraint(1).getByRole("combobox",{name:"Constraint target unit",exact:true}).selectOption(pinCount.unit);
  await objective(1).getByRole("textbox",{name:"Objective source key",exact:true}).fill(pinCount.key);
  await objective(1).getByRole("combobox",{name:"Objective rating",exact:true}).selectOption(pinCount.rating_kind);
  await objective(1).getByRole("combobox",{name:"Objective bound",exact:true}).selectOption(pinCount.bound);

  await constraint(2).getByRole("combobox",{name:"Constraint value type",exact:true}).selectOption("text");
  await constraint(2).getByRole("textbox",{name:"Constraint source key",exact:true}).fill(textClaim.key);
  await constraint(2).getByRole("textbox",{name:"Exact source text",exact:true}).fill(textClaim.value);
  await objective(2).getByRole("textbox",{name:"Objective source key",exact:true}).fill(pinCount.key);
  await objective(2).getByRole("combobox",{name:"Objective rating",exact:true}).selectOption(pinCount.rating_kind);
  await objective(2).getByRole("combobox",{name:"Objective bound",exact:true}).selectOption(pinCount.bound);

  const run=panel.getByRole("button",{name:"Evaluate alternatives",exact:true});
  await expect(run).toBeEnabled();
  await run.click();
  const result=panel.getByRole("region",{name:"Alternative analysis: insufficient evidence",exact:true});
  await expect(result.getByRole("heading",{name:"Alternative analysis: insufficient evidence",exact:true})).toBeFocused();
  await expect(result.getByText(/No robust frontier was established because one or more requested source claims are unknown or incomplete\./,{exact:false})).toBeVisible();
  await expect(result.getByText(/pin_count: matched/i)).toHaveCount(1);
  await expect(result.getByText(/pin_count: declared missing/i)).toHaveCount(2);
  await expect(result.getByText(/pin_count: scope not reviewed/i)).toHaveCount(1);
  await expect(result.getByRole("button",{name:"Inspect exact source review",exact:true})).toHaveCount(4);
  await page.setViewportSize({width:390,height:844});
  expect(await dialog.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  expect((await new AxeBuilder({page}).include('[aria-labelledby="catalog-library-heading"]').analyze()).violations).toEqual([]);
  await page.screenshot({path:test.info().outputPath("catalog-optimization-mobile.png")});
  await page.setViewportSize({width:1280,height:720});

  await scenario(1).getByRole("textbox",{name:"Condition case 1 label",exact:true}).fill("Updated source review case");
  await expect(result).toHaveCount(0);
  await page.route(`**${path}`,async route=>{const actual=await route.fetch();expect(actual.status()).toBe(200);await route.abort("failed");},{times:1});
  await run.click();
  await expect(panel.getByRole("alert")).toBeVisible();
  await expect(result).toHaveCount(0);
  await run.click();
  await expect(panel.getByRole("region",{name:"Alternative analysis: insufficient evidence",exact:true})).toBeVisible();
  await panel.getByRole("button",{name:"Inspect exact source review",exact:true}).first().click();
  await expect(dialog.getByRole("heading",{name:/Review version/})).toBeFocused();
  await dialog.getByRole("button",{name:"Close component catalog",exact:true}).click();
  await test.info().attach("catalog-optimization",{body:JSON.stringify({project_id:f.project_id,board_id:f.board_id,source_backed_controls:true,multiple_complete_condition_cases:true,exact_current_head_pins:true,explicit_constraints:true,numeric_objectives:true,unknown_claims_visible:true,frontier_withheld:true,delivery_failure_recovered:true,source_review_opened:true,mobile_overflow:false,accessibility:true,inference_used:false}),contentType:"application/json"});
});
