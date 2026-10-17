import assert from "node:assert/strict";
import test from "node:test";
import * as THREE from "three";
import { applyPackageModelTransform } from "./package-model-transform.ts";

test("attachment rotations match KiCad's source matrix after the downward Y conversion", () => {
  const sourcePoint = new THREE.Vector3(2, -3, 5), reflection = new THREE.Matrix4().makeScale(1, -1, 1);
  for (const [rx, ry, rz] of [[0, 0, 90], [90, 0, 0], [0, 90, 0], [25, -35, 47], [-120, 65, -32]]) {
    const radians = Math.PI / 180;
    const source = new THREE.Matrix4().makeTranslation(3, -7, 11)
      .multiply(new THREE.Matrix4().makeRotationZ(-rz * radians))
      .multiply(new THREE.Matrix4().makeRotationY(-ry * radians))
      .multiply(new THREE.Matrix4().makeRotationX(-rx * radians))
      .multiply(new THREE.Matrix4().makeScale(.5, 1.5, 2));
    const expected = sourcePoint.clone().applyMatrix4(source).applyMatrix4(reflection);
    const model = new THREE.Group();
    applyPackageModelTransform(model, { id: "model", version: 1, uri: "/models/example.glb", sha256: "0".repeat(64), translation_mm: [3, 7, 11], rotation_deg: [rx, -ry, rz], scale: [.5, 1.5, 2] });
    model.updateMatrixWorld(true);
    const actual = sourcePoint.clone().applyMatrix4(reflection).applyMatrix4(model.matrixWorld);
    assert.ok(expected.distanceTo(actual) < 1e-10, `${rx}, ${ry}, ${rz}`);
  }
});
