import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { createHash } from "node:crypto";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { modelContacts, verifyModelContacts } from "./validate-model-contacts.mjs";

const root = resolve(import.meta.dirname, "..");
const bytes = await readFile(resolve(root, "public/models/packages/manifest.json"));
const manifest = JSON.parse(bytes);
const index = JSON.parse(await readFile(resolve(root, "lib/package-asset-index.json"), "utf8"));
const hash = data => createHash("sha256").update(data).digest("hex");
const licenses = new Set(["CC-BY-SA-4.0 WITH KiCad-libraries-exception", "MIT-0 OR CC0-1.0", "CC0-1.0", "MIT", "BSD-3-Clause-Attribution", "BSD-3-Clause-Attribution AND (CC-BY-SA-4.0 WITH KiCad-libraries-exception)"]);
const seen = new Set();
const expectedIndex = [];
const required = ["resistor", "capacitor", "led", "diode", "transistor_to92", "pushbutton", "potentiometer", "header_2", "header_3", "header_4", "header_5", "header_6", "header_8", "screw_terminal_2", "dip8", "regulator_to220", "raspberry_pi_pico", "arduino_nano", "esp32_devkit_v1"];
if (manifest.version !== 1 || required.some(kind => !manifest.packages.some(pkg => pkg.generic_type === kind)) || new Set(manifest.packages.map(pkg => pkg.generic_type)).size !== manifest.packages.length) throw new Error("Incomplete or duplicate package catalog");
for (const pkg of manifest.packages) {
  if (seen.has(pkg.id) || !pkg.footprint_source.sha256 || !licenses.has(pkg.license)) throw new Error(`${pkg.id}: invalid provenance`);
  seen.add(pkg.id);
  const contacts = new Set();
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
    if (pkg.generic_type === "esp32_devkit_v1") {
      gltf.scene.updateMatrixWorld(true);
      const part = index => {
        const node = gltf.scene.getObjectByName(`ESP32_PART_${index}`);
        if (!node) throw new Error("ESP32 source assembly part is missing");
        return node;
      };
      for (let i = 0; i < 30; i++) part(i);
      const carrier = new THREE.Box3().setFromObject(part(4)), size = carrier.getSize(new THREE.Vector3());
      if (Math.abs(size.x - 28) > .02 || Math.abs(size.y - 51.4) > .02 || Math.abs(size.z - 1.5) > .02 || Math.abs(carrier.min.z - 2.5) > .02) throw new Error("ESP32 carrier dimensions or mounting height changed");
      for (const [index, side] of [[2, -1], [3, 1]]) {
        const pads = pkg.footprint.pads.filter(pad => Math.sign(pad.local_position.x) === side);
        if (pads.length !== 15) throw new Error("ESP32 must have two 15-pin rows");
        for (const pad of pads) {
          const x = pad.local_position.x / 1e6, y = pad.local_position.y / 1e6, lead = new THREE.Box3();
          part(index).traverse(node => {
            if (!node.isMesh) return;
            const bounds = new THREE.Box3().setFromObject(node), center = bounds.getCenter(new THREE.Vector3());
            if (bounds.min.z < -1 && Math.abs(center.x - x) < .8 && Math.abs(center.y - y) < .8) lead.union(bounds);
          });
          if (lead.isEmpty()) throw new Error(`ESP32 pad ${pad.number} has no aligned model lead`);
          const radius = Math.hypot(Math.max(Math.abs(lead.min.x - x), Math.abs(lead.max.x - x)), Math.max(Math.abs(lead.min.y - y), Math.abs(lead.max.y - y)));
          if (radius + .025 > pad.drill_nm / 2e6 || Math.abs(lead.max.z) > .05) throw new Error(`ESP32 pad ${pad.number} drill or mounting plane does not fit its model lead`);
        }
      }
    }
    modelContacts(pkg.footprint, gltf.scene, asset, contacts, pkg.id);
    expectedIndex.push({ uri: asset.uri, sha256: asset.sha256, bytes: model.bytes });
  }
  verifyModelContacts(pkg.footprint, contacts, pkg.id);
}
for (const asset of manifest.historical_assets ?? []) {
  if (!/^\/models\/packages\/[a-z0-9-]+\.glb$/.test(asset.uri) || !licenses.has(asset.license)) throw new Error("Invalid historical asset metadata");
  const data = await readFile(resolve(root, "public", asset.uri.slice(1)));
  if (data.byteLength !== asset.bytes || hash(data) !== asset.sha256) throw new Error("Historical asset integrity mismatch");
  expectedIndex.push({ uri: asset.uri, sha256: asset.sha256, bytes: asset.bytes });
}
if (JSON.stringify(expectedIndex) !== JSON.stringify(index.assets)) throw new Error("Runtime asset index is stale");
for (const notice of manifest.license_notices) {
  if (!/^\/models\/packages\/LICENSE-\d+\.txt$/.test(notice.runtime_uri) || hash(await readFile(resolve(root, "public", notice.runtime_uri.slice(1)))) !== notice.sha256) throw new Error("License notice integrity mismatch");
}
console.log(`Validated ${manifest.packages.length} package footprint/model pairs and license notices.`);
