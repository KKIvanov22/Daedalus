import * as THREE from "three";
import type { PackageModel } from "../lib/contracts";

/** Assets already use millimetres and downward Y; attach T * Rz * Ry * Rx * S. */
export function applyPackageModelTransform(model: THREE.Object3D, asset: PackageModel) {
  model.position.fromArray(asset.translation_mm ?? [0, 0, 0]);
  const [rx, ry, rz] = asset.rotation_deg ?? [0, 0, 0];
  model.rotation.set(rx * Math.PI / 180, ry * Math.PI / 180, rz * Math.PI / 180, "ZYX");
  model.scale.fromArray(asset.scale ?? [1, 1, 1]);
}
