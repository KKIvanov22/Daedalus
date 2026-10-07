import type { BoardPolygon, CanonicalBoard, PointNm } from "../lib/contracts";

type Segment = { start: PointNm; end: PointNm };

function pointDistance(first: PointNm, second: PointNm): number {
  return Math.hypot(first.x - second.x, first.y - second.y);
}

function pointToSegmentDistance(point: PointNm, segment: Segment): number {
  const dx = segment.end.x - segment.start.x, dy = segment.end.y - segment.start.y;
  const lengthSquared = dx * dx + dy * dy;
  const t = lengthSquared === 0 ? 0 : Math.max(0, Math.min(1, ((point.x - segment.start.x) * dx + (point.y - segment.start.y) * dy) / lengthSquared));
  return Math.hypot(point.x - segment.start.x - t * dx, point.y - segment.start.y - t * dy);
}

function cross(a: PointNm, b: PointNm, c: PointNm): number {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}

function onSegment(a: PointNm, b: PointNm, c: PointNm): boolean {
  return b.x >= Math.min(a.x, c.x) && b.x <= Math.max(a.x, c.x) && b.y >= Math.min(a.y, c.y) && b.y <= Math.max(a.y, c.y);
}

function segmentsIntersect(first: Segment, second: Segment): boolean {
  const { start: a, end: b } = first, { start: c, end: d } = second;
  const abC = cross(a, b, c), abD = cross(a, b, d), cdA = cross(c, d, a), cdB = cross(c, d, b);
  if (abC === 0 && onSegment(a, c, b)) return true;
  if (abD === 0 && onSegment(a, d, b)) return true;
  if (cdA === 0 && onSegment(c, a, d)) return true;
  if (cdB === 0 && onSegment(c, b, d)) return true;
  return (abC > 0) !== (abD > 0) && (cdA > 0) !== (cdB > 0);
}

function segmentDistance(first: Segment, second: Segment): number {
  if (segmentsIntersect(first, second)) return 0;
  return Math.min(pointToSegmentDistance(first.start, second), pointToSegmentDistance(first.end, second), pointToSegmentDistance(second.start, first), pointToSegmentDistance(second.end, first));
}

function polygonEdges(polygon: BoardPolygon): Segment[] {
  return polygon.vertices.map((start, index) => ({ start, end: polygon.vertices[(index + 1) % polygon.vertices.length] }));
}

function polygonContains(polygon: BoardPolygon, point: PointNm): boolean {
  let inside = false;
  for (const edge of polygonEdges(polygon)) {
    if (pointToSegmentDistance(point, edge) === 0) return true;
    const { start: a, end: b } = edge;
    if ((a.y > point.y) !== (b.y > point.y) && point.x < (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

function pointOverlapsKeepout(point: PointNm, radius: number, outline: BoardPolygon, holes: BoardPolygon[]): boolean {
  if (!polygonContains(outline, point) && polygonEdges(outline).every(edge => pointToSegmentDistance(point, edge) > radius)) return false;
  return !holes.some(hole => polygonContains(hole, point) && polygonEdges(hole).every(edge => pointToSegmentDistance(point, edge) > radius));
}

function segmentOverlapsKeepout(segment: Segment, radius: number, outline: BoardPolygon, holes: BoardPolygon[]): boolean {
  if (!polygonContains(outline, segment.start) && !polygonContains(outline, segment.end) && polygonEdges(outline).every(edge => segmentDistance(segment, edge) > radius)) return false;
  return !holes.some(hole => polygonContains(hole, segment.start) && polygonContains(hole, segment.end) && polygonEdges(hole).every(edge => segmentDistance(segment, edge) > radius));
}

function clearanceLookup(board: CanonicalBoard): (leftNetId: string, rightNetId: string | null) => number {
  const classById = new Map((board.net_classes ?? []).map(item => [item.id, item]));
  const netById = new Map(board.nets.map(item => [item.id, item]));
  return (leftNetId, rightNetId) => {
    const leftClass = classById.get(netById.get(leftNetId)?.class_id ?? "");
    const rightClass = classById.get(netById.get(rightNetId ?? "")?.class_id ?? "");
    return Math.max(board.constraints.min_clearance_nm, leftClass?.clearance_nm ?? 0, rightClass?.clearance_nm ?? 0);
  };
}

/** Fast editor preflight. Canonical preview and save validation remain authoritative. */
export function routeClearanceIssue(board: CanonicalBoard, segments: readonly Segment[], netId: string, layerId: string, widthNm: number): string | null {
  for (const keepout of board.keepouts ?? []) {
    if (keepout.layer_ids.includes(layerId) && segments.some(segment => segmentOverlapsKeepout(segment, widthNm / 2, keepout.geometry, []))) return "Route intersects a copper keepout.";
  }
  for (const zone of board.zones ?? []) {
    if (zone.keepout && zone.layer_ids.includes(layerId) && segments.some(segment => segmentOverlapsKeepout(segment, widthNm / 2, zone.outline, zone.holes))) return "Route intersects a copper keepout zone.";
  }
  const requiredClearance = clearanceLookup(board);
  for (const terminal of board.terminals) {
    if (terminal.net_id === netId || !terminal.layer_ids.includes(layerId)) continue;
    const required = requiredClearance(netId, terminal.net_id) + widthNm / 2 + terminal.radius_nm;
    if (segments.some(segment => pointToSegmentDistance(terminal.position, segment) < required)) return "Route is too close to another net's or an unassigned pad.";
  }
  for (const trace of board.traces) {
    if (trace.net_id === netId || trace.layer_id !== layerId) continue;
    const required = requiredClearance(netId, trace.net_id) + (widthNm + trace.width_nm) / 2;
    if (segments.some(segment => trace.segments.some(existing => segmentDistance(segment, existing) < required))) return "Route violates copper clearance to another net's track.";
  }
  const layerOrder = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const activeOrder = layerOrder.get(layerId);
  for (const via of board.vias) {
    if (via.net_id === netId || activeOrder === undefined) continue;
    const start = layerOrder.get(via.start_layer_id ?? ""), end = layerOrder.get(via.end_layer_id ?? "");
    if (start === undefined || end === undefined || activeOrder < Math.min(start, end) || activeOrder > Math.max(start, end)) continue;
    const required = requiredClearance(netId, via.net_id) + (widthNm + via.diameter_nm) / 2;
    if (segments.some(segment => pointToSegmentDistance(via.position, segment) < required)) return "Route violates copper clearance to another net's via.";
  }
  return null;
}

export function viaClearanceIssue(board: CanonicalBoard, position: PointNm, netId: string, diameterNm: number, drillNm: number, startLayerId: string, endLayerId: string): string | null {
  const requiredClearance = clearanceLookup(board);
  const layerOrder = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const start = layerOrder.get(startLayerId), end = layerOrder.get(endLayerId);
  if (start === undefined || end === undefined) return "Via layers are unavailable.";
  const coveredLayers = new Set(board.layers.filter(layer => layer.kind.startsWith("copper") && layer.order >= Math.min(start, end) && layer.order <= Math.max(start, end)).map(layer => layer.id));
  for (const keepout of board.keepouts ?? []) {
    if (keepout.layer_ids.some(layerId => coveredLayers.has(layerId)) && pointOverlapsKeepout(position, diameterNm / 2, keepout.geometry, [])) return "Via intersects a copper keepout.";
  }
  for (const zone of board.zones ?? []) {
    if (zone.keepout && zone.layer_ids.some(layerId => coveredLayers.has(layerId)) && pointOverlapsKeepout(position, diameterNm / 2, zone.outline, zone.holes)) return "Via intersects a copper keepout zone.";
  }
  for (const terminal of board.terminals) {
    if (terminal.net_id === netId || !terminal.layer_ids.some(layerId => coveredLayers.has(layerId))) continue;
    const required = requiredClearance(netId, terminal.net_id) + diameterNm / 2 + terminal.radius_nm;
    if (pointDistance(position, terminal.position) < required) return "Via is too close to another net's or an unassigned pad.";
  }
  for (const trace of board.traces) {
    if (trace.net_id === netId || !coveredLayers.has(trace.layer_id)) continue;
    const required = requiredClearance(netId, trace.net_id) + (diameterNm + trace.width_nm) / 2;
    if (trace.segments.some(segment => pointToSegmentDistance(position, segment) < required)) return "Via violates copper clearance to another net's track.";
  }
  for (const via of board.vias) {
    const distance = pointDistance(position, via.position);
    if (distance - (drillNm + (via.drill_nm ?? 0)) / 2 < board.constraints.hole_to_hole_clearance_nm) return "Via violates hole-to-hole clearance.";
    if (via.net_id !== netId && distance - (diameterNm + via.diameter_nm) / 2 < requiredClearance(netId, via.net_id)) return "Via violates copper clearance to another net's via.";
  }
  return null;
}
