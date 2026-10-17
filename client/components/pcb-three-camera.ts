import * as THREE from "three";

/** Preserve surface depth precision and the full supported board size range. */
export function updateBoardDepthRange(camera: THREE.PerspectiveCamera, target: THREE.Vector3, widthMm: number, heightMm: number) {
  const distance = camera.position.distanceTo(target);
  const near = Math.max(.01, distance / 100);
  const far = Math.max(100, distance + Math.hypot(widthMm, heightMm) * 2 + 100);
  if (camera.near === near && camera.far === far) return;
  camera.near = near; camera.far = far; camera.updateProjectionMatrix();
}
