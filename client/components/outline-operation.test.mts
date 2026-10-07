import assert from "node:assert/strict";
import test from "node:test";
import { outlineOperationPayload } from "./outline-operation.ts";

test("outline command serializes canonical cutouts as vertex arrays", () => {
  const vertices = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }];
  const cutoutVertices = [{ x: 2, y: 2 }, { x: 3, y: 2 }, { x: 3, y: 3 }];
  assert.deepEqual(outlineOperationPayload(vertices, [{ vertices: cutoutVertices }]), {
    vertices, cutouts: [cutoutVertices],
  });
  assert.deepEqual(outlineOperationPayload(vertices, undefined), { vertices, cutouts: [] });
});
