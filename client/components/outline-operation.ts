import type { CanonicalBoard, PointNm } from "../lib/contracts";

/** The command protocol takes cutout vertex arrays, not canonical polygon objects. */
export function outlineOperationPayload(vertices: PointNm[], cutouts: CanonicalBoard["cutouts"]) {
  return { vertices, cutouts: (cutouts ?? []).map((cutout) => cutout.vertices) };
}
