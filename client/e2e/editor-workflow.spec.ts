import { randomBytes, randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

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

test("settings persist and a net survives editor save and reload", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ }).click();
  await expect(page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" }).click();
  await expect(page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("group", { name: "Save mode" }).getByRole("button", { name: /Manual/ })).toHaveAttribute("aria-pressed", "true");

  await page.goto(boardPath);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Erase" })).toBeVisible();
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

test("narrow editor keeps its canvas and essential controls reachable", async ({ page }) => {
  const boardPath = await isolatedBoard(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(boardPath);
  await expect(page.getByRole("application", { name: "PCB editor canvas" })).toBeVisible();
  const eraser = page.getByRole("button", { name: "Erase", exact: true });
  await expect(eraser).toBeVisible();
  await eraser.click();
  await expect(eraser).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("tab", { name: "Nets" })).toBeVisible();
  await page.getByRole("tab", { name: "Nets" }).click();
  await expect(page.getByRole("textbox", { name: "New net name" })).toBeVisible();
  const horizontalOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(horizontalOverflow).toBe(false);
});
