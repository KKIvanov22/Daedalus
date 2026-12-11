import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

type Fixture = { board_id: string; project_id: string; source_id: string; url: string; email: string; password: string; phase: "queued" | "completed" };
const configured = process.env.PCB_E2E_DOCUMENT_LIBRARY;
const fixture = configured ? JSON.parse(configured) as Fixture : null;

async function library(page: Page) {
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.post("/api/auth/login", { headers: { Origin: origin }, data: { email: fixture!.email, password: fixture!.password, cookie_consent: true } })).status()).toBe(200);
  await page.goto(`/projects/${fixture!.project_id}/boards/${fixture!.board_id}`);
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Project document library", exact: true });
  await dialog.getByLabel("Approved source", { exact: true }).selectOption(fixture!.source_id);
  await dialog.getByLabel("PDF source URL", { exact: true }).fill(fixture!.url);
  return dialog;
}

test("queued document UI retries its saved intent after lost delivery and cancels it", async ({ page }) => {
  test.skip(fixture?.phase !== "queued", "Use verify_document_jobs.py --browser-library to manage an idle document worker.");
  const dialog = await library(page);
  const path = `**/api/assistant/boards/${fixture!.board_id}/documents`;
  let committedId = "", intentId = "";
  await page.route(path, async route => {
    if (route.request().method() !== "POST") { await route.continue(); return; }
    const actual = await route.fetch();
    expect(actual.status()).toBe(202);
    committedId = (await actual.json()).document_id;
    intentId = route.request().postDataJSON().client_request_id;
    // The server really committed the job. Only delivery to the caller fails.
    await route.abort("failed");
  }, { times: 1 });
  await dialog.getByRole("button", { name: "Retrieve PDF", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("Retry unchanged input");
  expect(committedId).toBeTruthy();
  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  const retried = page.waitForResponse(response => response.url().endsWith(`/boards/${fixture!.board_id}/documents`) && response.request().method() === "POST");
  await dialog.getByRole("button", { name: "Retry saved retrieval", exact: true }).click();
  const response = await retried;
  expect(response.status()).toBe(202);
  expect(response.request().postDataJSON().client_request_id).toBe(intentId);
  expect((await response.json()).document_id).toBe(committedId);
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith("pcb-assistant-command-recovery-v1:")))).toEqual([]);
  const detail = dialog.getByRole("region", { name: "Document inspection", exact: true });
  await expect(detail.getByRole("heading", { name: "Document inspection", exact: true })).toBeFocused();
  await detail.getByRole("button", { name: "Cancel retrieval", exact: true }).click();
  await expect(detail.getByRole("status")).toHaveText("Retrieval cancelled.");
  await expect(detail.getByRole("heading", { name: "Document inspection", exact: true })).toBeFocused();
  await expect(detail.getByRole("status")).toBeInViewport();
  await detail.getByRole("button", { name: "Load audit events", exact: true }).click();
  await expect(detail.getByRole("listitem").filter({ hasText: "cancelled" })).toHaveCount(1);
  expect((await new AxeBuilder({ page }).include('[aria-labelledby="document-library-heading"]').analyze()).violations).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("document-cancelled.png") });
  await test.info().attach("document-library-cancel", { body: JSON.stringify({ document_id: committedId, retry_reused_intent: true, cancelled: true, inference_used: false }), contentType: "application/json" });
});

test("completed document UI retrieves a real PDF, preserves its receipt and downloads exact bytes", async ({ page }) => {
  test.skip(fixture?.phase !== "completed", "Use verify_document_jobs.py --browser-library for real retrieval input.");
  test.setTimeout(150_000);
  const dialog = await library(page);
  const created = page.waitForResponse(response => response.url().endsWith(`/boards/${fixture!.board_id}/documents`) && response.request().method() === "POST");
  await dialog.getByRole("button", { name: "Retrieve PDF", exact: true }).click();
  const creation = await created;
  expect(creation.status()).toBe(202);
  const id = (await creation.json()).document_id as string;
  const detail = dialog.getByRole("region", { name: "Document inspection", exact: true });
  await expect(detail.getByRole("heading", { name: "Document inspection", exact: true })).toBeFocused();
  await expect(detail.getByText("completed", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(detail.getByText("Unparsed PDF", { exact: false })).toBeVisible();
  await expect(detail.getByText("uploaded", { exact: true })).toBeVisible({ timeout: 90_000 });
  const saved = await (await page.request.get(`/api/assistant/documents/${id}`)).json();
  expect(saved.receipt.status).toBe("unparsed");
  await expect(detail.getByText(saved.sha256, { exact: true })).toBeVisible();
  // Deliberate delivery corruption tests the client receipt boundary. The
  // retained server object and its receipt are never modified.
  await page.route(`**/api/assistant/documents/${id}/artifact`, async route => {
    const actual = await route.fetch();
    expect(actual.status()).toBe(200);
    const corrupted = await actual.body(); corrupted[0] ^= 1;
    await route.fulfill({ response: actual, body: corrupted });
  }, { times: 1 });
  await detail.getByRole("button", { name: "Download retained PDF", exact: true }).click();
  await expect(detail.getByRole("alert")).toHaveText("The PDF does not match its saved retrieval receipt.");
  const downloading = page.waitForEvent("download");
  await detail.getByRole("button", { name: "Download retained PDF", exact: true }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toBe(`datasheet-${id}.pdf`);
  const bytes = await readFile((await download.path())!);
  expect(bytes.length).toBe(saved.size_bytes);
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(saved.sha256);
  await expect(detail.getByRole("status")).toHaveText("PDF downloaded. Its SHA-256 matches the saved receipt.");
  await detail.getByRole("button", { name: "Load audit events", exact: true }).click();
  await expect(detail.getByRole("listitem").filter({ hasText: "completed" })).toHaveCount(1);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  expect((await new AxeBuilder({ page }).include('[aria-labelledby="document-library-heading"]').analyze()).violations).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("document-receipt-mobile.png") });
  await dialog.getByRole("button", { name: "Close document library", exact: true }).click();
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  await dialog.getByRole("button", { name: "Refresh documents", exact: true }).click();
  await dialog.getByRole("button", { name: `Inspect document ${id}`, exact: true }).click();
  await expect(dialog.getByText(saved.sha256, { exact: true })).toBeVisible();
  await test.info().attach("document-library-completed", { body: JSON.stringify({ document_id: id, sha256: saved.sha256, size_bytes: saved.size_bytes, storage_status: saved.storage_status, specifications_verified: false, inference_used: false }), contentType: "application/json" });
});
