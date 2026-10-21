import { randomBytes, randomUUID } from "node:crypto";
import { gunzipSync } from "node:zlib";
import { expect, test } from "@playwright/test";
import type { BoardEnvelope } from "../lib/contracts";

test("browser gateway handles real large model scenarios, durable solves, audit JSON and gzip downloads", async ({ page }) => {
  test.setTimeout(180_000);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const suffix = randomUUID().replaceAll("-", "");
  const registration = await page.request.post("/api/auth/register", { headers, data: { email: `spice-gateway-${suffix}@example.com`, username: `spice_${suffix.slice(0, 18)}`, display_name: "Solver browser QA", password: randomBytes(32).toString("base64url"), cookie_consent: true } });
  expect(registration.status()).toBe(201);
  const projectResponse = await page.request.post("/api/projects", { headers, data: { name: "Real analysis gateway QA" } });
  expect(projectResponse.status()).toBe(201);
  const projectId = (await projectResponse.json()).project.project_id as string;
  const created = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "Parallel resistor model fixture", width_nm: 100_000_000, height_nm: 80_000_000 } });
  expect(created.status()).toBe(201);
  let saved = await created.json() as BoardEnvelope;
  const boardId = saved.board_id;
  const nets = { signal: randomUUID(), reference: randomUUID() };
  const operation = (type: string, payload: Record<string, unknown>) => ({ operation_id: randomUUID(), operation_version: 1, type, payload });
  const operations = Object.entries(nets).map(([name, net_id]) => operation("create_net", { net_id, name }));
  for (let index = 0; index < 130; index++) {
    const kind = index ? "resistor" : "voltage_source";
    const definition = saved.board.component_definitions.find(row => row.generic_type === kind)!;
    const footprint = saved.board.footprint_definitions.find(row => row.name.startsWith(kind+"_"))!;
    operations.push(operation("place_component", { component_id: randomUUID(), definition_id: definition.id, footprint_id: footprint.id, reference: index ? `R${index}` : "V1", value: index ? "1000" : "2.5 V", position: { x: 5_000_000+(index%13)*6_000_000, y: 5_000_000+Math.floor(index/13)*6_000_000 } }));
  }
  const commit = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: saved.revision_id, client_commit_id: randomUUID(), operations } });
  expect(commit.status()).toBe(201);
  saved = await commit.json() as BoardEnvelope;
  const assignments = saved.board.terminals.map(terminal => {
    const component = saved.board.components.find(row => row.id === terminal.component_id)!;
    const definition = saved.board.component_definitions.find(row => row.id === component.definition_id)!;
    expect(definition.pins).toHaveLength(2);
    return operation("assign_pad_to_net", { terminal_id: terminal.id, net_id: terminal.pin_id === definition.pins![0].id ? nets.signal : nets.reference });
  });
  const assigned = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: saved.revision_id, client_commit_id: randomUUID(), operations: assignments } });
  expect(assigned.status()).toBe(201);
  saved = await assigned.json() as BoardEnvelope;
  const sourceNote = "Explicit ideal primitive for owned browser QA; no verified device specification. ".repeat(12);
  const elements = saved.board.components.map(component => {
    const definition = saved.board.component_definitions.find(row => row.id === component.definition_id)!;
    expect(definition.pins).toHaveLength(2);
    return { component_id: component.id, positive_pin_id: definition.pins![0].id, negative_pin_id: definition.pins![1].id, source_note: sourceNote, model: definition.generic_type,
      ...(definition.generic_type === "resistor" ? { resistance_ohm: 1000 } : { waveform_v: { kind: "dc", value: 2.5 } }) };
  });
  const scenarioBody = { expected_rev: saved.revision, inputs: { name: "Explicit large ideal model set", spice: { reference_net_id: nets.reference, elements, observe_net_ids: [nets.signal] } } };
  expect(Buffer.byteLength(JSON.stringify(scenarioBody))).toBeGreaterThan(128*1024);
  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  // Use the actual browser cookie session and browser fetch, including binary
  // streaming. No request interception or fabricated API responses.
  const scenario = await page.evaluate(async ({ boardId, scenarioBody }) => {
    const response = await fetch(`/api/assistant/boards/${boardId}/scenarios`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(scenarioBody) });
    return { status: response.status, data: await response.json() };
  }, { boardId, scenarioBody });
  expect(scenario.status).toBe(201);
  const discovered = await page.evaluate(async ({ boardId, rev, scenarioId }) => {
    const read = async (values: object) => {
      const response = await fetch(`/api/assistant/boards/${boardId}/tools`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ expected_rev: rev, tool: "get_scenario_inputs", scenario_id: scenarioId, scenario_section: "spice_models", limit: 10, ...values }) });
      const text = await response.text();
      return { status: response.status, bytes: new TextEncoder().encode(text).length, result: JSON.parse(text) };
    };
    const ids: string[] = [], bytes: number[] = [];
    let cursor: string | null = null;
    do {
      const page = await read({ cursor });
      if (page.status !== 200 || !["ok", "partial"].includes(page.result.status)) throw new Error("Scenario model page failed");
      ids.push(...page.result.data.rows.map((row: { component_id: string }) => row.component_id));
      bytes.push(page.bytes);
      cursor = page.result.data.next_cursor;
      if (ids.length > 130) throw new Error("Discovery repeated scenario rows");
    } while (cursor);
    const sources = await read({ sources_only: true });
    return { ids, bytes, sources: sources.result.data.rows };
  }, { boardId, rev: saved.revision, scenarioId: scenario.data.scenario_id });
  expect(discovered.ids).toHaveLength(130);
  expect(new Set(discovered.ids)).toEqual(new Set(saved.board.components.map(row => row.id)));
  expect(discovered.bytes.every(bytes => bytes < 32_000)).toBe(true);
  expect(discovered.sources).toHaveLength(1);
  expect(discovered.sources[0].waveform_v).toEqual({ kind: "dc", value: 2.5 });
  expect(discovered.sources[0].connections[0].nets).toEqual([{ net_id: nets.signal, name: "signal" }]);
  const queued = await page.evaluate(async ({ boardId, rev, scenarioId, requestId }) => {
    const response = await fetch(`/api/assistant/boards/${boardId}/analyses`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ client_request_id: requestId, expected_rev: rev, scenario_id: scenarioId, run: { analysis: { kind: "op" } } }) });
    return { status: response.status, data: await response.json() };
  }, { boardId, rev: saved.revision, scenarioId: scenario.data.scenario_id, requestId: randomUUID() });
  expect(queued.status).toBe(202);
  const jobId = queued.data.job_id as string;
  let job: { status: string; summary: { signals: Array<{ signal_id: string; summary: { min: { value: number } } }>; axis: { start: number; stop: number } } };
  await expect.poll(async () => {
    job = await page.evaluate(async jobId => (await fetch(`/api/assistant/analyses/${jobId}`)).json(), jobId);
    return job.status;
  }, { timeout: 60_000, intervals: [500, 1000] }).toBe("completed");
  expect(job!.summary.signals[0].summary.min.value).toBeCloseTo(2.5);
  const events = await page.request.get(`/api/assistant/analyses/${jobId}/events`);
  expect(events.headers()["content-type"]).toContain("application/json");
  expect((await events.json()).events.at(-1).type).toBe("completed");
  const window = await page.request.post(`/api/assistant/analyses/${jobId}/window`, { headers, data: { signal_id: job!.summary.signals[0].signal_id, start: job!.summary.axis.start, stop: job!.summary.axis.stop, max_points: 20 } });
  expect(window.status()).toBe(200);
  expect((await window.json()).points[0][1]).toBeCloseTo(2.5);
  const artifact = await page.evaluate(async jobId => {
    const response = await fetch(`/api/assistant/analyses/${jobId}/artifact`);
    return { status: response.status, type: response.headers.get("content-type"), disposition: response.headers.get("content-disposition"), bytes: [...new Uint8Array(await response.arrayBuffer())] };
  }, jobId);
  expect(artifact.status).toBe(200);
  expect(artifact.type).toBe("application/gzip");
  expect(artifact.disposition).toContain(`analysis-${jobId}.json.gz`);
  expect(JSON.parse(gunzipSync(Buffer.from(artifact.bytes)).toString()).binding.scenario_id).toBe(scenario.data.scenario_id);
  const forbidden = await page.request.post(`/api/assistant/analyses/${jobId}/cancel`, { headers: { Origin: "https://untrusted.example" }, data: {} });
  expect(forbidden.status()).toBe(403);
  const history = await page.request.get(`/api/assistant/boards/${boardId}/analyses?rev=${saved.revision}`);
  expect((await history.json()).jobs[0].job_id).toBe(jobId);
});
