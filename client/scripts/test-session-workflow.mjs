/** Live local-stack regression. Creates one isolated QA account; never logs credentials. */
import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { coordinatedSessionFetch } from "../lib/session-coordinator.ts";
import { outlineOperationPayload } from "../components/outline-operation.ts";

const base = new URL(process.env.SESSION_TEST_ORIGIN ?? "http://127.0.0.1:3000");
if (!["127.0.0.1", "localhost", "[::1]"].includes(base.hostname)) throw new Error("Session regression is restricted to a local test stack.");
const jar = new Map();
const waiters = [];
let readers = 0, writing = false, generation = "initial", rotations = 0;
function drain() {
  if (writing) return;
  while (waiters.length) {
    const job = waiters[0];
    if (job.mode === "exclusive" && readers) return;
    waiters.shift();
    if (job.mode === "exclusive") writing = true;
    else readers++;
    Promise.resolve().then(job.action).then(job.resolve, job.reject).finally(() => {
      if (job.mode === "exclusive") writing = false;
      else readers--;
      drain();
    });
    if (writing) return;
  }
}
const transport = {
  lock: (mode, action) => new Promise((resolve, reject) => { waiters.push({ mode, action, resolve, reject }); drain(); }),
  generation: () => generation,
  changed: () => { generation = randomUUID(); },
  send: async (path, options) => {
    const response = await request(path, options);
    if (path === "/api/auth/session" && response.headers.getSetCookie().some(cookie => cookie.startsWith("pcb_refresh=") && !/Max-Age=0/i.test(cookie))) rotations++;
    applyCookies(response);
    return response;
  },
};
function applyCookies(response, target = jar) {
  for (const cookie of response.headers.getSetCookie()) {
    const pair = cookie.split(";", 1)[0], separator = pair.indexOf("=");
    const name = pair.slice(0, separator), value = pair.slice(separator + 1);
    if (cookie.toLowerCase().includes("max-age=0")) target.delete(name);
    else target.set(name, value);
    assert.match(cookie, /HttpOnly/i);
    assert.match(cookie, /SameSite=Lax/i);
  }
}
async function request(path, options = {}, cookies = jar) {
  const headers = new Headers(options.headers);
  headers.set("Origin", base.origin);
  headers.set("Cookie", [...cookies].map(([name, value]) => `${name}=${value}`).join("; "));
  return fetch(new URL(path, base), { ...options, headers });
}
function assertPreviewMatchesCommit(preview, committed, description) {
  assert.deepEqual({ ...preview.board, revision: committed.board.revision }, committed.board, `${description}: preview and committed canonical boards differ`);
  assert.deepEqual(preview.connectivity, committed.connectivity, `${description}: preview and committed connectivity differ`);
  assert.deepEqual(preview.issues, committed.issues, `${description}: preview and committed findings differ`);
}
const suffix = randomUUID().replaceAll("-", "");
const registered = await request("/api/auth/register", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ email: `session-${suffix}@example.com`, username: `session_${suffix.slice(0, 20)}`, display_name: "Session regression QA", password: randomBytes(32).toString("base64url"), cookie_consent: true }),
});
assert.equal(registered.status, 201, "QA account registration failed");
applyCookies(registered);
assert.equal(jar.size, 2);
const initialRefresh = jar.get("pcb_refresh");

jar.delete("pcb_access"); // Model normal browser expiry, without changing server TTLs.
const refreshed = await request("/api/auth/session");
assert.equal(refreshed.status, 200, "Missing access cookie must use valid refresh credentials");
applyCookies(refreshed);
assert.ok(jar.has("pcb_access"));
assert.notEqual(jar.get("pcb_refresh"), initialRefresh);

jar.delete("pcb_access");
const oldRefresh = jar.get("pcb_refresh");
const denied = await request(`/api/boards/${randomUUID()}`);
assert.equal(denied.status, 401, "Ordinary handlers must request renewal without rotating shared cookies");
assert.equal(denied.headers.get("Cache-Control"), "no-store");
assert.equal(denied.headers.getSetCookie().length, 0);
assert.equal(jar.get("pcb_refresh"), oldRefresh);
const results = await Promise.all(Array.from({ length: 12 }, (_, index) => coordinatedSessionFetch(index % 2 ? "/api/projects" : "/api/auth/preferences", undefined, { ...transport })));
assert.ok(results.every(result => result.status === 200), "Parallel expired-access requests must all recover");
assert.equal(rotations, 1, "Parallel requests rotated more than once");
assert.equal((await request(`/api/boards/${randomUUID()}`)).status, 404, "Unavailable boards must remain inaccessible");
assert.equal((await request("/api/auth/session")).status, 200, "Session must survive a downstream error");

jar.set("pcb_access", "invalid-access-token");
const recovered = await request("/api/auth/session");
assert.equal(recovered.status, 200, "Rejected access JWT must refresh once");
applyCookies(recovered);

const replay = await request("/api/auth/session", {}, new Map([["pcb_refresh", initialRefresh]]));
assert.equal(replay.status, 401, "Consumed refresh tokens must remain rejected");
assert.equal(replay.headers.getSetCookie().length, 2, "Rejected credentials must expire both cookies");
assert.ok(replay.headers.getSetCookie().every(cookie => /Max-Age=0/i.test(cookie)));
assert.equal((await request("/api/auth/session", {}, new Map())).status, 401);
assert.equal((await request("/api/auth/session")).status, 200, "A rejected old token must not affect the current session");

const projectResponse = await request("/api/projects", {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name: `Editor regression ${suffix}`, description: "Isolated local-stack workflow check" }),
});
assert.equal(projectResponse.status, 201, "Project creation failed");
applyCookies(projectResponse);
const { project } = await projectResponse.json();
const boardResponse = await request(`/api/projects/${project.project_id}/boards`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name: "QA board", width_nm: 20_000_000, height_nm: 20_000_000 }),
});
assert.equal(boardResponse.status, 201, "Board creation failed");
applyCookies(boardResponse);
const created = await boardResponse.json();
const boardPath = `/api/boards/${created.board_id}`;
const netId = randomUUID();
const createNet = { operation_id: randomUUID(), operation_version: 1, type: "create_net", payload: { net_id: netId, name: "QA_SIGNAL" } };
const initialDraft = { base_revision_id: created.revision_id, operations: [createNet] };
const previewResponse = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(initialDraft),
});
assert.equal(previewResponse.status, 200, "Draft preview failed");
const previewed = await previewResponse.json();
assert.ok(previewed.board.nets.some(net => net.id === netId));
const commitBody = { ...initialDraft, client_commit_id: randomUUID() };
const commitOptions = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(commitBody) };
const committedResponse = await request(`${boardPath}/commits`, commitOptions);
assert.equal(committedResponse.status, 201, "Board commit failed");
const committed = await committedResponse.json();
assertPreviewMatchesCommit(previewed, committed, "Net creation");
assert.notEqual(committed.revision_id, created.revision_id);
const repeatedResponse = await request(`${boardPath}/commits`, commitOptions);
assert.equal(repeatedResponse.status, 201, "Idempotent commit retry failed");
assert.equal((await repeatedResponse.json()).revision_id, committed.revision_id);
const reusedOperationResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: committed.revision_id, client_commit_id: randomUUID(), operations: [{
    operation_id: createNet.operation_id, operation_version: 1, type: "rename_net",
    payload: { net_id: netId, name: "QA_SIGNAL_RENAMED" },
  }] }),
});
assert.equal(reusedOperationResponse.status, 422, "A new commit must not reuse an operation ID from a saved revision");
const staleResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ ...initialDraft, client_commit_id: randomUUID() }),
});
assert.equal(staleResponse.status, 409, "A stale revision must be rejected");
const loadedResponse = await request(boardPath);
assert.equal(loadedResponse.status, 200, "Committed board reload failed");
const loaded = await loadedResponse.json();
assert.equal(loaded.revision_id, committed.revision_id);
assert.ok(loaded.board.nets.some(net => net.id === netId));

const cutoutVertices = [{ x: 10_000_000, y: 10_000_000 }, { x: 12_000_000, y: 10_000_000 }, { x: 12_000_000, y: 12_000_000 }, { x: 10_000_000, y: 12_000_000 }];
const firstOutlineResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: committed.revision_id, client_commit_id: randomUUID(), operations: [{
    operation_id: randomUUID(), operation_version: 1, type: "edit_board_outline",
    payload: { vertices: loaded.board.outline.vertices, cutouts: [cutoutVertices] },
  }] }),
});
assert.equal(firstOutlineResponse.status, 201, "Board cutout creation failed");
const cutoutCommit = await firstOutlineResponse.json();
const adjustedVertices = cutoutCommit.board.outline.vertices.map(vertex => vertex.x === 20_000_000 && vertex.y === 20_000_000 ? { x: 19_000_000, y: 20_000_000 } : vertex);
assert.notDeepEqual(adjustedVertices, cutoutCommit.board.outline.vertices);
const adjustedPayload = outlineOperationPayload(adjustedVertices, cutoutCommit.board.cutouts);
assert.ok(Array.isArray(adjustedPayload.cutouts[0]), "Editor must send cutout vertices rather than polygon objects");
const adjustedOutlineResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: cutoutCommit.revision_id, client_commit_id: randomUUID(), operations: [{
    operation_id: randomUUID(), operation_version: 1, type: "edit_board_outline", payload: adjustedPayload,
  }] }),
});
assert.equal(adjustedOutlineResponse.status, 201, "Outline edit with an existing cutout failed");
const outlineCommit = await adjustedOutlineResponse.json();
assert.deepEqual((await (await request(boardPath)).json()).board.cutouts[0].vertices, cutoutVertices, "Outline edit must preserve the cutout after reload");

const resistor = outlineCommit.board.component_definitions.find(item => item.generic_type === "resistor");
const resistorFootprint = outlineCommit.board.footprint_definitions.find(item => item.name === "resistor_through_hole");
assert.ok(resistor && resistorFootprint, "Native board lacks its built-in resistor library");
const componentId = randomUUID();
const terminalIds = Object.fromEntries(resistorFootprint.pads.map(pad => [pad.id, randomUUID()]));
const placeOperation = {
  operation_id: randomUUID(), operation_version: 1, type: "place_component",
  payload: { component_id: componentId, definition_id: resistor.id, footprint_id: resistorFootprint.id,
    reference: "R1", position: { x: 10_000_000, y: 16_000_000 }, terminal_ids: terminalIds },
};
const placeDraft = { base_revision_id: outlineCommit.revision_id, operations: [placeOperation] };
const placePreviewResponse = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(placeDraft),
});
assert.equal(placePreviewResponse.status, 200, "Component placement preview failed");
const placePreview = await placePreviewResponse.json();
const placeResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ ...placeDraft, client_commit_id: randomUUID() }),
});
assert.equal(placeResponse.status, 201, "Component placement failed");
const placed = await placeResponse.json();
assertPreviewMatchesCommit(placePreview, placed, "Component placement");
assert.deepEqual(new Set(placed.board.terminals.filter(item => item.component_id === componentId).map(item => item.id)), new Set(Object.values(terminalIds)));
let componentRevision = placed.revision_id;
for (const [type, payload] of [
  ["move_component", { component_id: componentId, position: { x: 11_000_000, y: 16_000_000 } }],
  ["rotate_component", { component_id: componentId, rotation_degrees: 90 }],
  ["flip_component", { component_id: componentId }],
]) {
  const response = await request(`${boardPath}/commits`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base_revision_id: componentRevision, client_commit_id: randomUUID(), operations: [
      { operation_id: randomUUID(), operation_version: 1, type, payload },
    ] }),
  });
  assert.equal(response.status, 201, `${type} failed`);
  componentRevision = (await response.json()).revision_id;
}
const transformedBoard = (await (await request(boardPath)).json()).board;
const transformed = transformedBoard.components.find(item => item.id === componentId);
assert.deepEqual({ position: transformed.position, rotation_degrees: transformed.rotation_degrees, side: transformed.side },
  { position: { x: 11_000_000, y: 16_000_000 }, rotation_degrees: 90, side: "bottom" });
assert.deepEqual(new Set(transformedBoard.terminals.filter(item => item.component_id === componentId).map(item => item.id)), new Set(Object.values(terminalIds)));

const copperLayer = loaded.board.layers.find(layer => layer.enabled && layer.kind.startsWith("copper"));
assert.ok(copperLayer, "Created board has no enabled copper layer");
const keepoutZone = {
  operation_id: randomUUID(), operation_version: 1, type: "add_zone",
  payload: { zone_id: randomUUID(), layer_ids: [copperLayer.id], keepout: true,
    outline: [{ x: 4_000_000, y: 4_000_000 }, { x: 6_000_000, y: 4_000_000 }, { x: 6_000_000, y: 6_000_000 }, { x: 4_000_000, y: 6_000_000 }] },
};
const zoneResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: componentRevision, client_commit_id: randomUUID(), operations: [keepoutZone] }),
});
assert.equal(zoneResponse.status, 201, "Keepout-zone commit failed");
const zoneCommit = await zoneResponse.json();
const crossing = { operation_id: randomUUID(), operation_version: 1, type: "add_track_segment",
  payload: { track_id: randomUUID(), net_id: netId, layer_id: copperLayer.id, width_nm: 200_000,
    start: { x: 3_000_000, y: 5_000_000 }, end: { x: 7_000_000, y: 5_000_000 } } };
const crossingResponse = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: zoneCommit.revision_id, operations: [crossing] }),
});
assert.equal(crossingResponse.status, 200, "Crossing-route preview failed");
assert.ok((await crossingResponse.json()).issues.some(issue => issue.message_code === "keepout_violation"), "Crossing route must trigger keepout DRC");
const invalidOutline = { operation_id: randomUUID(), operation_version: 1, type: "edit_board_outline",
  payload: { vertices: [{ x: 0, y: 0 }, { x: 3_000_000, y: 0 }, { x: 3_000_000, y: 3_000_000 }, { x: 0, y: 3_000_000 }], cutouts: [] } };
const invalidDraft = { base_revision_id: zoneCommit.revision_id, operations: [invalidOutline] };
const invalidPreviewResponse = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(invalidDraft),
});
assert.equal(invalidPreviewResponse.status, 200, "Structurally invalid draft should remain previewable");
assert.ok((await invalidPreviewResponse.json()).issues.some(issue => issue.message_code === "invalid_zone_geometry"));
const invalidCommitResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ ...invalidDraft, client_commit_id: randomUUID() }),
});
assert.equal(invalidCommitResponse.status, 422, "Structurally invalid drafts must never be committed");
assert.equal((await (await request(boardPath)).json()).revision_id, zoneCommit.revision_id, "Rejected commit must not advance the board");

const initialPreferencesResponse = await request("/api/auth/preferences");
assert.equal(initialPreferencesResponse.status, 200, "Initial preferences failed to load");
assert.equal(initialPreferencesResponse.headers.get("Cache-Control"), "no-store");
const defaultPreferences = { theme: null, save_mode: "auto", grid_nm: 100_000, route_angle: "45" };
assert.deepEqual(await initialPreferencesResponse.json(), defaultPreferences);
const settingsResponse = await request("/api/auth/preferences", {
  method: "PATCH", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ theme: "dark", save_mode: "manual", grid_nm: 400_000, route_angle: "90" }),
});
assert.equal(settingsResponse.status, 200, "Account settings update failed");
const updatedPreferences = { theme: "dark", save_mode: "manual", grid_nm: 400_000, route_angle: "90" };
assert.deepEqual(await settingsResponse.json(), updatedPreferences);
const reloadedPreferencesResponse = await request("/api/auth/preferences");
assert.equal(reloadedPreferencesResponse.status, 200, "Account settings reload failed");
assert.deepEqual(await reloadedPreferencesResponse.json(), updatedPreferences);
const unknownSettingResponse = await request("/api/auth/preferences", {
  method: "PATCH", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ unknown_setting: true }),
});
assert.equal(unknownSettingResponse.status, 422, "Unknown account settings must be rejected");
assert.deepEqual(await (await request("/api/auth/preferences")).json(), updatedPreferences);
assert.equal((await (await request(boardPath)).json()).revision_id, zoneCommit.revision_id, "Settings must not mutate board revisions");

const copperZoneId = randomUUID();
const copperZoneOperation = {
  operation_id: randomUUID(), operation_version: 1, type: "add_zone",
  payload: { zone_id: copperZoneId, net_id: netId, layer_ids: [copperLayer.id],
    outline: [{ x: 14_000_000, y: 4_000_000 }, { x: 16_000_000, y: 4_000_000 }, { x: 16_000_000, y: 6_000_000 }, { x: 14_000_000, y: 6_000_000 }] },
};
const copperZoneDraft = { base_revision_id: zoneCommit.revision_id, operations: [copperZoneOperation] };
const copperZonePreviewResponse = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(copperZoneDraft),
});
assert.equal(copperZonePreviewResponse.status, 200, "Copper-zone preview failed");
const copperZonePreview = await copperZonePreviewResponse.json();
assert.equal(copperZonePreview.connectivity.zone_fills.filter(fill => fill.zone_id === copperZoneId).length, 1, "Copper-zone preview must include physical fill");
const copperZoneResponse = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ ...copperZoneDraft, client_commit_id: randomUUID() }),
});
assert.equal(copperZoneResponse.status, 201, "Copper-zone commit failed");
const copperZoneCommit = await copperZoneResponse.json();
assertPreviewMatchesCommit(copperZonePreview, copperZoneCommit, "Copper pour");
const copperZoneRevision = copperZoneCommit.revision_id;
assert.deepEqual((await (await request(boardPath)).json()).connectivity.zone_fills, copperZoneCommit.connectivity.zone_fills, "Reloaded zone fill differs from committed fill");
const deleteNetOperation = { operation_id: randomUUID(), operation_version: 1, type: "delete_net", payload: { net_id: netId } };
const deleteReferencedNet = await request(`${boardPath}/preview`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: copperZoneRevision, operations: [deleteNetOperation] }),
});
assert.equal(deleteReferencedNet.status, 422, "A copper-zone net must not be deleted in preview");
assert.equal((await (await request(boardPath)).json()).revision_id, copperZoneRevision, "Rejected net deletion must not advance the board");
const removeZoneAndNet = await request(`${boardPath}/commits`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ base_revision_id: copperZoneRevision, client_commit_id: randomUUID(), operations: [
    { operation_id: randomUUID(), operation_version: 1, type: "delete_zone", payload: { zone_id: copperZoneId } },
    deleteNetOperation,
  ] }),
});
assert.equal(removeZoneAndNet.status, 201, "Removing a zone and then its net failed");
const cleanedBoard = (await (await request(boardPath)).json()).board;
assert.ok(!cleanedBoard.nets.some(net => net.id === netId));
assert.ok(!cleanedBoard.zones.some(zone => zone.id === copperZoneId));

const logout = await request("/api/auth/logout", { method: "POST" });
assert.equal(logout.status, 204);
applyCookies(logout);
assert.equal(jar.size, 0);
console.log("PASS: session recovery; board preview, commit, conflict, cutout and component edit/reload, keepout DRC, structural save gate, zone/net deletion; account editor settings; logout.");
