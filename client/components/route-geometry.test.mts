import assert from "node:assert/strict";
import test from "node:test";
import { routeSegments } from "./route-geometry.ts";

test("45 and 90 degree routing preserves exact endpoints in every quadrant and bend direction", () => {
  const start = { x: -137, y: 293 };
  for (const angle of ["45", "90"] as const) for (const alternate of [false, true]) {
    for (const dx of [-91, -37, 0, 37, 91]) for (const dy of [-91, -37, 0, 37, 91]) {
      const end = { x: start.x + dx, y: start.y + dy };
      const segments = routeSegments(start, end, angle, alternate);
      if (!dx && !dy) { assert.deepEqual(segments, []); continue; }
      assert.deepEqual(segments[0].start, start);
      assert.deepEqual(segments.at(-1)!.end, end);
      for (const [index, segment] of segments.entries()) {
        const x = Math.abs(segment.end.x - segment.start.x), y = Math.abs(segment.end.y - segment.start.y);
        assert.ok(x || y, "No zero-length tracks");
        assert.ok(x === 0 || y === 0 || (angle === "45" && x === y), "Segment follows selected angle");
        if (index) assert.deepEqual(segments[index - 1].end, segment.start);
        assert.ok(Number.isInteger(segment.end.x) && Number.isInteger(segment.end.y));
      }
    }
  }
});

test("bend flip chooses the opposite corner without moving the target", () => {
  const start = { x: 0, y: 0 }, end = { x: 100, y: 60 };
  assert.deepEqual(routeSegments(start, end, "90")[0].end, { x: 100, y: 0 });
  assert.deepEqual(routeSegments(start, end, "90", true)[0].end, { x: 0, y: 60 });
  assert.deepEqual(routeSegments(start, end, "45")[0].end, { x: 60, y: 60 });
  assert.deepEqual(routeSegments(start, end, "45", true)[0].end, { x: 40, y: 0 });
});
