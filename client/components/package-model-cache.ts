import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import assetIndex from "../lib/package-asset-index.json";
import legacyManifest from "../public/models/mcu/manifest.json";
import type { PackageModel } from "../lib/contracts";
import { optimizePackageTemplate } from "./package-model-optimization";

const approved = new Map([...assetIndex.assets, ...legacyManifest.assets].map(asset => [asset.uri, asset.sha256]));
type Entry = { ready: Promise<THREE.Group>; users: number; bytes: number; template?: THREE.Group };
const cache = new Map<string, Entry>();
const MAX_IDLE_ENTRIES = 16;
const MAX_CACHE_BYTES = 64 * 1024 * 1024;

export function approvedModel(asset: PackageModel) {
  return asset.format !== undefined && asset.format !== "glb" ? false : approved.get(asset.uri) === asset.sha256 && /^[a-f0-9]{64}$/.test(asset.sha256);
}

function disposeTemplate(root: THREE.Object3D) {
  const geometries = new Set<THREE.BufferGeometry>(), materials = new Set<THREE.Material>(), textures = new Set<THREE.Texture>();
  root.traverse(node => {
    if (node instanceof THREE.Mesh) {
      geometries.add(node.geometry);
      for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
        materials.add(material);
        for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value);
      }
    }
  });
  geometries.forEach(item => item.dispose()); materials.forEach(item => item.dispose()); textures.forEach(item => item.dispose());
}

function evict() {
  let bytes = [...cache.values()].reduce((sum, entry) => sum + entry.bytes, 0);
  for (const [key, entry] of cache) {
    if (cache.size <= MAX_IDLE_ENTRIES && bytes <= MAX_CACHE_BYTES) break;
    if (entry.users || !entry.template) continue;
    cache.delete(key); bytes -= entry.bytes; disposeTemplate(entry.template);
  }
}

/** A lease owns a template reference; cloned instances share immutable GPU resources. */
export function leasePackageModel(asset: PackageModel) {
  if (!approvedModel(asset)) throw new Error("Model is not in the bundled asset manifest");
  const key = `${asset.uri}:${asset.sha256}`;
  let entry = cache.get(key);
  if (!entry) {
    entry = { users: 0, bytes: 0, ready: Promise.resolve(new THREE.Group()) };
    const current = entry;
    current.ready = (async () => {
      const response = await fetch(asset.uri, { cache: "force-cache", signal: AbortSignal.timeout(20_000) });
      if (!response.ok || !response.body) throw new Error("Model download failed");
      const reader = response.body.getReader();
      const chunks: Uint8Array[] = [];
      let length = 0;
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          length += value.byteLength;
          if (length > 8 * 1024 * 1024) { await reader.cancel(); throw new Error("Model exceeds byte budget"); }
          chunks.push(value);
        }
      } finally { reader.releaseLock(); }
      const data = new Uint8Array(length);
      let offset = 0;
      for (const chunk of chunks) { data.set(chunk, offset); offset += chunk.byteLength; }
      const buffer = data.buffer;
      const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", buffer))].map(n => n.toString(16).padStart(2, "0")).join("");
      if (digest !== asset.sha256) throw new Error("Model integrity check failed");
      const gltf = await new GLTFLoader().parseAsync(buffer, "");
      current.template = optimizePackageTemplate(gltf.scene);
      const buffers = new Set<ArrayBufferLike>();
      current.template.traverse(node => {
        node.userData.sharedPackageResource = true;
        if (node instanceof THREE.Mesh) {
          for (const attribute of Object.values(node.geometry.attributes)) {
            if (attribute instanceof THREE.BufferAttribute) buffers.add(attribute.array.buffer);
            else if (attribute instanceof THREE.InterleavedBufferAttribute) buffers.add(attribute.data.array.buffer);
          }
          if (node.geometry.index) buffers.add(node.geometry.index.array.buffer);
        }
      });
      current.bytes = [...buffers].reduce((sum, item) => sum + item.byteLength, 0) + buffer.byteLength;
      evict();
      return current.template;
    })().catch(error => { cache.delete(key); throw error; });
    cache.set(key, current);
  } else { cache.delete(key); cache.set(key, entry); }
  entry.users++;
  let released = false;
  const current = entry;
  return { ready: current.ready, release: () => { if (!released) { released = true; current.users--; evict(); } } };
}
