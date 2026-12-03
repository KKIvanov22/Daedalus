import { expect, test } from "@playwright/test";

test("New project keeps keyboard focus and recovers from a failed create", async ({ page }) => {
  const project = {
    project_id: "fixture-project",
    owner_user_id: "fixture-user",
    name: "Sensor controller",
    description: "",
    created_at: "2026-11-28T12:00:00Z",
  };
  let submissions = 0;
  await page.route("**/api/auth/session", route =>
    route.fulfill({ json: { user: { user_id: project.owner_user_id, display_name: "Workspace test" } } }),
  );
  await page.route("**/api/auth/preferences", route =>
    route.fulfill({ json: { theme: "dark", save_mode: "manual", grid_nm: 250000, route_angle: "45" } }),
  );
  await page.route("**/api/projects", route => {
    if (route.request().method() === "GET") return route.fulfill({ json: { projects: [] } });
    submissions += 1;
    return submissions === 1
      ? route.fulfill({ status: 500, json: { error: "Project creation is temporarily unavailable." } })
      : route.fulfill({ status: 201, json: { project } });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "New project" });
  const dialog = page.getByRole("dialog", { name: "New project" });
  const name = dialog.getByRole("textbox", { name: "Project name" });
  const submit = dialog.getByRole("button", { name: "Create project" });
  const close = dialog.getByRole("button", { name: "Close new project form" });
  await trigger.click();
  await expect(name).toBeFocused();
  await submit.focus();
  await page.keyboard.press("Tab");
  await expect(close).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(submit).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();

  await trigger.click();
  await name.fill(project.name);
  await submit.click();
  await expect(dialog.getByText("Project creation is temporarily unavailable.")).toBeVisible();
  await expect(name).toHaveValue(project.name);
  await submit.click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(page.getByRole("link", { name: new RegExp(project.name) })).toBeVisible();
});
