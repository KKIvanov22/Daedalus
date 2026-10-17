import * as THREE from "three";
import { deinterleaveGeometry, mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

/** Take ownership of a static parsed model and batch identical opaque materials.
 * CAD models often store every face as a mesh. Baking those immutable transforms
 * once keeps cloned component instances cheap without changing shipped assets.
 */
export function optimizePackageTemplate(source: THREE.Group): THREE.Group {
  const meshes: THREE.Mesh[] = [];
  let supported = true;
  source.traverse(node => {
    if (node instanceof THREE.Mesh) {
      meshes.push(node);
      const geometry = node.geometry;
      if (node instanceof THREE.SkinnedMesh || node instanceof THREE.InstancedMesh || Array.isArray(node.material) || Object.keys(geometry.morphAttributes).length || geometry.drawRange.start || Number.isFinite(geometry.drawRange.count)) supported = false;
    } else if (!(node instanceof THREE.Group) && !(node instanceof THREE.Scene) && node.type !== "Object3D") supported = false;
    if (!node.visible) supported = false;
  });
  if (!supported) return source;
  source.updateMatrixWorld(true);
  const buckets = new Map<string, { material: THREE.Material; geometries: THREE.BufferGeometry[] }>();
  const originalGeometries = new Set<THREE.BufferGeometry>(), originalMaterials = new Set<THREE.Material>();
  for (const mesh of meshes) {
    const material = mesh.material as THREE.Material;
    originalGeometries.add(mesh.geometry); originalMaterials.add(material);
    const geometry = mesh.geometry.index ? mesh.geometry.toNonIndexed() : mesh.geometry.clone();
    deinterleaveGeometry(geometry);
    geometry.applyMatrix4(mesh.matrixWorld);
    // Baking a reflection removes the negative object determinant that normally
    // tells WebGL to reverse its front face. Reverse triangle winding as well.
    if (mesh.matrixWorld.determinant() < 0) {
      for (const attribute of Object.values(geometry.attributes) as THREE.BufferAttribute[]) {
        for (let vertex = 0; vertex < attribute.count; vertex += 3) {
          for (let component = 0; component < attribute.itemSize; component++) {
            const a = (vertex + 1) * attribute.itemSize + component, b = (vertex + 2) * attribute.itemSize + component;
            const value = attribute.array[a]; attribute.array[a] = attribute.array[b]; attribute.array[b] = value;
          }
        }
      }
      const tangent = geometry.getAttribute("tangent");
      if (tangent) for (let i = 0; i < tangent.count; i++) tangent.setW(i, -tangent.getW(i));
    }
    const profile = JSON.stringify(Object.fromEntries(Object.entries(material.toJSON()).filter(([key]) => !["uuid", "name", "metadata"].includes(key))));
    const attributes = Object.entries(geometry.attributes).sort(([a], [b]) => a.localeCompare(b)).map(([name, attribute]) => {
      const data = attribute as THREE.BufferAttribute;
      return `${name}:${data.itemSize}:${data.normalized}:${data.array.constructor.name}`;
    }).join("|");
    // Transparent faces retain their own render items for depth sorting.
    const key = `${material.transparent ? mesh.uuid : profile}:${attributes}`;
    const bucket = buckets.get(key) ?? { material, geometries: [] };
    bucket.geometries.push(geometry); buckets.set(key, bucket);
  }
  const root = new THREE.Group(), retainedMaterials = new Set<THREE.Material>();
  for (const { material, geometries } of buckets.values()) {
    const merged = geometries.length === 1 ? geometries[0] : mergeGeometries(geometries);
    if (!merged) throw new Error("Static package geometry could not be batched");
    if (geometries.length > 1) geometries.forEach(geometry => geometry.dispose());
    root.add(new THREE.Mesh(merged, material)); retainedMaterials.add(material);
  }
  originalGeometries.forEach(geometry => geometry.dispose());
  originalMaterials.forEach(material => { if (!retainedMaterials.has(material)) material.dispose(); });
  return root;
}
