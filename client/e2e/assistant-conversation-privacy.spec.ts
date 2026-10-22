import { randomBytes, randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { AssistantSession } from "../lib/assistant-contracts";
import type { BoardEnvelope } from "../lib/contracts";

test("owner retention is selected before storage, edited explicitly and deletion clears another live tab", async ({ page, context, browser }) => {
  test.skip(process.env.PCB_E2E_INFERENCE_PAUSED !== "1", "Use server/tools/verify_browser_conversation_privacy.py to manage the idle local inference worker.");
  test.setTimeout(150_000);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const suffix = randomUUID().replaceAll("-", "");
  const account = { email: `privacy-${suffix}@example.com`, username: `privacy_${suffix.slice(0, 18)}`, display_name: "Conversation privacy QA", password: randomBytes(32).toString("base64url"), cookie_consent: true };
  expect((await page.request.post("/api/auth/register", { headers, data: account })).status()).toBe(201);
  const projectResponse = await page.request.post("/api/projects", { headers, data: { name: "Conversation privacy browser QA" } });
  expect(projectResponse.status()).toBe(201);
  const projectId = (await projectResponse.json()).project.project_id as string;
  const creation = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Private conversation fixture", width_nm: 60_000_000, height_nm: 40_000_000 } });
  expect(creation.status()).toBe(201);
  const board = await creation.json() as BoardEnvelope;
  const editor = `/projects/${projectId}/boards/${board.board_id}`;
  const marker = "Private retention QA "+suffix;
  let other: Awaited<ReturnType<typeof context.newPage>> | undefined;
  let releaseDelayed!: () => void;
  let notifyQueued!: () => void;
  const release = new Promise<void>(resolve => { releaseDelayed = resolve; });
  const queuedOnServer = new Promise<void>(resolve => { notifyQueued = resolve; });
  let delayedStatus = 0;
  let delayedRoute: string | undefined;
  try {
    await page.goto(editor);
    await expect(page.locator("canvas").first()).toBeVisible();
    await page.getByRole("tab", { name: "Assistant", exact: true }).click();
    const panel = page.getByRole("region", { name: "Board assistant", exact: true });
    const caps = await (await page.request.get("/api/assistant/capabilities")).json();
    const period = panel.getByRole("spinbutton", { name: "New conversation retention (days)", exact: true });
    await expect(period).toHaveValue(String(caps.retention_policy.default_days));
    await period.fill("1");
    await panel.getByRole("checkbox").check();
    await panel.getByLabel("Ask about this board", { exact: true }).fill(marker);
    const created = page.waitForResponse(response => response.url().endsWith("/api/assistant/sessions") && response.request().method() === "POST");
    const posted = page.waitForResponse(response => response.url().endsWith("/messages") && response.request().method() === "POST");
    await panel.getByRole("button", { name: "Ask assistant", exact: true }).click();
    const sessionResponse = await created;
    expect(sessionResponse.status()).toBe(201);
    expect(sessionResponse.request().postDataJSON().retention_days).toBe(1);
    const session = await sessionResponse.json() as AssistantSession;
    expect(session.retention_days).toBe(1);
    expect((await posted).status()).toBe(202);
    await expect(panel.locator("summary").filter({ hasText: marker })).toBeVisible();
    other = await context.newPage();
    await other.goto(editor);
    await other.getByRole("tab", { name: "Assistant", exact: true }).click();
    const otherPanel = other.getByRole("region", { name: "Board assistant", exact: true });
    await expect(otherPanel.locator("summary").filter({ hasText: marker })).toBeVisible();
    await panel.getByRole("button", { name: "Conversation privacy", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Conversation privacy", exact: true });
    await expect(dialog.getByRole("spinbutton", { name: "Keep after activity (days)", exact: true })).toHaveValue("1");
    const selectedDays = Math.min(7, caps.retention_policy.max_days);
    await dialog.getByRole("spinbutton", { name: "Keep after activity (days)", exact: true }).fill(String(selectedDays));
    await dialog.getByRole("button", { name: "Save retention", exact: true }).click();
    await expect(dialog.getByRole("status")).toHaveText("Retention updated.");
    expect((await (await page.request.get(`/api/assistant/sessions/${session.session_id}/retention`)).json()).retention_days).toBe(selectedDays);
    expect((await new AxeBuilder({ page }).include('[aria-label="Conversation privacy"]').analyze()).violations).toEqual([]);
    await page.screenshot({ path: test.info().outputPath("owner-conversation-policy.png") });
    const foreign = await browser.newContext({ baseURL: origin });
    try {
      expect((await foreign.request.post("/api/auth/register", { headers, data: { ...account, email: `other-${suffix}@example.com`, username: `other_${suffix.slice(0, 18)}` } })).status()).toBe(201);
      expect((await foreign.request.get(`/api/assistant/sessions/${session.session_id}/retention`)).status()).toBe(404);
      expect((await foreign.request.post(`/api/assistant/sessions/${session.session_id}/retention`, { headers, data: { days: 1 } })).status()).toBe(404);
    } finally { await foreign.close(); }
    expect((await page.request.post(`/api/assistant/sessions/${session.session_id}/delete`, { headers: { Origin: "https://foreign.example" }, data: { acknowledge: true } })).status()).toBe(403);
    await dialog.getByRole("button", { name: "Close conversation privacy", exact: true }).click();
    await panel.getByRole("button", { name: "Stop", exact: true }).click();
    const delayedMarker = marker+" delayed";
    await panel.getByLabel("Ask about this board", { exact: true }).fill(delayedMarker);
    await expect(panel.getByRole("button", { name: "Ask assistant", exact: true })).toBeEnabled();
    // Execute the genuine request on the server, then delay only delivery of
    // its actual response. No model or server response body is manufactured.
    delayedRoute = `**/api/assistant/sessions/${session.session_id}/messages`;
    await page.route(delayedRoute, async route => {
      const actual = await route.fetch();
      delayedStatus = actual.status(); notifyQueued();
      await release;
      await route.fulfill({ response: actual });
    });
    const delayedPosted = page.waitForResponse(response => response.url().endsWith(`/sessions/${session.session_id}/messages`) && response.request().method() === "POST");
    await panel.getByRole("button", { name: "Ask assistant", exact: true }).click();
    await queuedOnServer;
    expect(delayedStatus).toBe(202);
    await expect(otherPanel.locator("summary").filter({ hasText: delayedMarker })).toBeVisible();
    await otherPanel.getByRole("button", { name: "Conversation privacy", exact: true }).click();
    const deletionDialog = other.getByRole("dialog", { name: "Conversation privacy", exact: true });
    await other.setViewportSize({ width: 390, height: 844 });
    await deletionDialog.getByRole("button", { name: "Delete conversation", exact: true }).click();
    await expect(deletionDialog.getByRole("region", { name: "Confirm conversation deletion", exact: true })).toBeVisible();
    await deletionDialog.getByRole("button", { name: "Keep conversation", exact: true }).click();
    await expect(deletionDialog.getByRole("button", { name: "Delete conversation permanently", exact: true })).toHaveCount(0);
    await deletionDialog.getByRole("button", { name: "Delete conversation", exact: true }).click();
    const confirmation = deletionDialog.getByRole("button", { name: "Delete conversation permanently", exact: true });
    await confirmation.focus();
    await expect(confirmation).toBeFocused();
    expect((await new AxeBuilder({ page: other }).include('[aria-label="Conversation privacy"]').analyze()).violations).toEqual([]);
    await other.screenshot({ path: test.info().outputPath("review-conversation-deletion-narrow.png") });
    const deleted = other.waitForResponse(response => response.url().endsWith(`/sessions/${session.session_id}/delete`) && response.request().method() === "POST");
    await confirmation.click();
    expect((await deleted).status()).toBe(202);
    await expect(deletionDialog).not.toBeVisible();
    await expect(panel.getByRole("button", { name: "Conversation privacy", exact: true })).toHaveCount(0);
    releaseDelayed();
    expect((await delayedPosted).status()).toBe(202);
    await expect(panel.locator(".pcb-assistant-turn")).toHaveCount(0);
    await expect(panel.getByLabel("Ask about this board", { exact: true })).toHaveValue("");
    await expect(panel.getByRole("checkbox")).not.toBeChecked();
    await expect(otherPanel.getByText(marker, { exact: true })).toHaveCount(0);
    await expect(otherPanel.getByRole("button", { name: "Conversation privacy", exact: true })).toHaveCount(0);
    await expect(otherPanel.getByRole("checkbox")).not.toBeChecked();
    expect((await page.request.get(`/api/assistant/sessions/${session.session_id}`)).status()).toBe(404);
    expect((await (await page.request.get(`/api/assistant/boards/${board.board_id}/sessions`)).json()).sessions).toEqual([]);
    await page.reload();
    await page.getByRole("tab", { name: "Assistant", exact: true }).click();
    await expect(page.getByText(marker, { exact: true })).toHaveCount(0);
    await test.info().attach("privacy-report", { contentType: "application/json", body: JSON.stringify({ boardId: board.board_id, sessionId: session.session_id, initialDays: 1, chosenDays: selectedDays, deletionRequested: true, liveOtherTabCleared: true, delayedRealResponseDiscarded: true, inferenceUsed: false }, null, 2) });
  } finally {
    releaseDelayed();
    if (delayedRoute) await page.unroute(delayedRoute);
    // Cancel only this test's own stored conversations before the worker resumes.
    const response = await page.request.get(`/api/assistant/boards/${board.board_id}/sessions`);
    if (response.ok()) {
      const sessions = (await response.json()).sessions as AssistantSession[];
      for (const session of sessions) await page.request.post(`/api/assistant/sessions/${session.session_id}/delete`, { headers, data: { acknowledge: true } });
    }
    await other?.close();
  }
});
