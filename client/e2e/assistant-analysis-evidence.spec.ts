import AxeBuilder from "@axe-core/playwright";
import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import type { AssistantEvidence, AssistantHistory } from "../lib/assistant-contracts";
import type { AnalysisJob, WaveformWindow } from "../lib/assistant-analysis-contracts";
import type { BoardEnvelope } from "../lib/contracts";

test("real retained tool evidence opens its exact analysis, waveform and historical inputs", async ({ page }) => {
  test.skip(!process.env.PCB_E2E_ANALYSIS_EVIDENCE, "Use the worker-managing verifier to create actual solver evidence without inference.");
  test.setTimeout(150_000);
  const fixture = JSON.parse(process.env.PCB_E2E_ANALYSIS_EVIDENCE!) as {
    board_id: string; project_id: string; rev: number; session_id: string; message_id: string; job_id: string;
    scenario_id: string; email: string; password: string; nets: Record<string, string>; parts: Record<string, string>;
  };
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const login = await page.request.post("/api/auth/login", { headers, data: { email: fixture.email, password: fixture.password, cookie_consent: true } });
  expect(login.status()).toBe(200);
  const path = `/api/assistant/sessions/${fixture.session_id}`;
  const history = await (await page.request.get(path)).json() as AssistantHistory;
  const turn = history.messages.find(row => row.message_id === fixture.message_id)!;
  expect(turn.status).toBe("cancelled"); expect(turn.response).toBeNull();
  const evidenceResponse = await page.request.get(`${path}/messages/${fixture.message_id}/evidence`);
  expect(evidenceResponse.status()).toBe(200);
  const runs = (await evidenceResponse.json()).runs as AssistantEvidence[];
  const navigable = runs.filter(row => ["run_spice", "get_analysis", "get_waveform_window"].includes(row.tool));
  expect(navigable.length).toBeGreaterThanOrEqual(3);
  expect(navigable.every(row => row.result.data.job_id === fixture.job_id)).toBe(true);
  const actualJob = await (await page.request.get(`/api/assistant/analyses/${fixture.job_id}`)).json() as AnalysisJob;
  expect(actualJob.status).toBe("completed");
  expect(actualJob.scenario_id).toBe(fixture.scenario_id);

  await page.goto(`/projects/${fixture.project_id}/boards/${fixture.board_id}`);
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  const panel = page.getByRole("region", { name: "Board assistant", exact: true });
  await panel.getByRole("combobox", { name: "Assistant conversation", exact: true }).selectOption(fixture.session_id);
  const card = panel.locator(`[data-message-id="${fixture.message_id}"]`);
  await expect(card).toHaveAttribute("data-message-status", "cancelled");
  const inspector = page.getByRole("dialog", { name: "Assistant evidence inspector", exact: true });
  const analyses = page.getByRole("dialog", { name: "Engineering analyses", exact: true });

  // All three genuine tool result types must lead to the same immutable job,
  // including reopening the same preferred job after the dialog was closed.
  for (const tool of ["run_spice", "get_analysis", "get_waveform_window"]) {
    await card.getByRole("button", { name: "Inspect tool evidence", exact: true }).click();
    await expect(inspector).toBeVisible();
    const article = inspector.getByRole("article").filter({ has: page.getByRole("heading", { name: tool.replaceAll("_", " "), exact: true }) }).last();
    await expect(article).toContainText(fixture.job_id);
    await article.getByRole("button", { name: "View analysis and waveforms", exact: true }).click();
    await expect(inspector).not.toBeVisible();
    await expect(analyses).toBeVisible();
    await expect(analyses.getByRole("button", { name: `Inspect OP ${fixture.job_id.slice(0, 8)}`, exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(analyses.getByRole("region", { name: "Selected analysis result", exact: true })).toContainText(`OP · revision ${fixture.rev} · completed`);
    await analyses.getByRole("button", { name: "Close analyses", exact: true }).click();
    await expect(panel.getByRole("button", { name: "Analyses", exact: true })).toBeFocused();
  }

  await card.getByRole("button", { name: "Inspect tool evidence", exact: true }).click();
  await inspector.getByRole("button", { name: "View analysis and waveforms", exact: true }).last().click();
  await analyses.getByRole("combobox", { name: "Waveform signal", exact: true }).selectOption({ label: "OUT (V)" });
  const waveformRead = page.waitForResponse(response => response.url().includes(`/analyses/${fixture.job_id}/window`) && response.request().method() === "POST");
  await analyses.getByRole("button", { name: "Load waveform window", exact: true }).click();
  const waveformResponse = await waveformRead; expect(waveformResponse.status()).toBe(200);
  const window = await waveformResponse.json() as WaveformWindow;
  expect(window.job_id).toBe(fixture.job_id); expect(window.id).toBe(fixture.nets.OUT);
  const actualSignal = actualJob.summary.signals!.find(row => row.id === fixture.nets.OUT)!;
  expect(window.points[0][1]).toBe(actualSignal.summary.min.value);
  await expect(analyses.getByRole("img", { name: "OUT: real waveform", exact: true })).toBeVisible();
  await analyses.getByText("Analysis audit trail", { exact: true }).click();
  await expect(analyses).toContainText("completed");
  await expect(analyses.getByRole("button", { name: "Refresh audit trail", exact: true })).toBeVisible();
  expect((await new AxeBuilder({ page }).include(".pcb-analysis-dialog[open]").analyze()).violations).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("analysis-from-real-evidence.png"), fullPage: true });
  await analyses.getByRole("button", { name: "Close analyses", exact: true }).click();

  // A real revision change must preserve inspection while preventing focus or
  // reruns of the historical result, even when current-only history is empty.
  const board = await (await page.request.get(`/api/boards/${fixture.board_id}`)).json() as BoardEnvelope;
  const commit = await page.request.post(`/api/boards/${fixture.board_id}/commits`, { headers, data: {
    base_revision_id: board.revision_id, client_commit_id: randomUUID(), operations: [{ operation_id: randomUUID(), operation_version: 1, type: "move_component", payload: { component_id: fixture.parts.R1, position: { x: 21_000_000, y: 11_000_000 } } }],
  } });
  expect(commit.status()).toBe(201);
  await page.reload();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "Inspect tool evidence", exact: true }).click();
  await inspector.getByRole("button", { name: "View analysis and waveforms", exact: true }).last().click();
  const selected = analyses.getByRole("region", { name: "Selected analysis result", exact: true });
  await expect(selected).toContainText(`Historical revision ${fixture.rev}.`);
  await expect(analyses).toContainText("No analyses in this history scope.");
  await expect(selected.getByRole("button", { name: "Focus OUT", exact: true })).toBeDisabled();
  await expect(selected.getByRole("button", { name: "Rerun selected analysis", exact: true })).toHaveCount(0);
  const inputs = selected.locator(".pcb-analysis-scenario-review");
  await inputs.getByText("Saved model inputs and assumptions: Explicit ideal RC", { exact: true }).click();
  await expect(inputs.getByText("Historical logical-pin IDs are preserved below. Current-board pin labels and connectivity have not been substituted into this earlier scenario.", { exact: true })).toBeVisible();
  await expect(inputs.getByRole("table")).toContainText("Explicit ideal QA primitive");
  await page.setViewportSize({ width: 390, height: 844 });
  expect((await new AxeBuilder({ page }).include(".pcb-analysis-dialog[open]").analyze()).violations).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("historical-evidence-narrow.png"), fullPage: true });
  await analyses.getByRole("button", { name: "Close analyses", exact: true }).click();
  await page.setViewportSize({ width: 1280, height: 720 });
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let captured!: () => void;
  const held = new Promise<void>(resolve => { captured = resolve; });
  const evidenceRoute = `**/api/assistant/sessions/${fixture.session_id}/messages/${fixture.message_id}/evidence`;
  await page.route(evidenceRoute, async route => {
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    captured();
    await gate;
    await route.fulfill({ response });
  });
  try {
    await card.getByRole("button", { name: "Inspect tool evidence", exact: true }).click();
    await held;
    await panel.getByRole("button", { name: "New conversation", exact: true }).click();
    const delivered = page.waitForResponse(response => response.url().endsWith(`/messages/${fixture.message_id}/evidence`));
    release(); await delivered;
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    await expect(inspector).not.toBeVisible();
    await expect(panel.getByRole("combobox", { name: "Assistant conversation", exact: true })).toHaveValue("");
  } finally { release(); await page.unroute(evidenceRoute); }
  await test.info().attach("evidence-navigation", { body: JSON.stringify({ board_id: fixture.board_id, message_id: fixture.message_id, job_id: fixture.job_id, rev: fixture.rev, tools: navigable.map(row => row.tool), historicalNavigation: true, delayedEvidenceDiscarded: true, inferenceUsed: false }), contentType: "application/json" });
});
