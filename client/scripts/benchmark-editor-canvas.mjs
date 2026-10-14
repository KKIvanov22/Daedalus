/** Run against the local Docker stack: node scripts/benchmark-editor-canvas.mjs */
import { randomBytes, randomUUID } from "node:crypto";
import { chromium } from "@playwright/test";

const origin = process.env.PCB_E2E_ORIGIN ?? "http://127.0.0.1:3000";
if (!["127.0.0.1", "localhost", "[::1]"].includes(new URL(origin).hostname)) {
  throw new Error("The canvas benchmark may only run against a local stack.");
}

const browser = await chromium.launch({ channel: "chrome" });
try {
  const context = await browser.newContext({ baseURL: origin });
  const page = await context.newPage();
  const suffix = randomUUID().replaceAll("-", "");
  const headers = { Origin: new URL(origin).origin };
  const register = await page.request.post("/api/auth/register", {
    headers,
    data: {
      email: `canvas-benchmark-${suffix}@example.com`,
      username: `canvas_${suffix.slice(0, 20)}`,
      display_name: "Canvas benchmark",
      password: randomBytes(32).toString("base64url"),
      cookie_consent: true,
    },
  });
  if (register.status() !== 201) throw new Error(`Registration failed: ${register.status()}`);
  const project = await page.request.post("/api/projects", { headers, data: { name: `Canvas benchmark ${suffix}` } });
  if (project.status() !== 201) throw new Error(`Project failed: ${project.status()}`);
  const projectId = (await project.json()).project.project_id;
  const board = await page.request.post(`/api/projects/${projectId}/boards`, {
    headers, data: { name: "Dense renderer benchmark", width_nm: 200_000_000, height_nm: 200_000_000 },
  });
  if (board.status() !== 201) throw new Error(`Board failed: ${board.status()}`);
  const boardId = (await board.json()).board_id;
  const boardApi = `/api/boards/${boardId}`;
  const baseResponse = await page.request.get(boardApi);
  if (!baseResponse.ok()) throw new Error(`Board load failed: ${baseResponse.status()}`);
  const envelope = await baseResponse.json();
  const front = envelope.board.layers.find((layer) => layer.kind.startsWith("copper"));
  const back = [...envelope.board.layers].reverse().find((layer) => layer.kind.startsWith("copper"));
  if (!front || !back) throw new Error("Benchmark requires two copper layers.");
  const netId = randomUUID();
  envelope.board.nets = [{ id: netId, name: "BENCH", terminal_ids: [] }];
  envelope.board.traces = Array.from({ length: 10_000 }, (_, index) => {
    const x = 1_000_000 + index % 100 * 1_900_000;
    const y = 1_000_000 + Math.floor(index / 100) * 1_900_000;
    return { id: randomUUID(), net_id: netId, layer_id: front.id, width_nm: 150_000,
      segments: [{ start: { x, y }, end: { x: x + 700_000, y } }] };
  });
  envelope.board.vias = Array.from({ length: 2_000 }, (_, index) => ({
    id: randomUUID(), net_id: netId,
    position: { x: 1_000_000 + index % 100 * 1_900_000, y: 1_600_000 + Math.floor(index / 100) * 1_900_000 },
    via_type: "through", diameter_nm: 500_000, drill_nm: 250_000,
    start_layer_id: front.id, end_layer_id: back.id,
  }));
  envelope.board.components = Array.from({ length: 500 }, (_, index) => ({
    id: randomUUID(), definition_id: randomUUID(), footprint_id: randomUUID(), reference: `U${index + 1}`,
    position: { x: 1_000_000 + index % 100 * 1_900_000, y: 2_300_000 + Math.floor(index / 100) * 1_900_000 },
    rotation_degrees: 0, side: "top", fitted: true, locked: false, value: "", properties: {},
  }));
  envelope.board.terminals = Array.from({ length: 1_000 }, (_, index) => ({
    id: randomUUID(), component_id: envelope.board.components[index % 500].id, pin_id: randomUUID(), pad_id: randomUUID(),
    net_id: netId, position: envelope.board.components[index % 500].position,
    layer_ids: [front.id], radius_nm: 250_000,
  }));
  envelope.connectivity = { islands: [], zone_fills: [] };

  await page.addInitScript(() => {
    const samples = [];
    Object.defineProperty(window, "__canvasBenchmark", { value: samples });
    const originalFillRect = CanvasRenderingContext2D.prototype.fillRect;
    const originalStroke = CanvasRenderingContext2D.prototype.stroke;
    let active = null;
    const finish = (sample) => {
      if (sample.done) return;
      sample.done = true;
      sample.ms = performance.now() - sample.start;
      samples.push({ ms: sample.ms, strokes: sample.strokes });
    };
    CanvasRenderingContext2D.prototype.fillRect = function (...args) {
      if (this.canvas.getAttribute("aria-label") === "PCB editor canvas" && this.fillStyle === "#101817" && args[0] === 0 && args[1] === 0) {
        if (active) finish(active);
        const sample = { start: performance.now(), strokes: 0, done: false };
        active = sample;
        queueMicrotask(() => finish(sample));
      }
      return originalFillRect.apply(this, args);
    };
    CanvasRenderingContext2D.prototype.stroke = function (...args) {
      if (active && !active.done) active.strokes += 1;
      return originalStroke.apply(this, args);
    };
  });
  await page.route(`**${boardApi}`, async (route) => {
    if (route.request().method() === "GET") await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(envelope) });
    else await route.continue();
  });
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await page.getByRole("application", { name: "PCB editor canvas" }).waitFor();
  await page.waitForTimeout(500);
  const centerTrackPixel = await page.getByRole("application", { name: "PCB editor canvas" }).evaluate((element) => {
    const canvas = element;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const scale = Math.min(rect.width, rect.height) * .8 / 200_000_000;
    const x = (rect.width - 200_000_000 * scale) / 2 + 96_350_000 * scale;
    const y = (rect.height - 200_000_000 * scale) / 2 + 96_000_000 * scale;
    return [...canvas.getContext("2d").getImageData(Math.round(x * dpr), Math.round(y * dpr), 1, 1).data];
  });
  if (centerTrackPixel[1] < 120) throw new Error(`Expected copper at the board center; pixel=${centerTrackPixel}`);
  const overview = await page.evaluate(() => window.__canvasBenchmark.splice(0));
  for (let index = 0; index < 7; index += 1) await page.getByRole("button", { name: "Zoom in" }).click();
  await page.waitForTimeout(500);
  const zoomed = await page.evaluate(() => window.__canvasBenchmark.splice(0));
  const summarize = (samples) => ({
    draws: samples.length,
    medianMs: samples.length ? samples.map((sample) => sample.ms).sort((a, b) => a - b)[Math.floor(samples.length / 2)].toFixed(1) : null,
    lastStrokes: samples.at(-1)?.strokes ?? null,
  });
  console.log(JSON.stringify({ copper: 13_000, components: 500, centerTrackPixel, overview: summarize(overview), zoomed: summarize(zoomed) }, null, 2));
  await context.close();
} finally {
  await browser.close();
}
