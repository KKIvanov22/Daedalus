import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { createHash } from "node:crypto";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const root = resolve(import.meta.dirname, "..");
const bytes = await readFile(resolve(root, "public/models/packages/manifest.json"));
const manifest = JSON.parse(bytes);
const index = JSON.parse(await readFile(resolve(root, "lib/package-asset-index.json"), "utf8"));
const hash = data => createHash("sha256").update(data).digest("hex");
const licenses = new Set(["CC-BY-SA-4.0 WITH KiCad-libraries-exception", "MIT-0 OR CC0-1.0", "CC0-1.0", "MIT"]);
const seen = new Set();
const expectedIndex = [];
if (manifest.version !== 1 || manifest.packages.length < 18) throw new Error("Incomplete package catalog");
for (const pkg of manifest.packages) {
  if (seen.has(pkg.id) || !pkg.footprint_source.sha256 || !licenses.has(pkg.license)) throw new Error(`${pkg.id}: invalid provenance`);
  seen.add(pkg.id);
  if (!pkg.footprint.models?.length || !pkg.footprint.graphics.length) throw new Error(`${pkg.id}: missing geometry`);
  for (const model of pkg.models) {
    const asset = model.runtime;
    if (!asset || !/^\/models\/packages\/[a-z0-9-]+\.glb$/.test(asset.uri) || !licenses.has(asset.license) || !asset.source_url || !asset.attribution) throw new Error(`${pkg.id}: invalid model metadata`);
    const data = await readFile(resolve(root, "public", asset.uri.slice(1)));
    if (data.byteLength > 8 * 1024 * 1024 || data.byteLength !== model.bytes || hash(data) !== asset.sha256) throw new Error(`${pkg.id}: model size or integrity mismatch`);
    const gltf = await new Promise((ok, fail) => new GLTFLoader().parse(data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), "", ok, fail));
    if ([...(gltf.parser.json.buffers ?? []), ...(gltf.parser.json.images ?? [])].some(item => item.uri)) throw new Error(`${pkg.id}: model is not self-contained`);
    const bounds = new THREE.Box3().setFromObject(gltf.scene);
    const actual = [bounds.min.toArray(), bounds.max.toArray()];
    if (actual.flat().some(n => !Number.isFinite(n)) || actual.some((v, i) => v.some((n, j) => Math.abs(n - model.bounds_mm[i][j]) > 0.001))) throw new Error(`${pkg.id}: model bounds mismatch`);
    let triangles = 0;
    gltf.scene.traverse(node => { if (node.isMesh) triangles += (node.geometry.index?.count ?? node.geometry.attributes.position.count) / 3; });
    if (triangles < 1 || triangles > 250_000) throw new Error(`${pkg.id}: triangle budget exceeded`);
    expectedIndex.push({ uri: asset.uri, sha256: asset.sha256, bytes: model.bytes });
  }
}
if (JSON.stringify(expectedIndex) !== JSON.stringify(index.assets)) throw new Error("Runtime asset index is stale");
for (const notice of manifest.license_notices) {
  if (!/^\/models\/packages\/LICENSE-\d+\.txt$/.test(notice.runtime_uri) || hash(await readFile(resolve(root, "public", notice.runtime_uri.slice(1)))) !== notice.sha256) throw new Error("License notice integrity mismatch");
}
console.log(`Validated ${manifest.packages.length} package footprint/model pairs and license notices.`);
