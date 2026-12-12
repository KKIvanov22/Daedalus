import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.PCB_E2E_ORIGIN ?? "http://127.0.0.1:3000";
const target = new URL(baseURL);
if (!["127.0.0.1", "localhost", "[::1]"].includes(target.hostname)) {
  throw new Error("Browser regression tests may only run against a local stack.");
}
const browserChannel = process.env.PCB_E2E_BROWSER_CHANNEL ?? "chrome";
if (!["chrome", "bundled"].includes(browserChannel)) {
  throw new Error("Browser regression tests support only Chrome or Playwright's bundled Chromium.");
}

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  // The live stack may use a hosted database; keep waits bounded without racing a valid commit.
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: {
    ...devices["Desktop Chrome"],
    ...(browserChannel === "chrome" ? { channel: "chrome" } : {}),
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
