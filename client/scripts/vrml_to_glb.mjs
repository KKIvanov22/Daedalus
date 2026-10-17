#!/usr/bin/env node
/** Convert a vetted static VRML model into a self-contained binary glTF asset. */
import { readFile, writeFile } from "node:fs/promises";
import * as THREE from "three";
import { VRMLLoader } from "three/addons/loaders/VRMLLoader.js";
import { GLTFExporter } from "three/addons/exporters/GLTFExporter.js";

class NodeFileReader {
  result = null;
  onloadend = null;
  onerror = null;

  readAsArrayBuffer(blob) {
    blob.arrayBuffer().then(
      (value) => { this.result = value; this.onloadend?.(); },
      (error) => { this.onerror?.(error); },
    );
  }

  readAsDataURL(blob) {
    blob.arrayBuffer().then(
      (value) => {
        const mimeType = blob.type || "application/octet-stream";
        this.result = `data:${mimeType};base64,${Buffer.from(value).toString("base64")}`;
        this.onloadend?.();
      },
      (error) => { this.onerror?.(error); },
    );
  }
}

if (!globalThis.FileReader) globalThis.FileReader = NodeFileReader;

const [input, output, ...flags] = process.argv.slice(2);
if (!input || !output) throw new Error("Usage: vrml_to_glb.mjs INPUT.wrl OUTPUT.glb");
if (flags.some(flag => !["--kicad-mm", "--phoenix-mkds-pin-section"].includes(flag))) throw new Error("Unsupported conversion flag");
if (flags.includes("--phoenix-mkds-pin-section") && !flags.includes("--kicad-mm")) throw new Error("Phoenix pin normalization requires KiCad units");

const source = await readFile(input, "utf8");
const model = new VRMLLoader().parse(source);
if (flags.includes("--phoenix-mkds-pin-section")) {
  // The pinned KiCad visualization has 0.9 x 1.0 mm pins; Phoenix Contact
  // specifies 0.9 x 0.9 mm for 1715721. Correct only the below-board pin section.
  model.updateMatrixWorld(true);
  const changed = new Set();
  let vertices = 0;
  model.traverse(node => {
    if (!node.isMesh || changed.has(node.geometry)) return;
    const geometry = node.geometry, positions = geometry.attributes.position;
    const inverse = node.matrixWorld.clone().invert();
    let updated = false;
    for (let i = 0; i < positions.count; i++) {
      const point = new THREE.Vector3().fromBufferAttribute(positions, i).applyMatrix4(node.matrixWorld);
      const x = point.x * 2.54, y = point.y * 2.54, z = point.z * 2.54;
      if (z > .00001 || Math.min(Math.abs(x), Math.abs(x - 5.08)) > .51 || Math.abs(y) > .51) continue;
      point.y *= .9; point.applyMatrix4(inverse); positions.setXYZ(i, point.x, point.y, point.z);
      vertices++; updated = true;
    }
    if (updated) { geometry.computeVertexNormals(); geometry.computeBoundingBox(); geometry.computeBoundingSphere(); changed.add(geometry); }
  });
  if (!vertices) throw new Error("Phoenix pin-section normalization did not find any pins");
}
model.traverse((node) => {
  if (!node.isMesh) return;
  node.geometry.normalizeNormals();
  const sourceMaterial = Array.isArray(node.material) ? node.material[0] : node.material;
  node.material = new THREE.MeshStandardMaterial({
    color: sourceMaterial?.color ?? 0x808080,
    emissive: sourceMaterial?.emissive ?? 0x000000,
    opacity: sourceMaterial?.opacity ?? 1,
    transparent: sourceMaterial?.transparent ?? false,
    side: sourceMaterial?.side ?? THREE.FrontSide,
    roughness: 0.72,
    metalness: 0,
  });
});
const normalized = new THREE.Group();
normalized.add(model);
if (flags.includes("--kicad-mm")) {
  // KiCad WRL units are 0.1 inches; its Y axis points opposite board coordinates.
  normalized.scale.set(2.54, -2.54, 2.54);
}
const glb = await new Promise((resolve, reject) => {
  new GLTFExporter().parse(flags.includes("--kicad-mm") ? normalized : model, resolve, reject, { binary: true, onlyVisible: false, trs: false });
});
if (!(glb instanceof ArrayBuffer)) throw new Error("GLTF exporter did not return GLB binary output");
await writeFile(output, new Uint8Array(glb));
