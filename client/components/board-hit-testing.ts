import type { CanonicalBoard, PointNm } from "../lib/contracts";

export type BoardObjectSelection = { kind: "track" | "via" | "graphic" | "zone"; id: string };

/** A via is visible when at least one copper layer in its span is visible. */
export function isViaVisible(board: CanonicalBoard, via: CanonicalBoard["vias"][number], hiddenLayerIds: ReadonlySet<string>): boolean {
  const start = board.layers.find(layer => layer.id === via.start_layer_id)?.order;
  const end = board.layers.find(layer => layer.id === via.end_layer_id)?.order;
  const spansKnownLayers = start !== undefined && end !== undefined;
  return board.layers.some(layer =>
    layer.kind.startsWith("copper") && layer.enabled && !hiddenLayerIds.has(layer.id) &&
    (!spansKnownLayers || (layer.order >= Math.min(start, end) && layer.order <= Math.max(start, end))),
  );
}

function distanceToSegment(point: PointNm, start: PointNm, end: PointNm): number {
  const dx = end.x - start.x, dy = end.y - start.y;
  const lengthSquared = dx * dx + dy * dy;
  const t = lengthSquared ? Math.max(0, Math.min(1, ((point.x - start.x) * dx + (point.y - start.y) * dy) / lengthSquared)) : 0;
  return Math.hypot(point.x - start.x - t * dx, point.y - start.y - t * dy);
}

/** Return the visually nearest visible board object within a screen-derived tolerance. */
export function hitBoardObject(board: CanonicalBoard, point: PointNm, toleranceNm: number, hiddenLayerIds: ReadonlySet<string>): BoardObjectSelection | null {
  let nearest: BoardObjectSelection | null = null;
  let nearestScore = Number.POSITIVE_INFINITY;
  for (const via of board.vias) {
    if (!isViaVisible(board, via, hiddenLayerIds)) continue;
    const score = Math.max(0, Math.hypot(point.x - via.position.x, point.y - via.position.y) - via.diameter_nm / 2);
    if (score <= toleranceNm && score < nearestScore) { nearest = { kind: "via", id: via.id }; nearestScore = score; }
  }
  for (const trace of board.traces) {
    if (hiddenLayerIds.has(trace.layer_id)) continue;
    for (const segment of trace.segments) {
      const score = Math.max(0, distanceToSegment(point, segment.start, segment.end) - trace.width_nm / 2);
      if (score <= toleranceNm && score < nearestScore) { nearest = { kind: "track", id: trace.id }; nearestScore = score; }
    }
  }
  for (const graphic of board.graphics ?? []) {
    if (hiddenLayerIds.has(graphic.layer_id)) continue;
    const last = graphic.kind === "polygon" ? graphic.points.length : graphic.points.length - 1;
    for (let index = 0; index < last; index++) {
      const score = Math.max(0, distanceToSegment(point, graphic.points[index], graphic.points[(index + 1) % graphic.points.length]) - graphic.stroke_width_nm / 2);
      if (score <= toleranceNm && score < nearestScore) { nearest = { kind: "graphic", id: graphic.id }; nearestScore = score; }
    }
  }
  for (const zone of board.zones ?? []) {
    if (zone.layer_ids.every(layerId => hiddenLayerIds.has(layerId))) continue;
    for (const polygon of [zone.outline, ...zone.holes]) {
      const vertices = polygon.vertices;
      for (let index = 0; index < vertices.length; index++) {
        const score = distanceToSegment(point, vertices[index], vertices[(index + 1) % vertices.length]);
        if (score <= toleranceNm && score < nearestScore) { nearest = { kind: "zone", id: zone.id }; nearestScore = score; }
      }
    }
  }
  return nearest;
}
