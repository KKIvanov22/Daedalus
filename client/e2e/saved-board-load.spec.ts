import { randomBytes, randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("imports, opens, and reloads an owned 10k saved board", async ({ page }) => {
  test.setTimeout(300_000);
  const fixturePath = process.env.PCB_SCOPE_LOAD_FIXTURE_PATH;
  if (!fixturePath) throw new Error("PCB_SCOPE_LOAD_FIXTURE_PATH must point to the generated 10k KiCad fixture");

  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const suffix = randomUUID().replaceAll("-", "");
  let projectId: string | undefined;
  const boardApiSamples: number[] = [];
  const requestStarted = new WeakMap<object, number>();
  let boardId: string | undefined;

  page.on("request", (request) => {
    if (request.method() !== "GET") return;
    if (/^\/api\/boards\/[0-9a-f-]+$/.test(new URL(request.url()).pathname)) requestStarted.set(request, Date.now());
  });
  page.on("response", (response) => {
    const started = requestStarted.get(response.request());
    if (started !== undefined) {
      void response.finished().then(() => boardApiSamples.push(Date.now() - started));
    }
  });

  try {
    const registration = await page.request.post("/api/auth/register", {
      headers: { Origin: origin },
      data: {
        email: `saved-load-${suffix}@example.com`,
        username: `saved_load_${suffix.slice(0, 20)}`,
        display_name: "Saved board load QA",
        password: randomBytes(32).toString("base64url"),
        cookie_consent: true,
      },
    });
    expect(registration.status()).toBe(201);

    const project = await page.request.post("/api/projects", {
      headers: { Origin: origin },
      data: { name: `Saved board load ${suffix}`, description: "Synthetic 10k browser load evaluation" },
    });
    expect(project.status()).toBe(201);
    projectId = (await project.json()).project.project_id as string;

    const importPath = `/projects/${projectId}/imports/kicad`;
    await page.goto(importPath);
    const importStarted = Date.now();
    const importResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "POST" && new URL(response.url()).pathname === `/api/projects/${projectId}/imports`,
    );
    const boardResponsePromise = page.waitForResponse((response) => {
      const path = new URL(response.url()).pathname;
      return response.request().method() === "GET" && /^\/api\/boards\/[0-9a-f-]+$/.test(path);
    });
    await page.getByLabel("KiCad board file").setInputFiles(fixturePath);
    await page.getByRole("button", { name: "Import board" }).click();

    const importResponse = await importResponsePromise;
    expect(importResponse.status()).toBe(201);
    await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/boards/[0-9a-f-]+$`));
    boardId = new URL(page.url()).pathname.match(/\/boards\/([0-9a-f-]+)$/)?.[1];
    expect(boardId).toBeTruthy();
    const boardResponse = await boardResponsePromise;
    expect(boardResponse.status()).toBe(200);
    const savedResponse = await page.request.get(`${origin}/api/boards/${boardId}`, { headers: { Origin: origin } });
    expect(savedResponse.status()).toBe(200);
    const boardResponseBytes = (await savedResponse.body()).byteLength;
    const saved = await savedResponse.json() as {
      board_id: string;
      board: { components: unknown[]; terminals: unknown[]; component_definitions: unknown[]; footprint_definitions: unknown[] };
    };
    expect(saved.board_id).toBe(boardId);
    expect(saved.board.components).toHaveLength(10_000);
    expect(saved.board.terminals).toHaveLength(20_000);
    expect(saved.board.component_definitions).toHaveLength(1);
    expect(saved.board.footprint_definitions).toHaveLength(1);

    const canvas = page.getByRole("application", { name: "PCB editor canvas" });
    const boardSummary = page.locator("#pcb-board-properties details").filter({
      has: page.getByText("Board summary", { exact: true }),
    });
    const verifyVisibleBoardCount = async () => {
      if (await boardSummary.getAttribute("open") === null) {
        await boardSummary.locator("summary").click();
      }
      await expect(boardSummary.getByText("10000", { exact: true })).toBeVisible();
    };
    await expect(canvas).toBeVisible({ timeout: 120_000 });
    await verifyVisibleBoardCount();
    const importToReadyMs = Date.now() - importStarted;

    const reloadSamples: number[] = [];
    for (let sample = 0; sample < 5; sample += 1) {
      const reopenStarted = Date.now();
      await page.reload();
      await expect(canvas).toBeVisible({ timeout: 120_000 });
      await verifyVisibleBoardCount();
      reloadSamples.push(Date.now() - reopenStarted);
    }
    const sortedReloads = [...reloadSamples].sort((a, b) => a - b);
    const reloadLatency = {
      samples_ms: reloadSamples,
      median_ms: sortedReloads[Math.floor(sortedReloads.length / 2)],
      p95_ms: sortedReloads[Math.ceil(sortedReloads.length * 0.95) - 1],
      max_ms: sortedReloads[sortedReloads.length - 1],
    };

    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(accessibility.violations.map((violation) => ({
      id: violation.id,
      targets: violation.nodes.map((node) => node.target),
    }))).toEqual([]);

    const evidence = {
      board_id: boardId,
      components: saved.board.components.length,
      terminals: saved.board.terminals.length,
      component_definitions: saved.board.component_definitions.length,
      footprint_definitions: saved.board.footprint_definitions.length,
      board_response_bytes: boardResponseBytes,
      import_to_editor_ready_ms: importToReadyMs,
      reload_to_editor_ready_latency: reloadLatency,
      board_api_read_ms: boardApiSamples,
      axe_violations: accessibility.violations.length,
    };
    await test.info().attach("saved-board-load", { body: JSON.stringify(evidence, null, 2), contentType: "application/json" });
    console.log(JSON.stringify(evidence));
  } finally {
    try {
      if (projectId) {
        const deletion = await page.request.delete(`/api/projects/${projectId}`, { headers: { Origin: origin } });
        expect([204, 404]).toContain(deletion.status());
      }
    } finally {
      const logout = await page.request.post("/api/auth/logout", { headers: { Origin: origin } });
      expect(logout.status()).toBe(204);
    }
  }
});
