import type { CanonicalBoard, PointNm } from "../lib/contracts";

/** Prefer exact same-net copper junctions over the editable placement grid. */
export function snapRoutePoint(board: CanonicalBoard, cursor: PointNm, netId: string, layerId: string, toleranceNm: number): PointNm | null {
  let nearest: PointNm | null = null;
  let bestDistance = toleranceNm * toleranceNm;
  const consider = (position: PointNm, radiusNm = 0) => {
    const dx = cursor.x - position.x, dy = cursor.y - position.y;
    const distance = dx * dx + dy * dy;
    const limit = Math.max(toleranceNm, radiusNm);
    if (distance <= limit * limit && (nearest === null || distance < bestDistance)) {
      nearest = position;
      bestDistance = distance;
    }
  };
  for (const terminal of board.terminals) {
    if (terminal.net_id === netId && terminal.layer_ids.includes(layerId)) consider(terminal.position, terminal.radius_nm);
  }
  const orders = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const activeOrder = orders.get(layerId);
  for (const via of board.vias) {
    if (via.net_id !== netId || activeOrder === undefined) continue;
    const start = orders.get(via.start_layer_id ?? ""), end = orders.get(via.end_layer_id ?? "");
    if (start !== undefined && end !== undefined && activeOrder >= Math.min(start, end) && activeOrder <= Math.max(start, end)) consider(via.position, via.diameter_nm / 2);
  }
  for (const trace of board.traces) {
    if (trace.net_id !== netId || trace.layer_id !== layerId) continue;
    for (const segment of trace.segments) { consider(segment.start, trace.width_nm / 2); consider(segment.end, trace.width_nm / 2); }
  }
  return nearest;
}
