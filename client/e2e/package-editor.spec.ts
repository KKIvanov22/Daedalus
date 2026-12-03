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
  await page.getByText("Component properties", { exact: true }).click();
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

test("embedded KiCad packages retain their geometry and models through import and bottom-side edits", async ({ page }) => {
  const { path } = await packageBoard(page);
  const projectId = path.split("/")[2];
  const model = '${KICAD9_3DMODEL_DIR}/Resistor_THT.3dshapes/R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal.wrl';
  const footprint = (bottom: boolean) => `(footprint "Edited-resistor" (layer "${bottom ? "B" : "F"}.Cu") (at ${bottom ? 40 : 20} 20 90)
    (property "Reference" "${bottom ? "R2" : "R1"}") (property "Value" "47k")
    (fp_rect (start -1 -1.5) (end ${bottom ? -8.62 : 8.62} 1.5) (stroke (width 0.12)) (layer "${bottom ? "B" : "F"}.SilkS"))
    (pad "1" thru_hole rect (at 0 0 90) (size 1.8 1.8) (drill 0.8) (layers "*.Cu" "*.Mask") (net 1 "SIGNAL"))
    (pad "2" thru_hole oval (at ${bottom ? -7.62 : 7.62} 0 90) (size 1.8 2.1) (drill 0.8) (layers "*.Cu" "*.Mask") (net 0 ""))
    (pad "" np_thru_hole circle (at 0 3) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
    (model "${model}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))`;
  const source = `(kicad_pcb (version 20240108) (generator pcbnew) (general (thickness 1.0))
    (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) (37 "F.SilkS" user) (44 "Edge.Cuts" user))
    (net 0 "") (net 1 "SIGNAL") ${footprint(false)} ${footprint(true)}
    (gr_rect (start 0 0) (end 60 50) (stroke (width 0.05)) (layer "Edge.Cuts")))`;
  await page.goto(`/projects/${projectId}/imports/kicad`);
  await page.getByLabel("KiCad board file").setInputFiles({ name: "embedded-packages.kicad_pcb", mimeType: "text/plain", buffer: Buffer.from(source) });
  await page.getByRole("button", { name: "Import board", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/boards/[a-f0-9-]+$`));
  const boardId = new URL(page.url()).pathname.split("/").at(-1)!;
  const before: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(before.board.thickness_nm).toBe(1_000_000);
  expect(before.board.terminals).toHaveLength(4);
  for (const footprint of before.board.footprint_definitions) {
    expect(footprint.pads).toHaveLength(3);
    expect(footprint.pads![1].shape).toBe("oval");
    expect(footprint.pads![2].plated).toBe(false);
    expect(footprint.models).toHaveLength(1);
    expect(footprint.graphics).toHaveLength(1);
  }
  const headers = { Origin: new URL(test.info().project.use.baseURL as string).origin };
  const copper = before.board.layers.filter(layer => layer.kind.startsWith("copper"));
  const signal = before.board.nets.find(net => net.name === "SIGNAL")!;
  const preview = await page.request.post(`/api/boards/${boardId}/preview`, { headers, data: { base_revision_id: before.revision_id, operations: [{ operation_id: randomUUID(), operation_version: 1, type: "add_track_segment", payload: {
    track_id: randomUUID(), net_id: signal.id, layer_id: copper[0].id, width_nm: 200_000,
    start: { x: 21_000_000, y: 20_000_000 }, end: { x: 25_000_000, y: 20_000_000 },
  } }] } });
  expect(preview.status()).toBe(200);
  expect((await preview.json()).issues.some((issue: { message_code: string }) => issue.message_code === "copper_to_hole_clearance_too_small")).toBe(true);
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).revision_id).toBe(before.revision_id);
  const pour = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: before.revision_id, client_commit_id: randomUUID(), operations: [{ operation_id: randomUUID(), operation_version: 1, type: "add_zone", payload: {
    zone_id: randomUUID(), net_id: signal.id, layer_ids: copper.map(layer => layer.id), clearance_nm: 300_000, min_thickness_nm: 150_000,
    outline: [{ x: 5_000_000, y: 5_000_000 }, { x: 55_000_000, y: 5_000_000 }, { x: 55_000_000, y: 45_000_000 }, { x: 5_000_000, y: 45_000_000 }],
  } }] } });
  expect(pour.status()).toBe(201);
  const poured: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(poured.connectivity?.zone_fills).toHaveLength(2);
  for (const fill of poured.connectivity?.zone_fills ?? []) {
    for (const x of [23_000_000, 43_000_000]) expect((fill.holes ?? []).some(hole => hole.length > 16 && hole.every(point => {
      const distance = Math.hypot(point.x - x, point.y - 20_000_000);
      return distance > 790_000 && distance < 810_000;
    }))).toBe(true);
  }
  await page.reload();
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("imported-packages-3d.png") });
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  const bottom = before.board.components.find(item => item.reference === "R2")!;
  await page.getByLabel("Selected component", { exact: true }).selectOption(bottom.id);
  await page.getByRole("button", { name: "Rotate 90°", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(saved.board.footprint_definitions).toEqual(before.board.footprint_definitions);
  expect(saved.board.thickness_nm).toBe(1_000_000);
  expect(saved.board.components.find(item => item.id === bottom.id)).toMatchObject({ rotation_degrees: 0, side: "bottom", value: "47k" });
  expect(saved.board.terminals.filter(item => item.component_id === bottom.id)[1].position).toEqual({ x: 32_380_000, y: 20_000_000 });
  expect(errors).toEqual([]);
});

test("DOIT 30-pin Micro-USB packages load once and preserve their physical pins on both sides", async ({ page }) => {
  const { path } = await packageBoard(page), projectId = path.split("/")[2];
  const headers = { Origin: new URL(test.info().project.use.baseURL as string).origin };
  const response = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "DOIT Micro-USB mechanical QA", width_nm: 160_000_000, height_nm: 100_000_000 } });
  expect(response.status()).toBe(201);
  const boardId = (await response.json()).board_id;
  const initial: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const definition = initial.board.component_definitions.find(item => item.generic_type === "esp32_devkit_v1")!;
  const footprint = initial.board.footprint_definitions.find(item => item.name === "esp32_devkit_v1_through_hole")!;
  expect(definition.name).toContain("30-pin Micro-USB");
  expect(footprint.pads).toHaveLength(30);
  expect(footprint.models?.[0].uri).toContain("esp32-doit-30pin-micro-usb");
  const operations: PcbOperation[] = ["top", "bottom"].map((side, i) => ({ operation_id: randomUUID(), operation_version: 1, type: "place_component", payload: {
    component_id: randomUUID(), definition_id: definition.id, footprint_id: footprint.id, reference: `U${i + 1}`, value: definition.default_value,
    position: { x: (i ? 110 : 40) * 1_000_000, y: 20_000_000 }, side,
    terminal_ids: Object.fromEntries(footprint.pads!.map(pad => [pad.id, randomUUID()])),
  } }));
  const committed = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: initial.revision_id, client_commit_id: randomUUID(), operations } });
  expect(committed.status()).toBe(201);
  const before: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const errors: string[] = [], requests: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => { if (request.url().includes("/models/packages/esp32-doit-30pin-micro-usb")) requests.push(request.url()); });
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await page.screenshot({ path: test.info().outputPath("doit-30pin-2d.png") });
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
  await expect.poll(() => requests.length).toBe(1);
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("doit-30pin-3d-top.png") });
  const bounds = (await page.locator(".pcb-three-view canvas").boundingBox())!;
  await page.mouse.move(bounds.x + 30, bounds.y + bounds.height / 2);
  await page.mouse.down();
  await page.mouse.move(bounds.x + 30, bounds.y + bounds.height - 30, { steps: 20 });
  await page.mouse.up();
  await page.screenshot({ path: test.info().outputPath("doit-30pin-3d-orbit.png") });
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  const bottom = before.board.components.find(item => item.side === "bottom")!;
  await page.getByLabel("Selected component", { exact: true }).selectOption(bottom.id);
  await expect(page.getByLabel("Package information")).toContainText("Victor Lamoine");
  await page.getByRole("button", { name: "Rotate 90°", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(saved.board.footprint_definitions).toEqual(before.board.footprint_definitions);
  expect(saved.board.components.find(item => item.id === bottom.id)).toMatchObject({ side: "bottom", rotation_degrees: 90 });
  expect(saved.board.terminals.map(item => item.id)).toEqual(before.board.terminals.map(item => item.id));
  expect(errors).toEqual([]);
});

test("historical models remain renderable and a model-only package upgrade preserves every connection", async ({ page }) => {
  const { path } = await packageBoard(page), projectId = path.split("/")[2];
  const headers = { Origin: new URL(test.info().project.use.baseURL as string).origin };
  const created = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Historical model QA", width_nm: 40_000_000, height_nm: 30_000_000 } });
  expect(created.status()).toBe(201);
  const boardId = (await created.json()).board_id;
  let board: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const definitionId = "cd550380-18a0-5bf1-bf5b-dd05c3bdd759", footprintId = "bf5dd47f-4e9e-57a0-a3e9-ea5fa0f1512c";
  const commit = (operations: PcbOperation[]) => page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: board.revision_id, client_commit_id: randomUUID(), operations } });
  expect((await commit([{ operation_id: randomUUID(), operation_version: 1, type: "add_builtin_library_entry", payload: { generic_type: "screw_terminal_2", definition_id: definitionId, footprint_id: footprintId } }])).status()).toBe(201);
  board = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const footprint = board.board.footprint_definitions.find(item => item.id === footprintId)!;
  expect(footprint.version).toBe(3);
  const componentId = randomUUID();
  expect((await commit([{ operation_id: randomUUID(), operation_version: 1, type: "place_component", payload: { component_id: componentId, definition_id: definitionId, footprint_id: footprintId, reference: "J1", value: "Power", position: { x: 15_000_000, y: 15_000_000 }, terminal_ids: Object.fromEntries(footprint.pads!.map(pad => [pad.id, randomUUID()])) } }])).status()).toBe(201);
  const before: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const requests: string[] = [];
  page.on("request", request => { if (request.url().includes("/models/packages/screw-terminal-2-")) requests.push(request.url()); });
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect.poll(() => requests.length).toBe(1);
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  expect(requests[0]).toContain("screw-terminal-2-kicad9-v1-0.glb");
  await page.getByRole("button", { name: "2D view", exact: true }).click();
  await page.getByLabel("Selected component", { exact: true }).selectOption(componentId);
  await page.getByText("Component properties", { exact: true }).click();
  await page.getByRole("button", { name: "Review package upgrade", exact: true }).click();
  const review = page.getByRole("region", { name: "Package upgrade review" });
  await expect(review).toContainText("Package version: 3 → 4");
  await expect(review).toContainText("pin section normalized");
  await review.getByRole("button", { name: "Preview package upgrade", exact: true }).click();
  await expect(review.getByText(/0 pad position\(s\) change/)).toBeVisible();
  await review.getByRole("button", { name: "Apply reviewed package upgrade", exact: true }).click();
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const after: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const connections = (terminal: BoardEnvelope["board"]["terminals"][number]) => Object.fromEntries(Object.entries(terminal).filter(([key]) => !["pin_id", "pad_id"].includes(key)));
  expect(after.board.terminals.map(connections)).toEqual(before.board.terminals.map(connections));
  expect(after.board.nets).toEqual(before.board.nets);
  expect(after.board.traces).toEqual(before.board.traces);
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect.poll(() => requests.length).toBe(2);
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  expect(requests[1]).toContain("model-v2");
});

test("all nineteen physical starter packages render together from the production asset bundle", async ({ page }) => {
  const { path } = await packageBoard(page), projectId = path.split("/")[2];
  const headers = { Origin: new URL(test.info().project.use.baseURL as string).origin };
  const created = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Complete physical package gallery", width_nm: 200_000_000, height_nm: 150_000_000 } });
  expect(created.status()).toBe(201);
  const boardId = (await created.json()).board_id;
  const initial: BoardEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const positions = new Map<string, [number, number]>([
    ["resistor", [15, 15]], ["capacitor", [35, 15]], ["led", [55, 15]], ["diode", [75, 15]], ["transistor_to92", [95, 15]], ["pushbutton", [115, 15]], ["potentiometer", [140, 15]],
    ["header_2", [15, 40]], ["header_3", [35, 40]], ["header_4", [55, 40]], ["header_5", [75, 40]], ["header_6", [95, 40]], ["header_8", [115, 40]], ["screw_terminal_2", [150, 40]],
    ["dip8", [15, 75]], ["regulator_to220", [40, 75]], ["raspberry_pi_pico", [65, 75]], ["arduino_nano", [100, 75]], ["esp32_devkit_v1", [150, 75]],
  ]);
  const physical = initial.board.footprint_definitions.filter(footprint => footprint.models?.length);
  expect(physical).toHaveLength(19);
  const operations: PcbOperation[] = physical.map((footprint, index) => {
    const definition = initial.board.component_definitions.find(item => `${item.generic_type}_through_hole` === footprint.name)!;
    const [x, y] = positions.get(definition.generic_type!)!;
    return { operation_id: randomUUID(), operation_version: 1, type: "place_component", payload: {
      component_id: randomUUID(), definition_id: definition.id, footprint_id: footprint.id, reference: `${definition.reference_prefix}${index + 1}`, value: definition.default_value,
      position: { x: x * 1_000_000, y: y * 1_000_000 }, terminal_ids: Object.fromEntries(footprint.pads!.filter(pad => pad.plated !== false).map(pad => [pad.id, randomUUID()])),
    } };
  });
  expect((await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: initial.revision_id, client_commit_id: randomUUID(), operations } })).status()).toBe(201);
  await page.setViewportSize({ width: 1800, height: 1200 });
  const errors: string[] = [], requests: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => { if (/\/models\/packages\/.*\.glb$/.test(request.url())) requests.push(request.url()); });
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("all-19-packages-2d.png") });
  await page.getByRole("button", { name: "3D view", exact: true }).click();
  await expect(page.locator(".pcb-three-view canvas")).toBeVisible();
  await expect.poll(() => requests.length).toBe(19);
  await expect(page.getByText(/Loading \d+ model/)).toHaveCount(0);
  await expect(page.getByText(/model\(s\) unavailable/)).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("all-19-packages-3d.png") });
  expect(errors).toEqual([]);
});
