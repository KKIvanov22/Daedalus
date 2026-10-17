import assert from "node:assert/strict";
import test from "node:test";
import * as THREE from "three";
import { updateBoardDepthRange } from "./pcb-three-camera.ts";

test("board corners remain inside camera depth planes from 1 mm to 1 m and when zooming out", () => {
  for (const [width, height] of [[1, 1], [20, 10], [160, 100], [1000, 1000]]) {
    const target = new THREE.Vector3(width / 2, height / 2, -.6);
    const initial = new THREE.Vector3(width * .8, -height * 1.1, Math.max(width, height) * 1.15).sub(target);
    for (const zoom of [1, 5, 20]) {
      const camera = new THREE.PerspectiveCamera(38, 1, .1, 1000);
      camera.up.set(0, 0, 1); camera.position.copy(initial).multiplyScalar(zoom).add(target); camera.lookAt(target);
      updateBoardDepthRange(camera, target, width, height); camera.updateMatrixWorld(true);
      for (const x of [0, width]) for (const y of [0, height]) for (const z of [0, -1.6]) {
        const depth = -new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse).z;
        assert.ok(depth > camera.near && depth < camera.far, `${width} x ${height} mm, zoom ${zoom}`);
      }
    }
  }
});
