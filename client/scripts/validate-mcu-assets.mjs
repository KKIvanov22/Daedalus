import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const manifestPath = resolve(root, "public/models/mcu/manifest.json");
const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const allowedLicenses = new Set(["MIT", "MIT-0 OR CC0-1.0", "CC0-1.0", "BSD-2-Clause", "BSD-3-Clause"]);

if (!Array.isArray(manifest.assets) || manifest.assets.length === 0) throw new Error("MCU asset manifest must contain assets");
for (const asset of manifest.assets) {
  if (!asset.id || !Number.isInteger(asset.version) || asset.version < 1) throw new Error("Asset ID and positive version are required");
  if (!asset.uri?.startsWith("/models/mcu/") || asset.uri.includes("..")) throw new Error(`${asset.id}: asset URI must be local`);
  if (!allowedLicenses.has(asset.license) || !asset.sourceUrl || !asset.attribution) throw new Error(`${asset.id}: permissive license, source, and attribution are required`);
  if (!/^[a-f0-9]{64}$/.test(asset.sha256)) throw new Error(`${asset.id}: SHA-256 is invalid`);
  if (!Array.isArray(asset.boundsMm) || asset.boundsMm.length !== 3 || asset.boundsMm.some((value) => !Number.isFinite(value) || value <= 0)) throw new Error(`${asset.id}: bounds must be positive millimetres`);
  const bytes = await readFile(resolve(root, "public", asset.uri.slice(1)));
  const actualHash = createHash("sha256").update(bytes).digest("hex");
  if (actualHash !== asset.sha256) throw new Error(`${asset.id}: integrity hash mismatch`);
}
console.log(`Validated ${manifest.assets.length} MCU asset(s).`);
