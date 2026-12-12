import { randomBytes, randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { BoardEnvelope } from "../lib/contracts";

const operation = (type: string, payload: Record<string, unknown>) => ({ operation_id: randomUUID(), operation_version: 1, type, payload });

test("SPICE scenario draft restores an exact primitive and clears on discard or board deletion", async ({ page }) => {
  test.setTimeout(180_000);
  page.setDefaultTimeout(15_000);
  const origin = new URL(test.info().project.use.baseURL as string).origin;
  const headers = { Origin: origin };
  const suffix = randomUUID().replaceAll("-", "");
  const registration = await page.request.post("/api/auth/register", { headers, data: { email: `spice-draft-${suffix}@example.com`, username: `spice_draft_${suffix.slice(0, 16)}`, display_name: "SPICE draft browser QA", password: randomBytes(32).toString("base64url"), cookie_consent: true } });
  expect(registration.status()).toBe(201);
  const projectResponse = await page.request.post("/api/projects", { headers, data: { name: `SPICE draft browser QA ${suffix.slice(0, 8)}` } });
  expect(projectResponse.status()).toBe(201);
  const projectId = (await projectResponse.json()).project.project_id as string;
  const created = await page.request.post(`/api/projects/${projectId}/boards`, { headers, data: { name: "SPICE draft circuit", width_nm: 60_000_000, height_nm: 40_000_000 } });
  expect(created.status()).toBe(201);
  let board = await created.json() as BoardEnvelope;
  const boardId = board.board_id;
  const definition = board.board.component_definitions.find(row => row.generic_type === "resistor")!;
  const footprint = board.board.footprint_definitions.find(row => row.name.startsWith("resistor_"))!;
  const componentId = randomUUID();
  const firstNetId = randomUUID();
  const secondNetId = randomUUID();
  const placed = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: board.revision_id, client_commit_id: randomUUID(), operations: [
    operation("create_net", { net_id: firstNetId, name: "A" }),
    operation("create_net", { net_id: secondNetId, name: "B" }),
    operation("place_component", { component_id: componentId, definition_id: definition.id, footprint_id: footprint.id, reference: "R1", value: "4.7k", position: { x: 10_000_000, y: 10_000_000 } }),
  ] } });
  expect(placed.status()).toBe(201);
  board = await placed.json() as BoardEnvelope;
  const pinIds = definition.pins!.map(pin => pin.id);
  const terminals = board.board.terminals.filter(row => row.component_id === componentId);
  expect(terminals).toHaveLength(2);
  const connected = await page.request.post(`/api/boards/${boardId}/commits`, { headers, data: { base_revision_id: board.revision_id, client_commit_id: randomUUID(), operations: terminals.map(terminal => operation("assign_pad_to_net", { terminal_id: terminal.id, net_id: terminal.pin_id === pinIds[0] ? firstNetId : secondNetId })) } });
  expect(connected.status()).toBe(201);
  const savedBoard = await connected.json() as BoardEnvelope;

  await page.goto(`/projects/${projectId}/boards/${boardId}`);
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "SPICE scenarios", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "SPICE model scenarios", exact: true });
  await expect(dialog).toBeVisible();
  const readRecovery = () => page.evaluate(() => Object.entries(sessionStorage).find(([key]) => key.startsWith("pcb-assistant-command-recovery-v1:"))?.[1] ?? "");
  await dialog.getByLabel("SPICE scenario name", { exact: true }).fill("Recover exact primitive draft");
  await dialog.getByLabel("SPICE scenario description", { exact: true }).fill("Unpublished resistor-binding recovery fixture.");
  await dialog.getByRole("combobox", { name: "Modeled device", exact: true }).selectOption(componentId);
  await dialog.getByRole("combobox", { name: "Primitive model", exact: true }).selectOption("resistor");
  await dialog.getByRole("combobox", { name: "Positive logical pin", exact: true }).selectOption(pinIds[0]);
  await dialog.getByLabel("Model resistance (ohm)", { exact: true }).fill("4700");
  await dialog.getByLabel("Model source and assumptions", { exact: true }).fill("Explicit ideal resistor assumption for browser verification.");
  await expect.poll(readRecovery).toContain(componentId);
  await expect.poll(readRecovery).toContain("4700");
  await page.reload();
  await page.getByRole("tab", { name: "Assistant", exact: true }).click();
  await page.getByRole("button", { name: "SPICE scenarios", exact: true }).click();
  await expect(dialog.getByLabel("SPICE scenario name", { exact: true })).toHaveValue("Recover exact primitive draft");
  await expect(dialog.getByRole("textbox", { name: "SPICE scenario description", exact: true })).toHaveValue("Unpublished resistor-binding recovery fixture.");
  await expect(dialog.getByRole("combobox", { name: "Modeled device", exact: true })).toHaveValue(componentId);
  await expect(dialog.getByRole("combobox", { name: "Primitive model", exact: true })).toHaveValue("resistor");
  await expect(dialog.getByRole("combobox", { name: "Positive logical pin", exact: true })).toHaveValue(pinIds[0]);
  await expect(dialog.getByLabel("Model resistance (ohm)", { exact: true })).toHaveValue("4700");
  await expect(dialog.getByRole("textbox", { name: "Model source and assumptions", exact: true })).toHaveValue("Explicit ideal resistor assumption for browser verification.");
  expect((await new AxeBuilder({ page }).include('.pcb-analysis-dialog[open]').analyze()).violations).toEqual([]);
  page.once("dialog", confirmation => { expect(confirmation.message()).toContain("Discard this unpublished SPICE scenario draft and start a new one"); void confirmation.accept(); });
  await dialog.getByRole("button", { name: "New model scenario", exact: true }).click();
  await expect(dialog.getByLabel("SPICE scenario name", { exact: true })).toHaveValue("");
  await expect(dialog.getByRole("combobox", { name: "Modeled device", exact: true })).toHaveValue("");
  await expect.poll(readRecovery).toBe("");

  await dialog.getByLabel("SPICE scenario name", { exact: true }).fill("Delete with its board");
  await expect.poll(readRecovery).toContain("Delete with its board");
  await page.goto(`/projects/${projectId}`);
  await expect(page.getByRole("heading", { name: `SPICE draft browser QA ${suffix.slice(0, 8)}`, exact: true })).toBeVisible();
  page.once("dialog", confirmation => { expect(confirmation.message()).toContain("Delete this board"); void confirmation.accept(); });
  await page.locator(".board-list article").filter({ hasText: "SPICE draft circuit" }).getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No boards yet", { exact: true })).toBeVisible();
  await expect.poll(readRecovery).toBe("");
  expect(savedBoard.revision).toBeGreaterThan(1);
});
