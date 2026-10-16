/** Build deterministic runtime package assets from the pinned, vendored source manifest. */
import { readFile, writeFile, mkdir, copyFile } from "node:fs/promises";
import { resolve } from "node:path";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const client = resolve(import.meta.dirname, "..");
const assets = resolve(client, "../server/src/server/assets/packages");
const manifest = JSON.parse(await readFile(resolve(assets, "manifest.json"), "utf8"));
const output = resolve(client, "public/models/packages");
await mkdir(output, { recursive: true });
const hash = (bytes) => createHash("sha256").update(bytes).digest("hex");
for (const pkg of manifest.packages) {
  pkg.footprint.models = [];
  for (const model of pkg.models) {
    const source = resolve(assets, model.source.converted_path ?? model.source.path);
    if (hash(await readFile(source)) !== (model.source.converted_sha256 ?? model.source.sha256)) throw new Error(`${pkg.id}: source checksum mismatch`);
    const file = `${model.id}.glb`;
    execFileSync(process.execPath, [resolve(client, "scripts/vrml_to_glb.mjs"), source, resolve(output, file), "--kicad-mm"], { stdio: "pipe" });
    const bytes = await readFile(resolve(output, file));
    const gltf = await new Promise((ok, fail) => new GLTFLoader().parse(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), "", ok, fail));
    const bounds = new THREE.Box3().setFromObject(gltf.scene);
    const size = bounds.getSize(new THREE.Vector3()).toArray();
    if (size.some(n => !Number.isFinite(n) || n <= 0 || n > 1000)) throw new Error(`${pkg.id}: invalid model bounds`);
    const runtime = {
      id: model.id, version: 1, format: "glb", uri: `/models/packages/${file}`, sha256: hash(bytes),
      translation_mm: [model.translation_mm[0], -model.translation_mm[1], model.translation_mm[2]],
      rotation_deg: [-model.rotation_deg[0], model.rotation_deg[1], -model.rotation_deg[2]], scale: model.scale,
      source_url: model.source.url, source_type: "third_party", license: model.license, attribution: model.attribution,
    };
    model.runtime = runtime;
    model.bounds_mm = [bounds.min.toArray(), bounds.max.toArray()];
    model.bytes = bytes.byteLength;
    pkg.footprint.models.push(runtime);
    console.log(`${pkg.id}: ${size.map(n => n.toFixed(2)).join(" × ")} mm, ${(bytes.byteLength / 1024).toFixed(0)} KiB`);
  }
  pkg.footprint.source_url = pkg.footprint_source.url;
  pkg.footprint.source_type = "kicad";
  pkg.footprint.license = pkg.license;
  pkg.footprint.attribution = pkg.attribution;
  pkg.footprint.display_name = pkg.library_id;
}
for (const [index, notice] of manifest.license_notices.entries()) {
  const file = `LICENSE-${index}.txt`;
  await copyFile(resolve(assets, notice.path), resolve(output, file));
  notice.runtime_uri = `/models/packages/${file}`;
}
const json = JSON.stringify(manifest, null, 2) + "\n";
await writeFile(resolve(assets, "manifest.json"), json);
await writeFile(resolve(output, "manifest.json"), json);
await writeFile(resolve(client, "lib/package-asset-index.json"), JSON.stringify({ assets: manifest.packages.flatMap(pkg => pkg.models.map(model => ({ uri: model.runtime.uri, sha256: model.runtime.sha256, bytes: model.bytes }))) }, null, 2) + "\n");
