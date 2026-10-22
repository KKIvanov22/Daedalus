import { randomBytes, randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import type { BoardEnvelope, PcbOperation } from "../lib/contracts";

test("real browser gateway searches saved inventory and measures scoped copper without inference", async ({ page, browser }) => {
  test.setTimeout(180_000);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const suffix = randomUUID().replaceAll("-", "");
  const account = { email: `inspection-${suffix}@example.com`, username: `inspection_${suffix.slice(0, 16)}`, display_name: "Inspection QA", password: randomBytes(32).toString("base64url"), cookie_consent: true };
  expect((await page.request.post("/api/auth/register", { headers, data: account })).status()).toBe(201);
  const projectResponse = await page.request.post("/api/projects", { headers, data: { name: "Canonical inspection QA" } });
  expect(projectResponse.status()).toBe(201);
  const projectId = (await projectResponse.json()).project.project_id as string;
  const creation = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Inventory and copper inspection", width_nm: 100_000_000, height_nm: 80_000_000 } });
  expect(creation.status()).toBe(201);
  let board = await creation.json() as BoardEnvelope;
  const boardId = board.board_id;
  const definition = board.board.component_definitions.find(row => row.generic_type === "resistor")!;
  const footprint = board.board.footprint_definitions.find(row => row.name.startsWith("resistor"))!;
  const front = board.board.layers.find(row => row.name === "F.Cu")!;
  const back = board.board.layers.find(row => row.name === "B.Cu")!;
  const netId = randomUUID(), otherNet = randomUUID();
  const ids = Array.from({ length: 80 }, () => randomUUID());
  const operation = (type: PcbOperation["type"], payload: PcbOperation["payload"]): PcbOperation => ({ operation_id: randomUUID(), operation_version: 1, type, payload });
  const commit = async (operations: PcbOperation[]) => {
    const result = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: board.revision_id, client_commit_id: randomUUID(), operations } });
    expect(result.status(), await result.text()).toBe(201);
    board = await result.json() as BoardEnvelope;
  };
  await commit([
    operation("create_net", { net_id: netId, name: "QA_INSPECT" }), operation("create_net", { net_id: otherNet, name: "QA_OTHER" }),
    ...ids.map((id, index) => operation("place_component", { component_id: id, definition_id: definition.id, footprint_id: footprint.id, reference: `R${String(index+1).padStart(3, "0")}`, position: { x: 10_000_000+(index%10)*8_000_000, y: 10_000_000+Math.floor(index/10)*6_000_000 }, side: index < 60 ? "top" : "bottom", value: "μ47 special" })),
    operation("add_track_segment", { track_id: randomUUID(), net_id: netId, layer_id: front.id, start: { x: 5_000_000, y: 70_000_000 }, end: { x: 15_000_000, y: 70_000_000 }, width_nm: 150_001 }),
    operation("add_track_segment", { track_id: randomUUID(), net_id: netId, layer_id: back.id, start: { x: 5_000_000, y: 70_000_000 }, end: { x: 5_000_000, y: 75_000_000 }, width_nm: 250_003 }),
    operation("add_via", { via_id: randomUUID(), net_id: netId, position: { x: 5_000_000, y: 70_000_000 }, start_layer_id: front.id, end_layer_id: back.id, diameter_nm: 500_000, drill_nm: 250_000 }),
    operation("add_zone", { zone_id: randomUUID(), net_id: netId, layer_ids: [front.id], outline: [{ x: 40_000_000, y: 65_000_000 }, { x: 50_000_000, y: 65_000_000 }, { x: 50_000_000, y: 75_000_000 }, { x: 40_000_000, y: 75_000_000 }] }),
  ]);
  await commit(board.board.terminals.map(terminal => operation("assign_pad_to_net", { terminal_id: terminal.id, net_id: terminal.pin_id === definition.pins![0].id ? netId : otherNet })));
  const rev = board.revision;
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await expect(page.locator("canvas").first()).toBeVisible();
  const read = (body: Record<string, unknown>) => page.evaluate(async ({ boardId, body }) => {
    const response = await fetch(`/api/assistant/boards/${boardId}/tools`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return { status: response.status, body: await response.json() };
  }, { boardId, body: { expected_rev: rev, ...body } });
  const search = { tool: "search_components", query: "Μ47", component_kind: "resistor", nets: [netId], limit: 17 };
  const seen: string[] = [];
  let cursor: string | null = null;
  let firstCursor = "";
  do {
    const response = await read({ ...search, cursor });
    expect(response.status).toBe(200);
    expect(response.body.data.total_matches).toBe(80);
    expect(response.body.data.components.length).toBeLessThanOrEqual(17);
    seen.push(...response.body.data.components.map((row: { uid: string }) => row.uid));
    cursor = response.body.data.next_cursor as string | null;
    if (!firstCursor && cursor) firstCursor = cursor;
  } while (cursor);
  expect(new Set(seen)).toEqual(new Set(ids));
  expect(seen).toHaveLength(80);
  const bottom = await read({ ...search, side: "bottom" });
  expect(bottom.body.data.total_matches).toBe(20);
  expect((await read({ ...search, fitted: false })).body.data.total_matches).toBe(0);
  expect((await read({ ...search, query: "R001", cursor: firstCursor })).body.status).toBe("invalid_request");
  expect((await read({ ...search, cursor: firstCursor+"tampered" })).body.status).toBe("invalid_request");
  const route = { tool: "get_routing_summary", target: netId, limit: 1 };
  const summary = await read(route);
  expect(summary.status).toBe(200);
  expect(summary.body.status).toBe("partial");
  const totals = summary.body.data.totals;
  expect(totals).toMatchObject({ trace_count: 2, segment_count: 2, centerline_length_mm: 15, width_min_nm: 150_001, width_max_nm: 250_003, via_count: 1, physical_pad_count: 80, zone_count: 1 });
  expect(totals.filled_zone_area_mm2).toBeGreaterThan(99);
  expect(totals.filled_zone_area_mm2).toBeLessThanOrEqual(100);
  expect(summary.body.data.routing_status).toBe("not_evaluated");
  const nextLayer = await read({ ...route, cursor: summary.body.data.next_cursor });
  expect(nextLayer.body.status).toBe("ok");
  expect(nextLayer.body.data.totals).toEqual(totals);
  expect(nextLayer.body.data.layers[0].layer_id).not.toBe(summary.body.data.layers[0].layer_id);
  const clipped = await read({ ...route, layers: ["F.Cu"], area_um: [7500, 69500, 12500, 70500] });
  expect(clipped.body.data.totals).toMatchObject({ trace_count: 1, centerline_length_mm: 5, via_count: 0, physical_pad_count: 0, filled_zone_area_mm2: 0 });
  const zone = await read({ ...route, layers: [front.id], area_um: [41000, 66000, 49000, 74000] });
  expect(zone.body.data.totals.filled_zone_area_mm2).toBeCloseTo(64, 6);
  expect((await read({ ...route, layers: ["not a layer"] })).body.status).toBe("invalid_request");
  const foreign = await browser.newContext({ baseURL: origin });
  try {
    expect((await foreign.request.post("/api/auth/register", { headers, data: { ...account, email: `foreign-${suffix}@example.com`, username: `foreign_${suffix.slice(0, 18)}` } })).status()).toBe(201);
    for (const body of [search, route]) {
      expect((await foreign.request.post(`/api/assistant/boards/${boardId}/tools`, { headers, data: { expected_rev: rev, ...body } })).status()).toBe(404);
    }
  } finally {
    await foreign.close();
  }
  expect((await page.request.post(`/api/assistant/boards/${boardId}/tools`, { headers: { Origin: "https://foreign.example" }, data: { expected_rev: rev, ...search } })).status()).toBe(403);
  await commit([operation("update_component_properties", { component_id: ids[0], value: "0" })]);
  expect((await read({ ...search, cursor: firstCursor })).status).toBe(409);
  expect((await read({ expected_rev: board.revision, ...search, cursor: firstCursor })).body.status).toBe("invalid_request");
  expect((await read({ expected_rev: board.revision, ...search })).body.data.total_matches).toBe(79);
  await page.reload();
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await expect(page.getByRole("region", { name: "Board assistant", exact: true })).toContainText(`Saved revision ${board.revision}`);
  await page.screenshot({ path: test.info().outputPath("canonical-inspection.png") });
  await test.info().attach("inspection-report", { contentType: "application/json", body: JSON.stringify({ boardId, revision: rev, newRevision: board.revision, searched: seen.length, totals, gateway: "passed", modelInference: "not used" }, null, 2) });
});
