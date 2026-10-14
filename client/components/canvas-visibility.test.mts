import assert from "node:assert/strict";
import test from "node:test";
import { circleInViewport, segmentInViewport } from "./canvas-visibility.ts";

test("crossing segments remain visible when both endpoints are off screen", () => {
  assert.equal(segmentInViewport({ x: -20, y: 50 }, { x: 120, y: 50 }, 100, 100, 0), true);
  assert.equal(segmentInViewport({ x: -20, y: -20 }, { x: -10, y: -10 }, 100, 100, 0), false);
});

test("stroke padding and via radius preserve edge contacts", () => {
  assert.equal(segmentInViewport({ x: 104, y: 10 }, { x: 104, y: 90 }, 100, 100, 5), true);
  assert.equal(segmentInViewport({ x: 106, y: 10 }, { x: 106, y: 90 }, 100, 100, 5), false);
  assert.equal(circleInViewport({ x: -4, y: 50 }, 5, 100, 100), true);
  assert.equal(circleInViewport({ x: -6, y: 50 }, 5, 100, 100), false);
});
