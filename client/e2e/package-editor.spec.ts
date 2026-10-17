import { randomBytes, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import type { BoardEnvelope, PcbOperation } from "../lib/contracts";

async function packageBoard(page: Page) {
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin }, suffix = randomUUID().replaceAll("-", "");
  expect((await page.request.post("/api/auth/register", { headers, data: {
    email: `package-${suffix}@example.com`, username: `package_${suffix.slice(0, 20)}`,
    display_name: "Package workflow QA", password: randomBytes(32).toString("base64url"), cookie_consent: true,
  } })).status()).toBe(201);
  expect((await page.request.patch("/api/auth/preferences", { headers, data: { save_mode: "manual" } })).status()).toBe(200);
  const project = await page.request.post("/api/projects", { headers, data: { name: `Package QA ${suffix}` } });
  expect(project.status()).toBe(201);
  const projectId = (await project.json()).project.project_id;
  const created = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Verified package gallery", width_nm: 120_000_000, height_nm: 100_000_000 } });
  expect(created.status()).toBe(201);
  const boardId = (await created.json()).board_id;
  const initial: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const parts = [
    ["resistor", 10, 10, 0, "top"], ["resistor", 30, 10, 90, "top"], ["resistor", 80, 10, 90, "bottom"],
    ["capacitor", 10, 25, 0, "top"], ["led", 40, 25, 0, "top"], ["pushbutton", 60, 25, 0, "top"],
    ["raspberry_pi_pico", 10, 40, 0, "top"], ["arduino_nano", 50, 40, 0, "top"],
  ] as const;
  const operations: PcbOperation[] = parts.map(([kind, x, y, rotation, side], i) => {
    const definition = initial.board.component_definitions.find(item => item.generic_type === kind)!;
    const footprint = initial.board.footprint_definitions.find(item => item.name === `${kind}_through_hole`)!;
    expect(footprint.models?.length).toBeGreaterThan(0);
    return { operation_id: randomUUID(), operation_version: 1, type: "place_component", payload: {
      component_id: randomUUID(), definition_id: definition.id, footprint_id: footprint.id,
      reference: `${definition.reference_prefix}${i + 1}`, value: definition.default_value,
      position: { x: x * 1_000_000, y: y * 1_000_000 }, rotation_degrees: rotation, side,
      terminal_ids: Object.fromEntries(footprint.pads!.filter(pad => pad.plated !== false).map(pad => [pad.id, randomUUID()])),
    } };
  });
  const committed = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: initial.revision_id, client_commit_id: randomUUID(), operations } });
  expect(committed.status(), await committed.text()).toBe(201);
  return { path: `/projects/${projectId}/boards/${boardId}`, boardId };
}

test("verified packages render in both views, share model downloads, and survive editor actions", async ({ page }) => {
  const { path, boardId } = await packageBoard(page);
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const requests: string[] = [];
  page.on("request", request => { if (/\/models\/packages\/.*\.glb$/.test(request.url())) requests.push(request.url()); });
  await page.goto(path);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("packages-2d.png") });
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
  await expect.poll(() => requests.length).toBe(6);
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("packages-3d.png") });
  const resistorRequests = requests.filter(uri => uri.includes("/resistor-kicad9-v1"));
  expect(resistorRequests).toHaveLength(1);
  for (let i = 0; i < 3; i++) {
    await page.getByRole("button", { name: "2D view", exact: true }).click();
    await page.getByRole("button", { name: "3D view", exact: true }).click();
    await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
    await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  }
  expect(requests).toHaveLength(6);
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  await page.getByLabel("Selected component", { exact: true }).selectOption({ label: "R1 · 1k" });
  await expect(page.getByLabel("Package information")).toContainText("Resistor_THT:");
  const before: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  await page.getByRole("button", { name: "Rotate 90°", exact: true }).click();
  await page.getByRole("button", { name: "Flip side", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const selected = saved.board.components.find(item => item.reference === "R1")!;
  expect(selected).toMatchObject({ rotation_degrees: 90, side: "bottom", id: before.board.components[0].id });
  expect(saved.board.footprint_definitions).toEqual(before.board.footprint_definitions);
  expect(errors).toEqual([]);
});

test("corrupt models show a fallback while 2D editing and saving remain functional", async ({ page }) => {
  const { path } = await packageBoard(page);
  await page.route("**/models/packages/*.glb", route => route.fulfill({ status: 200, contentType: "model/gltf-binary", body: Buffer.from("corrupt model") }));
  await page.goto(path);
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
  await expect(page.getByText(/model\(s\) unavailable/)).toBeVisible();
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("packages-fallback.png") });
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  await page.getByLabel("Selected component", { exact: true }).selectOption({ label: "R1 · 1k" });
  await page.getByRole("button", { name: "Rotate 90°", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
});

test("unavailable WebGL keeps the editor usable in 2D", async ({ page }) => {
  const { path } = await packageBoard(page);
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...args: unknown[]) {
      if (kind.startsWith("webgl") || kind === "experimental-webgl") return null;
      return Reflect.apply(original, this, [kind, ...args]);
    } as typeof original;
  });
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(path);
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.getByText("3D graphics are unavailable on this device.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("a routed saved package upgrades only after review and remains undoable after saving", async ({ page }) => {
  const { path, boardId } = await packageBoard(page);
  const projectId = path.split("/")[2], origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin }, pinIds = [randomUUID(), randomUUID()], padIds = [randomUUID(), randomUUID()], terminalIds = [randomUUID(), randomUUID()];
  const definition = await page.request.post(`/api/projects/${projectId}/component-definitions`, { headers, data: { name: "Legacy resistor", payload: { generic_type: "resistor", pins: pinIds.map((pin_id, i) => ({ pin_id, number: String(i + 1), name: String(i + 1) })) } } });
  expect(definition.status()).toBe(201);
  const footprint = await page.request.post(`/api/projects/${projectId}/footprint-definitions`, { headers, data: { name: "Legacy 2.54 mm resistor", payload: { name: "Legacy resistor", pads: padIds.map((pad_id, i) => ({ pad_id, number: String(i + 1), x_nm: i ? 1_270_000 : -1_270_000, y_nm: 0, size_x_nm: 1_900_000, size_y_nm: 1_900_000, drill_nm: 900_000, copper_sides: ["top", "bottom"] })) } } });
  expect(footprint.status()).toBe(201);
  const definitionId = (await definition.json()).component_definition_version_id, footprintId = (await footprint.json()).footprint_definition_version_id;
  const baseline: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const componentId = randomUUID(), netId = randomUUID();
  const operation = (type: PcbOperation["type"], payload: Record<string, unknown>): PcbOperation => ({ operation_id: randomUUID(), operation_version: 1, type, payload });
  const operations = [
    operation("add_catalog_library_entry", { component_definition_version_id: definitionId, footprint_definition_version_id: footprintId }),
    operation("place_component", { component_id: componentId, definition_id: definitionId, footprint_id: footprintId, reference: "R99", value: "47k", properties: { note: "keep me" }, position: { x: 95_000_000, y: 60_000_000 }, terminal_ids: Object.fromEntries(padIds.map((id, i) => [id, terminalIds[i]])) }),
    operation("create_net", { net_id: netId, name: "UPGRADE_SIGNAL" }),
    ...terminalIds.map(terminal_id => operation("assign_pad_to_net", { terminal_id, net_id: netId })),
    operation("add_track_segment", { track_id: randomUUID(), net_id: netId, layer_id: baseline.board.layers.find(layer => layer.name === "F.Cu")!.id, width_nm: 250_000, start: { x: 93_730_000, y: 60_000_000 }, end: { x: 96_270_000, y: 60_000_000 } }),
  ];
  expect((await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: baseline.revision_id, client_commit_id: randomUUID(), operations } })).status()).toBe(201);
  const old: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  await page.goto(path);
  await page.getByLabel("Selected component", { exact: true }).selectOption(componentId);
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).revision_id).toBe(old.revision_id);
  await page.getByRole("button", { name: "Review package upgrade", exact: true }).click();
  const review = page.getByRole("region", { name: "Package upgrade review" });
  const first = review.getByLabel("Target pad for terminal 1", { exact: true }), second = review.getByLabel("Target pad for terminal 2", { exact: true });
  await expect(review.getByRole("button", { name: "Preview package upgrade", exact: true })).toBeEnabled();
  const originalSecond = await second.inputValue();
  await second.selectOption(await first.inputValue());
  await expect(review.getByRole("button", { name: "Preview package upgrade", exact: true })).toBeDisabled();
  await second.selectOption(originalSecond);
  await review.getByRole("button", { name: "Preview package upgrade", exact: true }).click();
  await expect(review.getByText(/2 pad position\(s\) change/)).toBeVisible();
  await expect(review.getByText(/Expected net is physically open/)).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).revision_id).toBe(old.revision_id);
  await page.screenshot({ path: test.info().outputPath("package-upgrade-review.png") });
  await review.getByRole("button", { name: "Apply reviewed package upgrade", exact: true }).click();
  await expect(page.getByLabel("Package information")).toContainText("Resistor_THT:");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByLabel("Package information")).toContainText("Legacy resistor");
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await expect(page.getByLabel("Package information")).toContainText("Resistor_THT:");
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const upgraded: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(upgraded.board.components.find(item => item.id === componentId)).toMatchObject({ id: componentId, value: "47k", reference: "R99", properties: { note: "keep me" } });
  expect(upgraded.board.traces).toEqual(old.board.traces);
  expect(upgraded.board.nets).toEqual(old.board.nets);
  expect(upgraded.board.terminals.filter(item => item.component_id === componentId).map(item => item.id)).toEqual(terminalIds);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const restored: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(restored.board.components.find(item => item.id === componentId)?.footprint_id).toBe(footprintId);
  expect(restored.board.terminals.filter(item => item.component_id === componentId)).toEqual(old.board.terminals.filter(item => item.component_id === componentId));
  expect(restored.board.traces).toEqual(old.board.traces);
});
