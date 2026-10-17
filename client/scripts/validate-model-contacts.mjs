import * as THREE from "three";

/** Check actual model lead sections at both faces of a nominal 1.6 mm PCB. */
export function modelContacts(footprint, scene, asset, hits, packageId) {
  scene.position.fromArray(asset.translation_mm ?? [0, 0, 0]);
  scene.rotation.set(...(asset.rotation_deg ?? [0, 0, 0]).map(value => value * Math.PI / 180), "ZYX");
  scene.scale.fromArray(asset.scale ?? [1, 1, 1]); scene.updateMatrixWorld(true);
  const pads = footprint.pads.filter(pad => pad.plated && pad.drill_nm);
  scene.traverse(node => {
    if (!node.isMesh) return;
    const bounds = new THREE.Box3().setFromObject(node), positions = node.geometry.attributes.position, indices = node.geometry.index;
    for (const level of [-.1, -1.6]) {
      if (bounds.min.z > level || bounds.max.z < level) continue;
      for (let i = 0; i < (indices?.count ?? positions.count); i += 3) {
        const vertices = [0, 1, 2].map(offset => new THREE.Vector3().fromBufferAttribute(positions, indices ? indices.getX(i + offset) : i + offset).applyMatrix4(node.matrixWorld));
        for (let edge = 0; edge < 3; edge++) {
          const a = vertices[edge], b = vertices[(edge + 1) % 3];
          if ((a.z < level) === (b.z < level)) continue;
          const t = (level - a.z) / (b.z - a.z), x = a.x + (b.x - a.x) * t, y = a.y + (b.y - a.y) * t;
          let closest, distance = Infinity;
          for (const pad of pads) {
            const candidate = Math.hypot(x - pad.local_position.x / 1e6, y - pad.local_position.y / 1e6);
            if (candidate < distance) { closest = pad; distance = candidate; }
          }
          if (!closest || distance > closest.drill_nm / 2e6 + .005) throw new Error(`${packageId}: model lead misses its footprint drill near ${x.toFixed(3)}, ${y.toFixed(3)} mm`);
          hits.add(`${closest.id}:${level}`);
        }
      }
    }
  });
}

export function verifyModelContacts(footprint, hits, packageId) {
  for (const pad of footprint.pads.filter(pad => pad.plated && pad.drill_nm)) {
    for (const level of [-.1, -1.6]) if (!hits.has(`${pad.id}:${level}`)) throw new Error(`${packageId}: no aligned model lead for pad ${pad.number} at PCB section ${level} mm`);
  }
}
