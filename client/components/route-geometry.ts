import type { PointNm } from "../lib/contracts";

export type RouteAngle = "45" | "90";

/** Integer-nanometre geometry shared by preview, clearance checks and commits. */
export function routeSegments(start: PointNm, end: PointNm, angle: RouteAngle = "45", alternate = false) {
  const dx = end.x - start.x, dy = end.y - start.y;
  const x = Math.abs(dx), y = Math.abs(dy);
  if (x === 0 && y === 0) return [];
  if (x === 0 || y === 0 || (angle === "45" && x === y)) return [{ start, end }];
  let corner: PointNm;
  if (angle === "90") {
    corner = alternate ? { x: start.x, y: end.y } : { x: end.x, y: start.y };
  } else {
    const diagonal = Math.min(x, y);
    corner = alternate
      ? { x: end.x - Math.sign(dx) * diagonal, y: end.y - Math.sign(dy) * diagonal }
      : { x: start.x + Math.sign(dx) * diagonal, y: start.y + Math.sign(dy) * diagonal };
  }
  return [{ start, end: corner }, { start: corner, end }];
}
