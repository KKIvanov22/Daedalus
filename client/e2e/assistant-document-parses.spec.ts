import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

type Fixture = { board_id: string; project_id: string; document_id: string; email: string; password: string; phase: "queued" | "completed"; pdf_sha256?: string; first_text_page?: number; first_text_sha256?: string; later_page?: number };
const fixture: Fixture | null = process.env.PCB_E2E_PARSE_JOBS ? JSON.parse(process.env.PCB_E2E_PARSE_JOBS) : null;

async function open(page: Page) {
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login", { headers: { Origin: origin }, data: { email: fixture!.email, password: fixture!.password, cookie_consent: true } })).status()).toBe(200);
  await page.goto(`/projects/${fixture!.project_id}/boards/${fixture!.board_id}`);
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Project document library", exact: true });
  await dialog.getByRole("button", { name: `Inspect document ${fixture!.document_id}`, exact: true }).click();
  return dialog;
}

test("queued extraction retains its committed request across lost delivery and cancels", async ({ page }) => {
  test.skip(fixture?.phase !== "queued", "Run verify_parse_jobs.py --browser with an initially idle parser.");
  const dialog = await open(page);
  const extraction = dialog.getByRole("region", { name: "Page extraction", exact: true });
  await extraction.getByRole("combobox", { name: "Pages to extract", exact: true }).selectOption("selected");
  await extraction.getByLabel("Page numbers or ranges", { exact: true }).fill("1");
  let id = "", intent = "";
  const path = `**/api/assistant/documents/${fixture!.document_id}/parses`;
  await page.route(path, async route => {
    if (route.request().method() !== "POST") { await route.continue(); return; }
    const actual = await route.fetch();
    expect(actual.status()).toBe(202);
    id = (await actual.json()).parse_id;
    intent = route.request().postDataJSON().client_request_id;
    await route.abort("failed");
  }, { times: 1 });
  await extraction.getByRole("button", { name: "Extract pages", exact: true }).click();
  await expect(extraction.getByRole("alert")).toBeVisible();
  expect(id).toBeTruthy();
  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  await dialog.getByRole("button", { name: `Inspect document ${fixture!.document_id}`, exact: true }).click();
  await expect(extraction.getByRole("combobox", { name: "Pages to extract", exact: true })).toHaveValue("selected");
  await expect(extraction.getByLabel("Page numbers or ranges", { exact: true })).toHaveValue("1");
  const retry = page.waitForResponse(response => response.url().endsWith(`/documents/${fixture!.document_id}/parses`) && response.request().method() === "POST");
  await extraction.getByRole("button", { name: "Retry saved extraction", exact: true }).click();
  const response = await retry;
  expect(response.status()).toBe(202);
  expect(response.request().postDataJSON().client_request_id).toBe(intent);
  expect((await response.json()).parse_id).toBe(id);
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith("pcb-assistant-command-recovery-v1:")))).toEqual([]);
  const inspection = extraction.getByRole("region", { name: "Extraction inspection", exact: true });
  await inspection.getByRole("button", { name: "Cancel extraction", exact: true }).click();
  await expect(inspection.getByRole("status")).toHaveText("Extraction cancelled.");
  await expect(inspection.getByRole("heading", { name: "Extraction inspection", exact: true })).toBeFocused();
  await expect(inspection.getByRole("status")).toBeInViewport();
  await inspection.getByRole("button", { name: "Load extraction audit", exact: true }).click();
  await expect(inspection.getByRole("listitem").filter({ hasText: "cancelled" })).toHaveCount(1);
  expect((await new AxeBuilder({ page }).include('[aria-labelledby="document-library-heading"]').analyze()).violations).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("extraction-cancelled.png") });
  await test.info().attach("document-parse-queued", { body: JSON.stringify({ parse_id: id, reused_intent: true, cancelled: true, inference_used: false }), contentType: "application/json" });
});

test("real extraction exposes retained source pages and rejects delivery corruption", async ({ page }) => {
  test.skip(fixture?.phase !== "completed", "Run verify_parse_jobs.py --browser for actual retained PDF input.");
  test.setTimeout(150_000);
  const dialog = await open(page);
  const extraction = dialog.getByRole("region", { name: "Page extraction", exact: true });
  await extraction.getByRole("combobox", { name: "Pages to extract", exact: true }).selectOption("all");
  const creation = page.waitForResponse(response => response.url().endsWith(`/documents/${fixture!.document_id}/parses`) && response.request().method() === "POST");
  await extraction.getByRole("button", { name: "Extract pages", exact: true }).click();
  const created = await creation;
  expect(created.status()).toBe(202);
  const id = (await created.json()).parse_id as string;
  const inspection = extraction.getByRole("region", { name: "Extraction inspection", exact: true });
  await expect(inspection.getByText("completed", { exact: true })).toBeVisible({ timeout: 90_000 });
  await expect(inspection.getByText(fixture!.pdf_sha256!, { exact: true })).toBeVisible();
  let selectedPage = fixture!.first_text_page!;
  await inspection.getByRole("button", { name: `Read page ${selectedPage}`, exact: true }).click();
  async function checkText() {
    const actual = await page.request.get(`/api/assistant/document-parses/${id}/pages/${selectedPage}?offset=0&limit=8000`);
    expect(actual.status()).toBe(200);
    const window = await actual.json();
    await expect(inspection.getByLabel(`Extracted text for page ${selectedPage}`, { exact: true })).toHaveText(window.text);
    return window;
  }
  expect((await checkText()).text_sha256).toBe(fixture!.first_text_sha256);
  if (fixture!.later_page) {
    await inspection.getByRole("button", { name: "Later pages", exact: true }).click();
    selectedPage = fixture!.later_page;
    await inspection.getByRole("button", { name: `Read page ${selectedPage}`, exact: true }).click();
    await checkText();
  }
  await page.route(`**/api/assistant/document-parses/${id}/pages/${selectedPage}?*`, async route => {
    const actual = await route.fetch();
    expect(actual.status()).toBe(200);
    const window = await actual.json();
    await route.fulfill({ response: actual, json: { ...window, text: window.text + "DELIVERY_CORRUPTION_QA" } });
  }, { times: 1 });
  await inspection.getByRole("button", { name: "Refresh page text", exact: true }).click();
  await expect(inspection.getByRole("alert")).toHaveText("Page text does not match its saved extraction identity.");
  await inspection.getByRole("button", { name: "Refresh page text", exact: true }).click();
  await expect(inspection.getByRole("alert")).toHaveCount(0);
  const reviewed = await checkText();
  const sourceHeading = inspection.getByRole("heading", { name: `Source page ${selectedPage}`, exact: true });
  await sourceHeading.evaluate(node => node.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: test.info().outputPath("source-page-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  expect((await new AxeBuilder({ page }).include('[aria-labelledby="document-library-heading"]').analyze()).violations).toEqual([]);
  await sourceHeading.evaluate(node => node.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: test.info().outputPath("source-page-mobile.png") });
  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  await dialog.getByRole("button", { name: `Inspect document ${fixture!.document_id}`, exact: true }).click();
  await expect(extraction.getByRole("button", { name: `Inspect extraction ${id}`, exact: true })).toBeVisible();
  await test.info().attach("document-parse-completed", { body: JSON.stringify({ parse_id: id, pdf_sha256: fixture!.pdf_sha256, page: selectedPage, text_sha256: reviewed.text_sha256, specifications_verified: false, inference_used: false }), contentType: "application/json" });
});
