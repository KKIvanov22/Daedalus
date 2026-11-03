import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";

test("production Tailwind covers UI sources without scanning CAD data, tests or generated files", async () => {
  const root = process.cwd();
  const from = path.join(root, "app/globals.css");
  const result = await postcss([tailwind({ base: root, optimize: true })]).process(readFileSync(from, "utf8"), { from });
  const dependencies = new Set(result.messages.filter(message => message.type === "dependency").map(message => path.resolve(String(message.file))));
  const scanned = [...dependencies].map(file => path.relative(root, file).replaceAll("\\", "/"));
  assert.equal(scanned.some(file => /^(?:assets|public|e2e|test-results|\.next)\//.test(file)), false, "Non-UI files must not contribute Tailwind candidates");
  assert.equal(scanned.some(file => /\.test\.(?:mts|ts|tsx)$/.test(file)), false, "Test cases are not UI class sources");
  for (const folder of ["app", "components", "lib"]) {
    for (const entry of readdirSync(path.join(root, folder), { recursive: true, withFileTypes: true })) {
      if (!entry.isFile() || !/\.(?:ts|tsx)$/.test(entry.name) || /\.test\./.test(entry.name)) continue;
      assert.ok(dependencies.has(path.resolve(entry.parentPath, entry.name)), `Missing production source: ${entry.name}`);
    }
  }
  assert.ok(result.css.includes(".hidden"), "Used utilities must still be generated");
});
