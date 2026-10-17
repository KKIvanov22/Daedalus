import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { optimizePackageTemplate } from "./package-model-optimization.ts";

function statistics(root: THREE.Object3D) {
  let meshes = 0, triangles = 0;
  root.traverse(node => { if (node instanceof THREE.Mesh) { meshes++; triangles += (node.geometry.index?.count ?? node.geometry.attributes.position.count) / 3; } });
  return { meshes, triangles, bounds: new THREE.Box3().setFromObject(root) };
}

test("all bundled CAD models retain bounds and triangles while detailed modules reduce render items", async () => {
  const manifest = JSON.parse(await readFile(new URL("../public/models/packages/manifest.json", import.meta.url), "utf8"));
  for (const pkg of manifest.packages) {
    for (const model of pkg.models) {
      const bytes = await readFile(new URL(`../public${model.runtime.uri}`, import.meta.url));
      const gltf = await new Promise<{ scene: THREE.Group }>((resolve, reject) => new GLTFLoader().parse(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), "", resolve, reject));
      const before = statistics(gltf.scene), optimized = optimizePackageTemplate(gltf.scene), after = statistics(optimized);
      assert.equal(after.triangles, before.triangles, pkg.id);
      for (const key of ["min", "max"] as const) for (const axis of ["x", "y", "z"] as const) assert.ok(Math.abs(before.bounds[key][axis] - after.bounds[key][axis]) < .002, `${pkg.id}: ${key}.${axis}`);
      if (["esp32_devkit_v1", "raspberry_pi_pico"].includes(pkg.generic_type)) assert.ok(after.meshes < before.meshes / 10, `${pkg.id}: ${before.meshes} -> ${after.meshes}`);
      const clone = optimized.clone(true);
      const originalMesh = optimized.children[0] as THREE.Mesh, clonedMesh = clone.children[0] as THREE.Mesh;
      assert.equal(clonedMesh.geometry, originalMesh.geometry);
      assert.equal(clonedMesh.material, originalMesh.material);
    }
  }
});

test("baked reflections retain triangle winding and normals and release original resources once", () => {
  const root = new THREE.Group(), material = new THREE.MeshStandardMaterial({ color: "red" });
  let disposed = 0;
  for (const x of [1, 3]) {
    const geometry = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3));
    geometry.computeVertexNormals(); geometry.addEventListener("dispose", () => disposed++);
    const mesh = new THREE.Mesh(geometry, material.clone()); mesh.position.x = x; mesh.scale.y = -1; root.add(mesh);
  }
  const optimized = optimizePackageTemplate(root);
  assert.equal(disposed, 2);
  assert.equal(optimized.children.length, 1);
  const geometry = (optimized.children[0] as THREE.Mesh).geometry, positions = geometry.getAttribute("position"), normals = geometry.getAttribute("normal");
  const a = new THREE.Vector3().fromBufferAttribute(positions, 0), b = new THREE.Vector3().fromBufferAttribute(positions, 1), c = new THREE.Vector3().fromBufferAttribute(positions, 2);
  assert.ok(b.sub(a).cross(c.sub(a)).normalize().dot(new THREE.Vector3().fromBufferAttribute(normals, 0)) > .999);
});

test("transparent faces keep separate render items and animated geometry keeps its original hierarchy", () => {
  const root = new THREE.Group(), material = new THREE.MeshStandardMaterial({ transparent: true, opacity: .5 });
  root.add(new THREE.Mesh(new THREE.BoxGeometry(), material), new THREE.Mesh(new THREE.BoxGeometry(), material));
  assert.equal(optimizePackageTemplate(root).children.length, 2);
  const animated = new THREE.Group(); animated.add(new THREE.SkinnedMesh(new THREE.BoxGeometry(), material));
  assert.equal(optimizePackageTemplate(animated), animated);
});
