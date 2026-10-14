import assert from "node:assert/strict";
import test from "node:test";
import { zoneGeometryIssue } from "./zone-authoring.ts";

const square = (left: number, top: number, right: number, bottom: number) => [
  { x: left, y: top }, { x: right, y: top }, { x: right, y: bottom }, { x: left, y: bottom },
];
const board = { outline: { vertices: square(0, 0, 20_000_000, 20_000_000) }, cutouts: [{ vertices: square(9_000_000, 9_000_000, 11_000_000, 11_000_000) }] };

test("accepts a zone surrounding a board cutout with a separate user hole", () => {
  assert.equal(zoneGeometryIssue(board, square(2_000_000, 2_000_000, 18_000_000, 18_000_000), [square(3_000_000, 3_000_000, 4_000_000, 4_000_000)]), null);
});

test("rejects crossings, outside vertices, and intersecting cutouts", () => {
  assert.match(zoneGeometryIssue(board, [{ x: 2_000_000, y: 2_000_000 }, { x: 7_000_000, y: 7_000_000 }, { x: 2_000_000, y: 7_000_000 }, { x: 7_000_000, y: 2_000_000 }], []) ?? "", /cross|area/);
  assert.match(zoneGeometryIssue(board, square(-1_000_000, 2_000_000, 3_000_000, 4_000_000), []) ?? "", /inside/);
  assert.match(zoneGeometryIssue(board, square(8_000_000, 8_000_000, 10_000_000, 10_000_000), []) ?? "", /cutout/);
});

test("rejects holes outside the zone and overlapping holes", () => {
  const outline = square(2_000_000, 2_000_000, 18_000_000, 18_000_000);
  assert.match(zoneGeometryIssue(board, outline, [square(17_000_000, 4_000_000, 19_000_000, 6_000_000)]) ?? "", /inside/);
  assert.match(zoneGeometryIssue(board, outline, [square(3_000_000, 3_000_000, 6_000_000, 6_000_000), square(5_000_000, 5_000_000, 7_000_000, 7_000_000)]) ?? "", /overlap/);
});
