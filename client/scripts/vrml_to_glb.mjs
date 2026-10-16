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

const [input, output, mode] = process.argv.slice(2);
if (!input || !output) throw new Error("Usage: vrml_to_glb.mjs INPUT.wrl OUTPUT.glb");

const source = await readFile(input, "utf8");
const model = new VRMLLoader().parse(source);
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
if (mode === "--kicad-mm") {
  // KiCad WRL units are 0.1 inches; its Y axis points opposite board coordinates.
  normalized.scale.set(2.54, -2.54, 2.54);
}
const glb = await new Promise((resolve, reject) => {
  new GLTFExporter().parse(mode === "--kicad-mm" ? normalized : model, resolve, reject, { binary: true, onlyVisible: false, trs: false });
});
if (!(glb instanceof ArrayBuffer)) throw new Error("GLTF exporter did not return GLB binary output");
await writeFile(output, new Uint8Array(glb));
