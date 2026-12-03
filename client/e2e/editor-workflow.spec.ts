import { randomBytes, randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { MAX_COMMIT_BODY_BYTES } from "../lib/editor-request-limits";

async function isolatedBoard(page: Page): Promise<string> {
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const suffix = randomUUID().replaceAll("-", "");
  const register = await page.request.post("/api/auth/register", {
    headers: { Origin: origin },
    data: {
      email: `browser-${suffix}@example.com`,
      username: `browser_${suffix.slice(0, 20)}`,
      display_name: "Browser regression QA",
      password: randomBytes(32).toString("base64url"),
      cookie_consent: true,
    },
  });
  expect(register.status()).toBe(201);
  const project = await page.request.post("/api/projects", {
    headers: { Origin: origin },
    data: { name: `Browser regression ${suffix}`, description: "Isolated browser workflow check" },
  });
  expect(project.status()).toBe(201);
  const projectId = (await project.json()).project.project_id as string;
  const board = await page.request.post(`/api/projects/${projectId}/boards`, {
    headers: { Origin: origin },
    data: { name: "Browser QA board", width_nm: 20_000_000, height_nm: 20_000_000 },
  });
  expect(board.status()).toBe(201);
  const boardId = (await board.json()).board_id as string;
  return `/projects/${projectId}/boards/${boardId}`;
}

test("KiCad import opens an editable board and preserves a committed change", async ({ page }) => {
  const existingBoardPath = await isolatedBoard(page);
  const projectId = existingBoardPath.split("/")[2];
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);
  const source = `(kicad_pcb (version 20240108) (generator pcbnew)
 (general (thickness 1.6))
 (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) (44 "Edge.Cuts" user))
 (net 0 "") (net 1 "VCC") (net 2 "GND") (net 3 "Réseau")
 (footprint "R_0603" (at 5 5) (property "Reference" "R1")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net 1 "VCC"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 2 "GND")))
 (segment (start 4 5) (end 6 5) (width 0.2) (layer "F.Cu") (net 1))
 (zone (net 2) (net_name "GND") (layer "B.Cu") (priority 2)
  (connect_pads (clearance 0.25)) (min_thickness 0.18)
  (polygon (pts (xy 2 2) (xy 8 2) (xy 8 8) (xy 2 8))))
 (gr_line (start 8 10) (end 0 10) (layer "Edge.Cuts"))
 (gr_arc (start 10 8) (mid 9.414213562 9.414213562) (end 8 10) (layer "Edge.Cuts"))
 (gr_line (start 0 0) (end 10 0) (layer "Edge.Cuts"))
 (gr_line (start 0 10) (end 0 0) (layer "Edge.Cuts"))
 (gr_line (start 10 0) (end 10 8) (layer "Edge.Cuts")))`;

  const importPath = `/projects/${projectId}/imports/kicad`;
  await page.goto(importPath);
  await page.getByLabel("KiCad board file").setInputFiles({
    name: "curved-edge.kicad_pcb",
    mimeType: "text/plain",
    buffer: Buffer.from(source.replace(
      ' (gr_line (start 8 10)',
      ' (gr_arc (start 1 1) (mid 2 2) (end 3 3) (layer "Edge.Cuts"))\n (gr_line (start 8 10)',
    )),
  });
  await page.getByRole("button", { name: "Import board" }).click();
  await expect(page).toHaveURL(importPath);
  await expect(page.getByText(/Arc points are collinear/)).toBeVisible();
  await page.getByLabel("KiCad board file").setInputFiles({
    name: "browser-import.kicad_pcb",
    mimeType: "text/plain",
    buffer: Buffer.from(source),
  });
  await page.getByRole("button", { name: "Import board" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/boards/[a-f0-9-]+$`));
  const boardId = new URL(page.url()).pathname.split("/").at(-1);
  const importedEnvelope = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const imported = importedEnvelope.board;
  expect(imported.components).toHaveLength(1);
  expect(imported.traces).toHaveLength(1);
  expect(imported.zones).toHaveLength(1);
  expect(importedEnvelope.connectivity.zone_fills.filter((fill: { zone_id: string }) => fill.zone_id === imported.zones[0].id)).toHaveLength(1);
  expect(imported.outline.vertices.length).toBeGreaterThan(5);
  expect(imported.nets.map((net: { name: string }) => net.name)).toContain("VCC");
  expect(imported.nets.map((net: { name: string }) => net.name)).toContain("Réseau");
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  const zoneCanvas = page.getByRole("application", { name: "PCB editor canvas" });
  await expect.poll(() => zoneCanvas.evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const scale = Math.min(rect.width, rect.height) * 0.8 / 10_000_000;
    const x = (rect.width - 10_000_000 * scale) / 2 + 3_300_000 * scale;
    const y = (rect.height - 10_000_000 * scale) / 2 + 3_300_000 * scale;
    return canvas.getContext("2d")?.getImageData(Math.round(x * dpr), Math.round(y * dpr), 1, 1).data[0] ?? 0;
  })).toBeGreaterThan(50);
  await page.getByRole("tab", { name: "Board" }).click();
  await expect(page.getByRole("region", { name: "Import fidelity report" })).toContainText("board geometry");
  await expect(page.getByRole("region", { name: "Import fidelity report" })).toContainText("copper zone outline");
  await expect(page.getByRole("region", { name: "Import fidelity report" })).toContainText("0.005 mm");
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "VCC", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "GND", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Réseau", exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "New net name" }).fill("IMPORTED_BOARD_EDIT");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: /Save 1/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "IMPORTED_BOARD_EDIT", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "VCC", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Réseau", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Board" }).click();
  await expect(page.getByRole("region", { name: "Import fidelity report" })).toContainText("board geometry");
  const committed = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board;
  expect(committed.components).toHaveLength(1);
  expect(committed.traces).toHaveLength(1);
  expect(committed.zones).toHaveLength(1);
  expect(committed.nets.map((net: { name: string }) => net.name)).toContain("IMPORTED_BOARD_EDIT");
  expect(committed.nets.map((net: { name: string }) => net.name)).toContain("Réseau");

  await page.getByText("Find board object").click();
  await page.getByLabel("Search by type, number, net, layer, or ID").fill("zone gnd");
  await page.getByRole("button", { name: /Zone 1.*GND.*B.Cu/ }).click();
  const inspector = page.getByRole("region", { name: "Selected board object" });
  await expect(inspector).toContainText("Selected zone");
  await expect(inspector).toContainText("0.25 mm");
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.map(violation => ({ id: violation.id, targets: violation.nodes.map(node => node.target) }))).toEqual([]);
  await inspector.getByRole("button", { name: "Delete selected zone" }).click();
  await expect(page.getByRole("button", { name: "Save 1" })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Erase", exact: true }).click();
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const canvasBounds = await canvas.boundingBox();
  expect(canvasBounds).not.toBeNull();
  const scale = Math.min(canvasBounds!.width, canvasBounds!.height) * 0.8 / 10;
  await canvas.click({ position: { x: canvasBounds!.width / 2, y: canvasBounds!.height / 2 - 3 * scale } });
  await expect(page.locator(".pcb-status").first()).toContainText("Zone queued for removal");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).board.zones).toHaveLength(0);
});

test("settings persist and a net survives editor save and reload", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ }).click();
  await expect(page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" }).click();
  await expect(page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("spinbutton", { name: "Grid spacing in millimetres" }).fill("0.25");
  await page.getByRole("button", { name: "Save grid default" }).click();
  await page.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" }).click();
  await expect(page.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("spinbutton", { name: "Grid spacing in millimetres" })).toHaveValue("0.25");
  await expect(page.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" })).toHaveAttribute("aria-pressed", "true");
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const invalidGrid = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { grid_nm: 999 } });
  expect(invalidGrid.status()).toBe(422);
  expect((await (await page.request.get("/api/auth/preferences")).json()).grid_nm).toBe(250_000);

  await page.goto(boardPath);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Erase" })).toBeVisible();
  await expect(page.getByRole("spinbutton", { name: "Snap grid in millimetres" })).toHaveValue("0.25");
  await expect(page.getByRole("button", { name: "Routing angle: 90 degrees. Switch to 45 degrees" })).toBeVisible();
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("BROWSER_QA_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await expect(page.getByRole("button", { name: "BROWSER_QA_NET", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "BROWSER_QA_NET", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await expect(page.getByRole("button", { name: "BROWSER_QA_NET", exact: true })).toBeVisible();
  await page.getByRole("button", { name: /Save 1/ }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "BROWSER_QA_NET", exact: true })).toBeVisible();
});

test("a draft above the commit limit saves in ordered revisions and remains undoable", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  const baseline = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const operations = Array.from({ length: 1_001 }, (_, index) => ({
    operation_id: randomUUID(), operation_version: 1, type: "create_net",
    payload: { net_id: randomUUID(), name: `BATCH_${index}` },
  }));
  const draft = {
    baseRevisionId: baseline.revision_id,
    baseBoard: baseline.board,
    board: { ...baseline.board, nets: operations.map(operation => ({ id: operation.payload.net_id, name: operation.payload.name, terminal_ids: [] })) },
    operations,
    savedAt: Date.now(),
  };
  await page.goto("/settings");
  await page.evaluate(async ({ boardId: key, draft: value }) => {
    await new Promise<void>((resolve, reject) => {
      const request = indexedDB.open("daedalus-pcb", 1);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains("drafts")) request.result.createObjectStore("drafts"); };
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const transaction = db.transaction("drafts", "readwrite");
        transaction.objectStore("drafts").put(value, key);
        transaction.oncomplete = () => { db.close(); resolve(); };
        transaction.onerror = () => { db.close(); reject(transaction.error); };
      };
    });
  }, { boardId, draft });

  await page.goto(boardPath);
  await expect(page.getByRole("button", { name: "Save 1001" })).toBeVisible();
  await page.getByRole("button", { name: "Save 1001" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible({ timeout: 60_000 });
  const saved = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(saved.board.nets).toHaveLength(1_001);
  expect(saved.revision).toBe(baseline.revision + 2);

  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save 1001" })).toBeVisible();
  await page.getByRole("button", { name: "Save 1001" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible({ timeout: 60_000 });
  const undone = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(undone.board.nets).toHaveLength(0);
  expect(undone.revision).toBe(saved.revision + 2);
});

test("a failed later save batch can undo and redo without resubmitting its invalid tail", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  const baseline = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const operations = Array.from({ length: 1_001 }, (_, index) => ({
    operation_id: randomUUID(), operation_version: 1, type: "create_net",
    payload: { net_id: randomUUID(), name: index === 1_000 ? "" : `PARTIAL_${index}` },
  }));
  const draft = {
    baseRevisionId: baseline.revision_id,
    baseBoard: baseline.board,
    board: { ...baseline.board, nets: operations.map((operation, index) => ({ id: operation.payload.net_id, name: index === 1_000 ? "INVALID_LOCAL" : operation.payload.name, terminal_ids: [] })) },
    operations,
    savedAt: Date.now(),
  };
  await page.goto("/settings");
  await page.evaluate(async ({ boardId: key, draft: value }) => {
    await new Promise<void>((resolve, reject) => {
      const request = indexedDB.open("daedalus-pcb", 1);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains("drafts")) request.result.createObjectStore("drafts"); };
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const transaction = db.transaction("drafts", "readwrite");
        transaction.objectStore("drafts").put(value, key);
        transaction.oncomplete = () => { db.close(); resolve(); };
        transaction.onerror = () => { db.close(); reject(transaction.error); };
      };
    });
  }, { boardId, draft });

  await page.goto(boardPath);
  await page.getByRole("button", { name: "Save 1001" }).click();
  await expect(page.getByText(/1000 of 1001 edits were saved; 1 remain local/)).toBeVisible({ timeout: 60_000 });
  const partial = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(partial.board.nets).toHaveLength(1_000);
  expect(partial.revision).toBe(baseline.revision + 1);
  const remainingDraftBackedUp = await page.evaluate(async (revisionId: string) => {
    const request = indexedDB.open("daedalus-pcb", 1);
    const drafts = await new Promise<Array<{ baseRevisionId?: string; operations?: unknown[]; commitAttempt?: unknown }>>((resolve, reject) => {
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const transaction = db.transaction("drafts", "readonly");
        const read = transaction.objectStore("drafts").getAll();
        read.onsuccess = () => { db.close(); resolve(read.result); };
        read.onerror = () => { db.close(); reject(read.error); };
      };
    });
    return drafts.some(item => item.baseRevisionId === revisionId && item.operations?.length === 1 && !item.commitAttempt);
  }, partial.revision_id);
  expect(remainingDraftBackedUp).toBe(true);

  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save 1000" })).toBeVisible();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save 1" })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: "Save 1000" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible({ timeout: 60_000 });
  const undone = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(undone.board.nets).toHaveLength(0);
  expect(undone.revision).toBe(baseline.revision + 2);
});

test("a later edit survives a permanent failure of an in-flight save", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  const addNet = async (name: string) => {
    await page.getByRole("textbox", { name: "New net name" }).fill(name);
    await page.getByRole("button", { name: "Add net" }).click();
  };
  await addNet("LATE_A");
  let requestStarted!: () => void;
  const started = new Promise<void>(resolve => { requestStarted = resolve; });
  await page.route(new RegExp(`/api/boards/${boardId}/commits$`), async route => {
    requestStarted();
    await new Promise(resolve => setTimeout(resolve, 800));
    await route.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({ error: "Simulated permanent failure" }) });
  });
  await page.getByRole("button", { name: "Save 1" }).click();
  await started;
  await addNet("LATE_B");
  await expect(page.getByText("Simulated permanent failure")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save 2" })).toBeVisible();
  const stored = await page.evaluate(async () => {
    const request = indexedDB.open("daedalus-pcb", 1);
    return await new Promise<{ names: string[]; count: number; hasAttempt: boolean }>((resolve, reject) => {
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        const transaction = db.transaction("drafts", "readonly");
        const read = transaction.objectStore("drafts").getAll();
        read.onsuccess = () => {
          const draft = read.result.find((item: { operations?: unknown[] }) => item?.operations?.length === 2);
          db.close();
          if (!draft) { reject(new Error("Expected a locally backed-up draft.")); return; }
          resolve({ names: draft.board.nets.map((net: { name: string }) => net.name), count: draft.operations.length, hasAttempt: Boolean(draft.commitAttempt) });
        };
        read.onerror = () => { db.close(); reject(read.error); };
      };
    });
  });
  expect(stored).toEqual({ names: ["LATE_A", "LATE_B"], count: 2, hasAttempt: false });
  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "LATE_A", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "LATE_B", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save 2" })).toBeVisible();
  await page.unrouteAll();
  await page.getByRole("button", { name: "Save 2" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const saved = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(saved.board.nets.map((net: { name: string }) => net.name)).toEqual(["LATE_A", "LATE_B"]);
});

for (const committedBeforeFailure of [false, true]) {
  test(`an unconfirmed ${committedBeforeFailure ? "accepted" : "unaccepted"} save survives reload, retries exactly, and remains undoable`, async ({ page }) => {
    const boardPath = await isolatedBoard(page);
    const boardId = boardPath.split("/").at(-1)!;
    const origin = new URL(test.info().project.use.baseURL as string).origin;
    expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
    const baseline = await (await page.request.get(`/api/boards/${boardId}`)).json();
    await page.goto(boardPath);
    await page.getByRole("tab", { name: "Nets" }).click();
    const addNet = async (name: string) => {
      await page.getByRole("textbox", { name: "New net name" }).fill(name);
      await page.getByRole("button", { name: "Add net" }).click();
    };
    const attempts: Array<{ client_commit_id: string; base_revision_id: string; operations: Array<{ payload: { name?: string } }> }> = [];
    await page.route(new RegExp(`/api/boards/${boardId}/commits$`), async route => {
      attempts.push(route.request().postDataJSON());
      if (attempts.length > 1) { await route.continue(); return; }
      if (committedBeforeFailure) {
        const response = await route.fetch();
        expect(response.ok()).toBe(true);
      }
      await route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: "Save acknowledgement unavailable" }) });
    });
    await addNet("UNCERTAIN_A");
    await page.getByRole("button", { name: "Save 1" }).click();
    await expect(page.getByText("Save acknowledgement unavailable")).toBeVisible();
    await expect(page.getByText(/The last save has not been confirmed/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Redo", exact: true })).toBeDisabled();
    const errorBounds = await page.getByText("Save acknowledgement unavailable").boundingBox();
    const recoveryBounds = await page.getByText(/The last save has not been confirmed/).boundingBox();
    expect(errorBounds && recoveryBounds && errorBounds.y + errorBounds.height <= recoveryBounds.y).toBe(true);
    if (!committedBeforeFailure) {
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      await page.screenshot({ path: test.info().outputPath("unconfirmed-save.png") });
    }
    const uncertain = await (await page.request.get(`/api/boards/${boardId}`)).json();
    expect(uncertain.board.nets).toHaveLength(committedBeforeFailure ? 1 : 0);
    await addNet("UNCERTAIN_B");
    await expect.poll(() => page.evaluate(async (commitId: string) => {
      const request = indexedDB.open("daedalus-pcb", 1);
      return await new Promise<boolean>((resolve, reject) => {
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const db = request.result;
          const read = db.transaction("drafts", "readonly").objectStore("drafts").getAll();
          read.onsuccess = () => { db.close(); resolve(read.result.some(draft => draft.operations?.length === 2 && draft.commitAttempt?.id === commitId)); };
          read.onerror = () => { db.close(); reject(read.error); };
        };
      });
    }, attempts[0].client_commit_id)).toBe(true);
    await page.reload();
    await expect(page.getByText(/The last save has not been confirmed/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();
    await page.getByRole("button", { name: "Save 2" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    expect(attempts).toHaveLength(3);
    expect(attempts[1]).toEqual(attempts[0]);
    expect(attempts[2].client_commit_id).not.toBe(attempts[0].client_commit_id);
    expect(attempts[2].operations.map(operation => operation.payload.name)).toEqual(["UNCERTAIN_B"]);
    const saved = await (await page.request.get(`/api/boards/${boardId}`)).json();
    expect(saved.board.nets.map((net: { name: string }) => net.name)).toEqual(["UNCERTAIN_A", "UNCERTAIN_B"]);
    expect(saved.revision).toBe(baseline.revision + 2);
    await expect(page.getByText(/The last save has not been confirmed/)).toHaveCount(0);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await page.getByRole("button", { name: "Save 2" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    const undone = await (await page.request.get(`/api/boards/${boardId}`)).json();
    expect(undone.board.nets).toHaveLength(0);
    expect(undone.revision).toBe(baseline.revision + 3);
  });
}

for (const overlapping of [false, true]) {
  test(`confirming a recovered save preserves ${overlapping ? "overlapping" : "unrelated"} changes from another session`, async ({ page }) => {
    const boardPath = await isolatedBoard(page);
    const boardId = boardPath.split("/").at(-1)!;
    const origin = new URL(test.info().project.use.baseURL as string).origin;
    expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
    await page.goto(boardPath);
    await page.getByRole("tab", { name: "Nets" }).click();
    await page.getByRole("textbox", { name: "New net name" }).fill("RECOVERED_A");
    await page.getByRole("button", { name: "Add net" }).click();
    let intercepted = false;
    await page.route(new RegExp(`/api/boards/${boardId}/commits$`), async route => {
      if (intercepted) { await route.continue(); return; }
      intercepted = true;
      expect((await route.fetch()).ok()).toBe(true);
      await route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: "Save acknowledgement unavailable" }) });
    });
    await page.getByRole("button", { name: "Save 1" }).click();
    await expect(page.getByText("Save acknowledgement unavailable")).toBeVisible();
    const accepted = await (await page.request.get(`/api/boards/${boardId}`)).json();
    const remote = await page.request.post(`/api/boards/${boardId}/commits`, {
      headers: { Origin: origin },
      data: {
        base_revision_id: accepted.revision_id,
        client_commit_id: randomUUID(),
        operations: [{ operation_id: randomUUID(), operation_version: 1, type: overlapping ? "rename_net" : "create_net", payload: { net_id: overlapping ? accepted.board.nets[0].id : randomUUID(), name: "REMOTE_EDIT" } }],
      },
    });
    expect(remote.ok()).toBe(true);
    await page.reload();
    await expect(page.getByText(/The last save has not been confirmed/)).toBeVisible();
    await page.getByRole("button", { name: "Save 1" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    await page.getByRole("tab", { name: "Nets" }).click();
    await expect(page.getByRole("button", { name: "REMOTE_EDIT", exact: true })).toBeVisible();
    if (overlapping) {
      await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();
      await expect(page.getByText(/Earlier Undo history could not be safely restored/)).toBeVisible();
      const unchanged = await (await page.request.get(`/api/boards/${boardId}`)).json();
      expect(unchanged.revision).toBe(accepted.revision + 1);
      expect(unchanged.board.nets.map((net: { name: string }) => net.name)).toEqual(["REMOTE_EDIT"]);
    } else {
      await page.getByRole("button", { name: "Undo", exact: true }).click();
      await expect(page.getByRole("button", { name: "REMOTE_EDIT", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "RECOVERED_A", exact: true })).toHaveCount(0);
      await page.getByRole("button", { name: "Save 1" }).click();
      await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
      const undone = await (await page.request.get(`/api/boards/${boardId}`)).json();
      expect(undone.board.nets.map((net: { name: string }) => net.name)).toEqual(["REMOTE_EDIT"]);
      await page.getByRole("button", { name: "Redo", exact: true }).click();
      await page.getByRole("button", { name: "Save 1" }).click();
      await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
      const redone = await (await page.request.get(`/api/boards/${boardId}`)).json();
      expect(redone.board.nets.map((net: { name: string }) => net.name).sort()).toEqual(["RECOVERED_A", "REMOTE_EDIT"]);
    }
  });
}

test("unavailable draft storage warns before editing and still permits a durable server save", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.addInitScript(() => {
    indexedDB.open = () => { throw new DOMException("Storage disabled for this workflow check", "SecurityError"); };
  });
  await page.goto(boardPath);
  await expect(page.getByText(/Local drafts could not be read/)).toBeVisible();
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("SERVER_SAVED_WITHOUT_LOCAL_STORAGE");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const saved = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(saved.board.nets.map((net: { name: string }) => net.name)).toEqual(["SERVER_SAVED_WITHOUT_LOCAL_STORAGE"]);
  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "SERVER_SAVED_WITHOUT_LOCAL_STORAGE", exact: true })).toBeVisible();
});

test("the command palette supports keyboard navigation, save, and focus restoration", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  const commands = page.getByRole("button", { name: /^Commands/ });
  await commands.focus();
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Commands & Shortcuts" });
  const search = dialog.getByRole("searchbox", { name: "Search commands" });
  await expect(search).toBeFocused();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await search.fill("undo");
  await expect(dialog.getByRole("button", { name: "Undo edit" })).toBeDisabled();
  await search.press("Enter");
  await expect(dialog).toBeVisible();
  await search.fill("fit");
  await search.press("ArrowDown");
  await expect(dialog.getByRole("button", { name: "Fit board in view" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(commands).toBeFocused();
  await commands.click();
  await search.fill("no such editor command");
  await expect(dialog.getByText("No matching commands.")).toBeVisible();
  await search.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(commands).toBeFocused();
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("PALETTE_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.keyboard.press("Control+k");
  await search.fill("save");
  await search.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "PALETTE_NET", exact: true })).toBeVisible();
});

test("editor and settings APIs reject foreign accounts, missing credentials, and cross-origin mutations", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const boardApi = `/api/boards/${boardId}`;
  const baseURL = test.info().project.use.baseURL as string;
  const origin = new URL(baseURL).origin;
  const baseline = await (await page.request.get(boardApi)).json();
  const preferences = await (await page.request.get("/api/auth/preferences")).json();
  const owner = (await (await page.request.get("/api/auth/session")).json()).user;
  const operations = [{ operation_id: randomUUID(), operation_version: 1, type: "create_net", payload: { net_id: randomUUID(), name: "UNAUTHORIZED_EDIT" } }];
  const preview = { base_revision_id: baseline.revision_id, operations };
  const commit = { ...preview, client_commit_id: randomUUID() };
  const foreignOrigin = "https://foreign-origin.invalid";
  expect((await page.request.post(`${boardApi}/commits`, { headers: { Origin: foreignOrigin }, data: commit })).status()).toBe(403);
  expect((await page.request.post(`${boardApi}/preview`, { headers: { Origin: foreignOrigin }, data: preview })).status()).toBe(403);
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: foreignOrigin }, data: { save_mode: preferences.save_mode === "auto" ? "manual" : "auto" } })).status()).toBe(403);

  const otherContext = await browser.newContext({ baseURL });
  const anonymousContext = await browser.newContext({ baseURL });
  try {
    const other = await otherContext.newPage();
    await isolatedBoard(other);
    expect((await other.request.get(boardApi)).status()).toBe(404);
    expect((await other.request.post(`${boardApi}/preview`, { headers: { Origin: origin }, data: preview })).status()).toBe(404);
    expect((await other.request.post(`${boardApi}/commits`, { headers: { Origin: origin }, data: commit })).status()).toBe(404);
    expect((await other.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { user_id: owner.user_id, save_mode: "manual" } })).status()).toBe(422);
    expect((await anonymousContext.request.get(boardApi)).status()).toBe(401);
    expect((await anonymousContext.request.get("/api/auth/preferences")).status()).toBe(401);
    expect((await anonymousContext.request.post(`${boardApi}/commits`, { headers: { Origin: origin }, data: commit })).status()).toBe(401);
  } finally {
    await otherContext.close();
    await anonymousContext.close();
  }
  const unchanged = await (await page.request.get(boardApi)).json();
  expect(unchanged.revision_id).toBe(baseline.revision_id);
  expect(unchanged.board).toEqual(baseline.board);
  expect(await (await page.request.get("/api/auth/preferences")).json()).toEqual(preferences);
});

test("an oversized editor commit is rejected before JSON parsing or board mutation", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1)!;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const baseline = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const response = await page.request.post(`/api/boards/${boardId}/commits`, {
    headers: { Origin: origin, "Content-Type": "application/json" },
    data: JSON.stringify({ padding: "x".repeat(MAX_COMMIT_BODY_BYTES) }),
  });
  expect(response.status()).toBe(413);
  expect((await response.json()).error).toMatch(/too large/i);
  const after = await (await page.request.get(`/api/boards/${boardId}`)).json();
  expect(after.revision_id).toBe(baseline.revision_id);
});

test("rapid edits coalesce overlapping previews and validate the latest draft", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  let active = 0;
  let peakActive = 0;
  const previewSizes: number[] = [];
  let firstStarted!: () => void;
  const firstPreview = new Promise<void>(resolve => { firstStarted = resolve; });
  await page.route(/\/api\/boards\/[^/]+\/preview$/, async route => {
    active += 1;
    peakActive = Math.max(peakActive, active);
    previewSizes.push(route.request().postDataJSON().operations.length);
    if (previewSizes.length === 1) firstStarted();
    try {
      await new Promise(resolve => setTimeout(resolve, 800));
      await route.continue();
    } finally { active -= 1; }
  });
  await page.getByRole("tab", { name: "Nets" }).click();
  const addNet = async (name: string) => {
    await page.getByRole("textbox", { name: "New net name" }).fill(name);
    await page.getByRole("button", { name: "Add net" }).click();
  };
  await addNet("QUEUE_A");
  await firstPreview;
  await addNet("QUEUE_B");
  await addNet("QUEUE_C");
  await expect(page.getByRole("button", { name: "Save 3" })).toBeVisible();
  await expect.poll(() => previewSizes.at(-1), { timeout: 15_000 }).toBe(3);
  await expect.poll(() => active, { timeout: 15_000 }).toBe(0);
  expect(peakActive).toBe(1);
  expect(previewSizes).toEqual([1, 3]);
});

test("a rate-limited preview waits for Retry-After and then checks the latest draft", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  const previewSizes: number[] = [];
  await page.route(/\/api\/boards\/[^/]+\/preview$/, async route => {
    previewSizes.push(route.request().postDataJSON().operations.length);
    if (previewSizes.length === 1) {
      await route.fulfill({ status: 429, headers: { "Content-Type": "application/json", "Retry-After": "2" }, body: JSON.stringify({ error: "Preview rate limit exceeded" }) });
    } else await route.continue();
  });
  await page.getByRole("tab", { name: "Nets" }).click();
  const addNet = async (name: string) => {
    await page.getByRole("textbox", { name: "New net name" }).fill(name);
    await page.getByRole("button", { name: "Add net" }).click();
  };
  await addNet("COOLDOWN_A");
  await expect(page.getByText(/Live validation is rate-limited; retrying automatically/)).toBeVisible();
  await addNet("COOLDOWN_B");
  await page.waitForTimeout(600);
  expect(previewSizes).toEqual([1]);
  await expect.poll(() => previewSizes.at(-1), { timeout: 10_000 }).toBe(2);
  await expect.poll(() => previewSizes.length, { timeout: 10_000 }).toBe(2);
  await expect(page.getByText(/Live validation is rate-limited; retrying automatically/)).toBeHidden();
});

test("canvas zone authoring saves a filled, holed zone and keeps edits reversible", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const boardApi = `/api/boards/${boardId}`;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("ZONE_QA");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const bounds = await canvas.boundingBox();
  expect(bounds).not.toBeNull();
  const scale = Math.min(bounds!.width, bounds!.height) * 0.8 / 20;
  const clickAt = async (x: number, y: number) => canvas.click({ position: {
    x: (bounds!.width - 20 * scale) / 2 + x * scale,
    y: (bounds!.height - 20 * scale) / 2 + y * scale,
  } });
  await page.getByRole("button", { name: "Zone", exact: true }).click();
  const editor = page.getByRole("region", { name: "Zone editor" });
  await expect(editor).toBeVisible();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.map(violation => ({ id: violation.id, targets: violation.nodes.map(node => node.target) }))).toEqual([]);
  await clickAt(3, 3);
  await canvas.press("Escape");
  await expect(editor).toHaveCount(0);
  expect((await (await page.request.get(boardApi)).json()).board.zones).toHaveLength(0);
  await page.getByRole("button", { name: "Zone", exact: true }).click();
  await expect(editor.getByRole("combobox", { name: "Zone net" })).not.toHaveValue("");
  await editor.getByRole("checkbox", { name: "B.Cu" }).check();
  await clickAt(3, 3); await clickAt(9, 3); await clickAt(9, 9); await clickAt(3, 9);
  await editor.getByRole("button", { name: "Finish outline" }).click();
  await editor.getByRole("button", { name: "Draw hole" }).click();
  await clickAt(4, 4); await clickAt(5, 4); await clickAt(5, 5); await clickAt(4, 5);
  await editor.getByRole("button", { name: "Finish hole" }).click();
  await editor.getByRole("textbox", { name: "Zone clearance in millimetres" }).fill("0.3");
  await editor.getByRole("textbox", { name: "Zone minimum thickness in millimetres" }).fill("0.2");
  await editor.getByRole("textbox", { name: "Zone priority" }).fill("2");
  await editor.getByRole("button", { name: "Queue zone", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save 1" })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const first = await (await page.request.get(boardApi)).json();
  expect(first.board.zones).toHaveLength(1);
  expect(first.board.zones[0].holes).toHaveLength(1);
  expect(first.board.zones[0].layer_ids).toHaveLength(2);
  expect(first.board.zones[0].clearance_nm).toBe(300_000);
  expect(first.connectivity.zone_fills.some((fill: { zone_id: string; holes: unknown[] }) => fill.zone_id === first.board.zones[0].id && fill.holes.length === 1)).toBe(true);

  await page.reload();
  await page.getByRole("tab", { name: "Board" }).click();
  await page.getByText("Find board object").click();
  await page.getByLabel("Search by type, number, net, layer, or ID").fill("zone zone_qa");
  await page.getByRole("button", { name: /Zone 1.*ZONE_QA.*F.Cu/ }).click();
  const inspector = page.getByRole("region", { name: "Selected board object" });
  await inspector.getByRole("button", { name: "Edit selected zone" }).click();
  await editor.getByRole("textbox", { name: "Zone priority" }).fill("3");
  await editor.getByRole("button", { name: "Queue zone update" }).click();
  await expect(page.getByRole("button", { name: "Save 2" })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await page.getByRole("button", { name: "Save 2" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const updated = await (await page.request.get(boardApi)).json();
  expect(updated.board.zones[0].id).toBe(first.board.zones[0].id);
  expect(updated.board.zones[0].priority).toBe(3);
  expect(updated.board.zones[0].holes).toHaveLength(1);

  await inspector.getByRole("button", { name: "Edit selected zone" }).click();
  await page.getByRole("button", { name: "Fit", exact: true }).click();
  page.once("dialog", dialog => dialog.accept());
  await editor.getByRole("button", { name: "Redraw outline" }).click();
  await clickAt(2, 2); await clickAt(10, 2); await clickAt(10, 10); await clickAt(2, 10);
  await editor.getByRole("button", { name: "Finish outline" }).click();
  await editor.getByRole("button", { name: "Draw hole" }).click();
  await clickAt(4, 4); await clickAt(5, 4); await clickAt(5, 5); await clickAt(4, 5);
  await editor.getByRole("button", { name: "Finish hole" }).click();
  await editor.getByRole("button", { name: "Queue zone update" }).click();
  await page.getByRole("button", { name: "Save 2" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const redrawn = await (await page.request.get(boardApi)).json();
  expect(redrawn.board.zones[0].id).toBe(first.board.zones[0].id);
  expect(redrawn.board.zones[0].outline.vertices[0]).toEqual({ x: 2_000_000, y: 2_000_000 });
  expect(redrawn.board.zones[0].holes).toHaveLength(1);

  await page.getByRole("button", { name: "Zone", exact: true }).click();
  await page.getByRole("button", { name: "Fit", exact: true }).click();
  await editor.getByRole("combobox", { name: "Zone type" }).selectOption("keepout");
  await clickAt(12, 12); await clickAt(16, 12); await clickAt(16, 16); await clickAt(12, 16);
  await editor.getByRole("button", { name: "Finish outline" }).click();
  await editor.getByRole("button", { name: "Queue zone", exact: true }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const withKeepout = await (await page.request.get(boardApi)).json();
  const keepout = withKeepout.board.zones.find((zone: { keepout: boolean }) => zone.keepout);
  expect(keepout?.net_id).toBeNull();
  expect(withKeepout.connectivity.zone_fills.some((fill: { zone_id: string }) => fill.zone_id === keepout.id)).toBe(false);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Tools", exact: true }).click();
  const tools = page.getByRole("group", { name: "More board tools" });
  await tools.getByRole("button", { name: "Zone", exact: true }).click();
  await expect(tools).toBeHidden();
  await expect(page.getByRole("region", { name: "Zone editor" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
});

test("an unsaved draft survives reload and remains undoable before saving", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("RECOVERED_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await expect(page.getByRole("button", { name: "RECOVERED_NET", exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("button", { name: "RECOVERED_NET", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save 1" })).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).board.nets).toHaveLength(0);

  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "RECOVERED_NET", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await expect(page.getByRole("button", { name: "RECOVERED_NET", exact: true })).toBeVisible();
  const commitResponse = page.waitForResponse(response =>
    response.url().includes(`/api/boards/${boardId}/commits`) && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Save 1" }).click();
  expect((await commitResponse).status()).toBe(201);
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).board.nets.map((net: { name: string }) => net.name)).toContain("RECOVERED_NET");
});

test("settings persist across sessions without crossing accounts", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const secondContext = await browser.newContext();
  const otherAccountContext = await browser.newContext();
  try {
    await secondContext.addCookies(await page.context().cookies());
    const second = await secondContext.newPage();
    await page.goto("/settings");
    await second.goto("/settings");
    const themeOnFirst = page.getByRole("group", { name: "Theme" });
    const saveOnFirst = page.getByRole("group", { name: "Save mode" });
    const themeOnSecond = second.getByRole("group", { name: "Theme" });
    const saveOnSecond = second.getByRole("group", { name: "Save mode" });
    await expect(themeOnFirst.getByRole("button", { name: "Light" })).toHaveAttribute("aria-pressed", "true");
    await expect(themeOnSecond.getByRole("button", { name: "Light" })).toHaveAttribute("aria-pressed", "true");

    await themeOnSecond.getByRole("button", { name: "Dark" }).click();
    await expect(themeOnSecond.getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
    await page.reload();
    await expect(themeOnFirst.getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

    await saveOnFirst.getByRole("button", { name: /Manual/ }).click();
    await expect(saveOnFirst.getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("spinbutton", { name: "Grid spacing in millimetres" }).fill("0.5");
    await page.getByRole("button", { name: "Save grid default" }).click();
    await page.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" }).click();
    await expect(page.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" })).toHaveAttribute("aria-pressed", "true");
    await second.reload();
    await expect(saveOnSecond.getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");
    await expect(second.getByRole("spinbutton", { name: "Grid spacing in millimetres" })).toHaveValue("0.5");
    await expect(second.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "90° bends" })).toHaveAttribute("aria-pressed", "true");

    const sameBrowserTab = await page.context().newPage();
    await sameBrowserTab.goto("/settings");
    await expect(sameBrowserTab.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
    await sameBrowserTab.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Light" }).click();
    await expect(themeOnFirst.getByRole("button", { name: "Light" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

    const otherAccount = await otherAccountContext.newPage();
    await isolatedBoard(otherAccount);
    await otherAccount.goto("/settings");
    await expect(otherAccount.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Light" })).toHaveAttribute("aria-pressed", "true");
    await expect(otherAccount.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Autosave/ })).toHaveAttribute("aria-pressed", "true");
    await expect(otherAccount.getByRole("spinbutton", { name: "Grid spacing in millimetres" })).toHaveValue("0.1");
    await expect(otherAccount.getByRole("group", { name: "Default routing angle" }).getByRole("button", { name: "45° bends" })).toHaveAttribute("aria-pressed", "true");
    const privateBoard = await otherAccount.request.get(`/api/boards/${boardPath.split("/").at(-1)}`);
    expect([403, 404]).toContain(privateBoard.status());
  } finally {
    await secondContext.close();
    await otherAccountContext.close();
  }
});

test("concurrent first settings writes merge without losing fields", async ({ page }) => {
  await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const updates = await Promise.all([
    page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { theme: "dark" } }),
    page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { grid_nm: 400_000 } }),
    page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { route_angle: "90" } }),
  ]);
  expect(updates.map(response => response.status())).toEqual([200, 200, 200]);
  const preferences = await (await page.request.get("/api/auth/preferences")).json();
  expect(preferences).toMatchObject({ theme: "dark", save_mode: "auto", grid_nm: 400_000, route_angle: "90" });
});

test("draft validation reports an open net and retains the finding after save", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("OPEN_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: "Place", exact: true }).click();
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const rect = await canvas.boundingBox();
  expect(rect).not.toBeNull();
  await page.mouse.click(rect!.x + rect!.width / 2, rect!.y + rect!.height / 2);
  const componentSelect = page.getByRole("combobox", { name: "Selected component" });
  const componentId = await componentSelect.locator("option").nth(1).getAttribute("value");
  expect(componentId).toBeTruthy();
  await componentSelect.selectOption(componentId!);
  await page.getByText("Pad nets", { exact: true }).click();
  await page.getByRole("combobox", { name: "Pad 1 net" }).selectOption({ label: "OPEN_NET" });
  await page.getByRole("combobox", { name: "Pad 2 net" }).selectOption({ label: "OPEN_NET" });
  await expect(page.getByRole("button", { name: /^Save [1-9]/ })).toBeVisible();
  expect((await (await page.request.get(`/api/boards/${boardId}`)).json()).board.components).toHaveLength(0);

  await page.getByRole("button", { name: /^(Validate|Issues found)$/ }).click();
  await expect(page.getByRole("button", { name: "Issues found" })).toBeVisible();
  const openNetIssue = page.getByRole("button", { name: /Expected net is physically open/ });
  await expect(openNetIssue).toBeVisible();
  await componentSelect.selectOption("");
  await openNetIssue.click();
  await expect(componentSelect).toHaveValue(componentId!);
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: /^(Validate|Issues found)$/ }).click();
  await expect(page.getByRole("button", { name: /Expected net is physically open/ })).toBeVisible();
});

test("large net lists stay bounded, searchable, and keyboard reachable", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const initial = await (await page.request.get(`/api/boards/${boardId}`)).json();
  const operations = Array.from({ length: 61 }, (_, index) => ({
    operation_id: randomUUID(), operation_version: 1, type: "create_net",
    payload: { net_id: randomUUID(), name: `NET_${String(index + 1).padStart(3, "0")}` },
  }));
  const committed = await page.request.post(`/api/boards/${boardId}/commits`, {
    headers: { Origin: origin },
    data: { base_revision_id: initial.revision_id, client_commit_id: randomUUID(), operations },
  });
  expect(committed.status()).toBe(201);
  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  const list = page.locator(".pcb-net-list");
  await expect(list.getByRole("button")).toHaveCount(50);
  await expect(list.getByRole("button", { name: "NET_061" })).toHaveCount(0);
  await page.getByRole("button", { name: "Next nets" }).click();
  await expect(list.getByRole("button")).toHaveCount(11);
  await expect(list.getByRole("button", { name: "NET_061" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search nets" }).fill("NET_017");
  await expect(list.getByRole("button")).toHaveCount(1);
  await list.getByRole("button", { name: "NET_017" }).focus();
  await page.keyboard.press("Enter");
  await expect(list.getByRole("button", { name: "NET_017" })).toHaveAttribute("aria-pressed", "true");
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.map(violation => ({ id: violation.id, targets: violation.nodes.map(node => node.target) }))).toEqual([]);
});

test("project catalog placement previews and saves the same versioned component", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const projectId = boardPath.split("/")[2];
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  expect((await page.request.patch("/api/auth/preferences", { headers, data: { save_mode: "manual" } })).status()).toBe(200);
  const pinIds = [randomUUID(), randomUUID()];
  const padIds = [randomUUID(), randomUUID()];
  const definition = await page.request.post(`/api/projects/${projectId}/component-definitions`, {
    headers,
    data: { name: "Catalog display name", payload: {
      generic_type: "connector", manufacturer: "Acme", mpn: "C-2",
      pins: [
        { pin_id: pinIds[0], number: "1", required: true },
        { pin_id: pinIds[1], number: "2" },
      ],
    } },
  });
  expect(definition.status()).toBe(201);
  const footprint = await page.request.post(`/api/projects/${projectId}/footprint-definitions`, {
    headers,
    data: { name: "Footprint display name", payload: { name: "Connector_2", pads: [
      { pad_id: padIds[0], number: "1", x_nm: -1_000_000, y_nm: 0, size_x_nm: 1_000_000, size_y_nm: 1_000_000, copper_sides: ["top", "bottom"] },
      { pad_id: padIds[1], number: "2", x_nm: 1_000_000, y_nm: 0, size_x_nm: 1_000_000, size_y_nm: 1_000_000, copper_sides: ["bottom"] },
    ] } },
  });
  expect(footprint.status()).toBe(201);
  const definitionId = (await definition.json()).component_definition_version_id;
  const footprintId = (await footprint.json()).footprint_definition_version_id;
  await page.goto(boardPath);
  await page.getByRole("button", { name: "Library", exact: true }).click();
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const rect = await canvas.boundingBox();
  expect(rect).not.toBeNull();
  const previewResponse = page.waitForResponse(response => response.url().endsWith(`/api/boards/${boardId}/preview`) && response.request().method() === "POST");
  await page.mouse.click(rect!.x + rect!.width / 2, rect!.y + rect!.height / 2);
  const preview = await (await previewResponse).json();
  const previewDefinition = preview.board.component_definitions.find((item: { id: string }) => item.id === definitionId);
  const previewFootprint = preview.board.footprint_definitions.find((item: { id: string }) => item.id === footprintId);
  expect(previewDefinition).toMatchObject({ id: definitionId, generic_type: "connector", name: "connector", manufacturer: "Acme", mpn: "C-2", version: 1 });
  expect(previewDefinition.pins[0]).toMatchObject({ id: pinIds[0], required: true, electrical_type: "unspecified" });
  expect(previewFootprint).toMatchObject({ id: footprintId, name: "Connector_2", version: 1 });
  expect(preview.board.terminals).toHaveLength(2);
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board;
  expect(saved.component_definitions.find((item: { id: string }) => item.id === definitionId)).toEqual(previewDefinition);
  expect(saved.footprint_definitions.find((item: { id: string }) => item.id === footprintId)).toEqual(previewFootprint);
  expect(saved.terminals).toEqual(preview.board.terminals);
  await expect(page.getByRole("combobox", { name: "Selected component" }).locator("option")).toHaveCount(2);
});

test("component actions work without keyboard shortcuts and survive save", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("button", { name: "Place", exact: true }).click();
  const rect = await page.getByRole("application", { name: "PCB editor canvas" }).boundingBox();
  expect(rect).not.toBeNull();
  await page.mouse.click(rect!.x + rect!.width / 2, rect!.y + rect!.height / 2);
  const componentSelect = page.getByRole("combobox", { name: "Selected component" });
  const componentId = await componentSelect.locator("option").nth(1).getAttribute("value");
  expect(componentId).toBeTruthy();
  await componentSelect.selectOption(componentId!);

  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.map(violation => ({ id: violation.id, targets: violation.nodes.map(node => node.target) }))).toEqual([]);
  await page.getByRole("button", { name: "Rotate 90°" }).click();
  await page.getByRole("button", { name: "Flip side" }).click();
  await page.getByRole("button", { name: "Lock component" }).click();
  const pendingBeforeBlockedAction = await page.getByRole("button", { name: /^Save [1-9]/ }).textContent();
  await page.getByRole("button", { name: "Rotate 90°" }).click();
  await expect(page.locator(".pcb-status").first()).toContainText("Unlock every selected component");
  await expect(page.getByRole("button", { name: pendingBeforeBlockedAction! })).toBeVisible();
  await page.getByRole("button", { name: "Unlock component" }).click();
  await page.getByRole("button", { name: "Delete component" }).click();
  await expect(componentSelect.locator("option")).toHaveCount(1);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(componentSelect.locator("option")).toHaveCount(2);
  const commitResponse = page.waitForResponse(response =>
    response.url().includes(`/api/boards/${boardId}/commits`) && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  expect((await commitResponse).status()).toBe(201);
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board.components[0];
  expect(saved.id).toBe(componentId);
  expect(saved.rotation_degrees).toBe(90);
  expect(saved.side).toBe("bottom");
  expect(saved.locked).toBe(false);

  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await page.getByRole("button", { name: "Board details" }).click();
  await componentSelect.selectOption(componentId!);
  await expect(page.getByRole("group", { name: "Selected component actions" })).toBeVisible();
  await page.getByRole("button", { name: "Rotate 90°" }).click();
  await expect(page.getByRole("button", { name: /^Save [1-9]/ })).toBeVisible();
  const toolsButton = page.getByRole("button", { name: "Tools", exact: true });
  const tools = page.getByRole("group", { name: "More board tools" });
  await toolsButton.click();
  await tools.getByRole("button", { name: "Undo", exact: true }).click();
  await toolsButton.click();
  await page.getByRole("button", { name: "Select", exact: true }).click();
  await page.keyboard.press("r");
  await expect(page.getByRole("button", { name: /^Save [1-9]/ })).toBeVisible();
  await toolsButton.click();
  await tools.getByRole("button", { name: "Undo", exact: true }).click();
});

test("narrow editor keeps its canvas and essential controls reachable", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(boardPath);
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  await expect(canvas).toBeVisible();
  await expect(page.getByRole("heading", { name: "Browser QA board", level: 1 })).toBeVisible();
  const skipLink = page.getByRole("link", { name: "Skip to board canvas" });
  await page.keyboard.press("Tab");
  await expect(skipLink).toBeFocused();
  await expect(skipLink).toBeInViewport();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "Board canvas" })).toBeFocused();
  await canvas.focus();
  expect(await canvas.evaluate(element => getComputedStyle(element).outlineStyle)).toBe("solid");
  const eraser = page.getByRole("button", { name: "Erase", exact: true });
  await expect(eraser).toBeVisible();
  await eraser.click();
  await expect(eraser).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("tab", { name: "Nets" })).toBeVisible();
  await page.getByRole("tab", { name: "Nets" }).click();
  const netName = page.getByRole("textbox", { name: "New net name" });
  await expect(netName).toBeVisible();
  await netName.fill("FOCUS_TEST");
  await page.getByRole("button", { name: "Add net" }).click();
  const ruleClass = page.getByRole("combobox", { name: "Rule class" });
  await ruleClass.focus();
  expect(await ruleClass.evaluate(element => getComputedStyle(element).outlineStyle)).toBe("solid");
  const horizontalOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(horizontalOverflow).toBe(false);

  const tools = page.getByRole("button", { name: "Tools", exact: true });
  const outline = page.getByRole("group", { name: "More board tools" }).getByRole("button", { name: "Outline", exact: true });
  const inspector = page.getByRole("complementary", { name: "Board properties" });
  const outlineVertex = inspector.getByRole("combobox", { name: "Selected outline vertex" });
  await tools.click();
  await outline.click();
  await expect(outlineVertex).toBeVisible();
  await inspector.getByText("Geometry", { exact: true }).click();
  await expect(outlineVertex).toBeHidden();
  await tools.click();
  await outline.click();
  await expect(outlineVertex).toBeVisible();
  await inspector.getByRole("button", { name: "Close", exact: true }).click();
  await expect(inspector).toBeHidden();
  await expect(page.getByRole("button", { name: "Board details" })).toBeFocused();
});

test("canvas eraser removes a track with undo, redo, save, and reload", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const boardApi = `/api/boards/${boardId}`;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const loaded = await (await page.request.get(boardApi)).json();
  const copperLayer = loaded.board.layers.find((layer: { kind: string; enabled: boolean }) => layer.enabled && layer.kind.startsWith("copper"));
  expect(copperLayer).toBeTruthy();
  const netId = randomUUID();
  const trackId = randomUUID();
  const seeded = await page.request.post(`${boardApi}/commits`, {
    headers: { Origin: origin },
    data: { base_revision_id: loaded.revision_id, client_commit_id: randomUUID(), operations: [
      { operation_id: randomUUID(), operation_version: 1, type: "create_net", payload: { net_id: netId, name: "ERASER_TEST" } },
      { operation_id: randomUUID(), operation_version: 1, type: "add_track_segment", payload: {
        track_id: trackId, net_id: netId, layer_id: copperLayer.id, width_nm: 200_000,
        start: { x: 5_000_000, y: 10_000_000 }, end: { x: 15_000_000, y: 10_000_000 },
      } },
    ] },
  });
  expect(seeded.status()).toBe(201);
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  await expect(canvas).toBeVisible();
  await page.getByRole("button", { name: "Erase", exact: true }).click();
  await canvas.click();
  await expect(page.locator(".pcb-status").first()).toContainText("Track queued for removal");
  const beforeSave = await (await page.request.get(boardApi)).json();
  expect(beforeSave.board.traces.some((track: { id: string }) => track.id === trackId)).toBe(true);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await canvas.click();
  await expect(page.locator(".pcb-status").first()).toContainText("Track queued for removal");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save 1" })).toBeVisible();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const persisted = await (await page.request.get(boardApi)).json();
  expect(persisted.board.traces.some((track: { id: string }) => track.id === trackId)).toBe(false);
});

test("route tool commits a canvas-drawn track on the selected net", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const boardApi = `/api/boards/${boardId}`;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("ROUTED_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await expect(page.getByRole("button", { name: "ROUTED_NET", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Route", exact: true }).click();
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const rect = await canvas.boundingBox();
  expect(rect).not.toBeNull();
  const halfSegmentPixels = Math.min(rect!.width, rect!.height) * 0.08;
  const middleX = rect!.x + rect!.width / 2;
  const middleY = rect!.y + rect!.height / 2;
  await page.mouse.click(middleX - halfSegmentPixels, middleY);
  await expect(page.locator(".pcb-status").first()).toContainText("Route started");
  await page.mouse.click(middleX + halfSegmentPixels, middleY);
  await expect(page.locator(".pcb-status").first()).toContainText("Waypoint added");
  expect((await (await page.request.get(boardApi)).json()).board.traces).toHaveLength(0);
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const persisted = (await (await page.request.get(boardApi)).json()).board;
  const net = persisted.nets.find((item: { name: string }) => item.name === "ROUTED_NET");
  expect(net).toBeTruthy();
  expect(persisted.traces).toHaveLength(1);
  expect(persisted.traces[0].net_id).toBe(net.id);
});

test("routing through a via changes copper layers without drilling twice", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("VIA_ROUTE");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: "Route", exact: true }).click();
  const rect = await page.getByRole("application", { name: "PCB editor canvas" }).boundingBox();
  expect(rect).not.toBeNull();
  const x = rect!.x + rect!.width / 2;
  const y = rect!.y + rect!.height / 2;
  const offset = Math.min(rect!.width, rect!.height) * 0.08;
  await page.mouse.click(x - offset, y);
  await page.mouse.click(x, y);
  await expect(page.locator(".pcb-status").first()).toContainText("Waypoint added");
  await page.keyboard.press("v");
  await expect(page.locator(".pcb-status").first()).toContainText("Continue routing on B.Cu");
  await page.keyboard.press("v");
  await expect(page.locator(".pcb-status").first()).toContainText("Continue routing on F.Cu");
  await page.keyboard.press("v");
  await expect(page.locator(".pcb-status").first()).toContainText("Continue routing on B.Cu");
  await page.mouse.click(x + offset, y);
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.reload();
  const saved = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board;
  const net = saved.nets.find((item: { name: string }) => item.name === "VIA_ROUTE");
  expect(net).toBeTruthy();
  expect(saved.vias).toHaveLength(1);
  expect(saved.vias[0].net_id).toBe(net.id);
  expect(saved.traces).toHaveLength(2);
  expect(new Set(saved.traces.map((trace: { layer_id: string }) => trace.layer_id)).size).toBe(2);

  await page.getByRole("tab", { name: "Board" }).click();
  await page.getByRole("button", { name: "Hide F.Cu" }).click();
  await page.getByRole("button", { name: "Hide B.Cu" }).click();
  await page.getByRole("button", { name: "Erase", exact: true }).click();
  const reloadedCanvas = await page.getByRole("application", { name: "PCB editor canvas" }).boundingBox();
  expect(reloadedCanvas).not.toBeNull();
  const viaX = reloadedCanvas!.x + reloadedCanvas!.width / 2;
  const viaY = reloadedCanvas!.y + reloadedCanvas!.height / 2;
  await page.mouse.click(viaX, viaY);
  await expect(page.locator(".pcb-status").first()).toContainText("No visible track, via, graphic, or zone edge");
  await page.getByRole("button", { name: "Show F.Cu" }).click();
  await page.mouse.click(viaX, viaY);
  await page.getByRole("button", { name: /^Save [1-9]/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  const erased = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board;
  expect(erased.vias).toHaveLength(0);
});

test("switching tools cancels an unfinished graphic without creating a stray line", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  const canvas = page.getByRole("application", { name: "PCB editor canvas" });
  const rect = await canvas.boundingBox();
  expect(rect).not.toBeNull();
  const x = rect!.x + rect!.width / 2;
  const y = rect!.y + rect!.height / 2;
  await page.getByRole("button", { name: "Graphic", exact: true }).click();
  await page.mouse.click(x - 30, y);
  await expect(page.locator(".pcb-status").first()).toContainText("Graphic: choose the end point");
  await page.getByRole("button", { name: "Select", exact: true }).click();
  await page.getByRole("button", { name: "Graphic", exact: true }).click();
  await page.mouse.click(x + 30, y);
  await expect(page.locator(".pcb-status").first()).toContainText("Graphic: choose the end point");
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
});

test("stale local draft rebases across two browser contexts without losing either net", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const boardApi = `/api/boards/${boardId}`;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("LOCAL_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await expect(page.getByRole("button", { name: "LOCAL_NET", exact: true })).toBeVisible();

  const secondContext = await browser.newContext({ baseURL: origin });
  try {
    await secondContext.addCookies(await page.context().cookies());
    const other = await secondContext.newPage();
    await other.goto(boardPath);
    await other.getByRole("tab", { name: "Nets" }).click();
    await other.getByRole("textbox", { name: "New net name" }).fill("REMOTE_NET");
    await other.getByRole("button", { name: "Add net" }).click();
    await other.getByRole("button", { name: "Save 1" }).click();
    await expect(other.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

    const conflict = page.getByRole("alertdialog", { name: "Board revision conflict" });
    if (!(await conflict.isVisible())) await page.getByRole("button", { name: "Save 1" }).click();
    await expect(conflict).toBeVisible();
    await expect(conflict).toContainText("local edit is still intact");
    await conflict.getByRole("button", { name: "Apply my draft to latest" }).click();
    await expect(conflict).toHaveCount(0);
    await expect(page.getByRole("button", { name: "LOCAL_NET", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "REMOTE_NET", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Save 1" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    await page.reload();
    const persisted = (await (await page.request.get(boardApi)).json()).board;
    expect(persisted.nets.map((net: { name: string }) => net.name)).toEqual(expect.arrayContaining(["LOCAL_NET", "REMOTE_NET"]));
  } finally {
    await secondContext.close();
  }
});

test("a rebased create-and-rename batch remains undoable after save", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  expect((await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } })).status()).toBe(200);
  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("LOCAL_FIRST");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("textbox", { name: "Active net name" }).fill("LOCAL_RENAMED");
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(page.getByRole("button", { name: "LOCAL_RENAMED", exact: true })).toBeVisible();

  const secondContext = await browser.newContext({ baseURL: origin });
  try {
    await secondContext.addCookies(await page.context().cookies());
    const other = await secondContext.newPage();
    await other.goto(boardPath);
    await other.getByRole("tab", { name: "Nets" }).click();
    await other.getByRole("textbox", { name: "New net name" }).fill("REMOTE_NET");
    await other.getByRole("button", { name: "Add net" }).click();
    await other.getByRole("button", { name: "Save 1" }).click();
    await expect(other.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

    const conflict = page.getByRole("alertdialog", { name: "Board revision conflict" });
    if (!(await conflict.isVisible())) await page.getByRole("button", { name: "Save 2" }).click();
    await expect(conflict).toBeVisible();
    await conflict.getByRole("button", { name: "Apply my draft to latest" }).click();
    await expect(conflict).toHaveCount(0);
    await page.getByRole("button", { name: "Save 2" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(page.getByRole("button", { name: "LOCAL_RENAMED", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "REMOTE_NET", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Save 1" }).click();
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    const saved = (await (await page.request.get(`/api/boards/${boardId}`)).json()).board;
    expect(saved.nets.map((net: { name: string }) => net.name)).toContain("REMOTE_NET");
    expect(saved.nets.map((net: { name: string }) => net.name)).not.toContain("LOCAL_RENAMED");
  } finally {
    await secondContext.close();
  }
});

test("reload keeps a stale draft guarded until its conflict is resolved", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("LOCAL_PENDING");
  await page.getByRole("button", { name: "Add net" }).click();
  await expect(page.getByRole("button", { name: "LOCAL_PENDING", exact: true })).toBeVisible();

  const secondContext = await browser.newContext({ baseURL: origin });
  try {
    await secondContext.addCookies(await page.context().cookies());
    const other = await secondContext.newPage();
    await other.goto(boardPath);
    await other.getByRole("tab", { name: "Nets" }).click();
    await other.getByRole("textbox", { name: "New net name" }).fill("REMOTE_SAVED");
    await other.getByRole("button", { name: "Add net" }).click();
    await other.getByRole("button", { name: "Save 1" }).click();
    await expect(other.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

    await page.reload();
    const conflict = page.getByRole("alertdialog", { name: "Board revision conflict" });
    await expect(conflict).toBeVisible();
    await expect(conflict).toContainText("local edit is still intact");
    await conflict.getByRole("button", { name: "Apply my draft to latest" }).click();
    await expect(conflict).toHaveCount(0);
    await page.getByRole("tab", { name: "Nets" }).click();
    await expect(page.getByRole("button", { name: "LOCAL_PENDING", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "REMOTE_SAVED", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(page.getByRole("button", { name: "LOCAL_PENDING", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "REMOTE_SAVED", exact: true })).toBeVisible();
  } finally {
    await secondContext.close();
  }
});

test("overlapping edits warn before replay and remain reversible until explicitly saved", async ({ page, browser }) => {
  const boardPath = await isolatedBoard(page);
  const boardId = boardPath.split("/").at(-1);
  const boardApi = `/api/boards/${boardId}`;
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const preferences = await page.request.patch("/api/auth/preferences", { headers: { Origin: origin }, data: { save_mode: "manual" } });
  expect(preferences.status()).toBe(200);

  await page.goto(boardPath);
  await page.getByRole("tab", { name: "Nets" }).click();
  await page.getByRole("textbox", { name: "New net name" }).fill("BASE_NET");
  await page.getByRole("button", { name: "Add net" }).click();
  await page.getByRole("button", { name: "Save 1" }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

  const secondContext = await browser.newContext({ baseURL: origin });
  try {
    await secondContext.addCookies(await page.context().cookies());
    const other = await secondContext.newPage();
    await other.goto(boardPath);
    await other.getByRole("tab", { name: "Nets" }).click();
    await expect(other.getByRole("button", { name: "BASE_NET", exact: true })).toBeVisible();

    await page.getByRole("textbox", { name: "Active net name" }).fill("LOCAL_NET");
    await page.getByRole("button", { name: "Rename", exact: true }).click();
    await other.getByRole("textbox", { name: "Active net name" }).fill("REMOTE_NET");
    await other.getByRole("button", { name: "Rename", exact: true }).click();
    await other.getByRole("button", { name: "Save 1" }).click();
    await expect(other.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

    const conflict = page.getByRole("alertdialog", { name: "Board revision conflict" });
    if (!(await conflict.isVisible())) await page.getByRole("button", { name: "Save 1" }).click();
    await expect(conflict).toContainText("local edit is still intact");
    await expect(conflict).toContainText("also changed on the server");
    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(accessibility.violations.map(violation => ({ id: violation.id, targets: violation.nodes.map(node => node.target) }))).toEqual([]);
    const serverNetName = async () => (await (await page.request.get(boardApi)).json()).board.nets[0].name as string;
    expect(await serverNetName()).toBe("REMOTE_NET");

    await conflict.getByRole("button", { name: "Apply my draft to latest" }).click();
    await expect(conflict).toHaveCount(0);
    await expect(page.getByRole("button", { name: "LOCAL_NET", exact: true })).toBeVisible();
    expect(await serverNetName()).toBe("REMOTE_NET");
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(page.getByRole("button", { name: "REMOTE_NET", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Redo", exact: true }).click();
    await expect(page.getByRole("button", { name: "LOCAL_NET", exact: true })).toBeVisible();
    const commitResponse = page.waitForResponse(response =>
      response.url().includes(`/api/boards/${boardId}/commits`) && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Save 1" }).click();
    expect((await commitResponse).status()).toBe(201);
    await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    expect(await serverNetName()).toBe("LOCAL_NET");
  } finally {
    await secondContext.close();
  }
});

test("settings and editor have no automated accessibility violations", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  const problems: { state: string; id: string; impact: string | null | undefined; targets: (string | string[])[][] }[] = [];
  async function scan(state: string) {
    const results = await new AxeBuilder({ page }).analyze();
    problems.push(...results.violations.map(violation => ({
      state,
      id: violation.id,
      impact: violation.impact,
      targets: violation.nodes.map(node => node.target),
    })));
  }

  await page.goto("/settings");
  await expect(page.getByRole("group", { name: "Theme" })).toBeVisible();
  await scan("settings light");
  await page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" }).click();
  await expect(page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await scan("settings dark");

  await page.goto(boardPath);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  for (const tab of ["Parts", "Nets", "Board"]) {
    await page.getByRole("tab", { name: tab }).click();
    await scan(`editor ${tab}`);
  }
  expect(problems).toEqual([]);
});
