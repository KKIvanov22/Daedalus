import type { BoardPolygon, CanonicalBoard, PointNm } from "../lib/contracts";
import { packageDrills, terminalPadPolygons } from "./package-geometry.ts";

type Segment = { start: PointNm; end: PointNm };
type Bounds = { minX: number; minY: number; maxX: number; maxY: number };
const polygonBoundsCache = new WeakMap<BoardPolygon, Bounds>();
const clearanceCache = new WeakMap<CanonicalBoard, (leftNetId: string, rightNetId: string | null) => number>();

function polygonBounds(polygon: BoardPolygon): Bounds {
  const cached = polygonBoundsCache.get(polygon);
  if (cached) return cached;
  const bounds: Bounds = { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity };
  for (const point of polygon.vertices) {
    bounds.minX = Math.min(bounds.minX, point.x);
    bounds.minY = Math.min(bounds.minY, point.y);
    bounds.maxX = Math.max(bounds.maxX, point.x);
    bounds.maxY = Math.max(bounds.maxY, point.y);
  }
  polygonBoundsCache.set(polygon, bounds);
  return bounds;
}

function pointMayBeNearSegment(point: PointNm, segment: Segment, radius: number): boolean {
  return point.x >= Math.min(segment.start.x, segment.end.x) - radius && point.x <= Math.max(segment.start.x, segment.end.x) + radius &&
    point.y >= Math.min(segment.start.y, segment.end.y) - radius && point.y <= Math.max(segment.start.y, segment.end.y) + radius;
}

function segmentsMayBeNear(first: Segment, second: Segment, radius: number): boolean {
  return Math.max(first.start.x, first.end.x) + radius >= Math.min(second.start.x, second.end.x) &&
    Math.max(second.start.x, second.end.x) + radius >= Math.min(first.start.x, first.end.x) &&
    Math.max(first.start.y, first.end.y) + radius >= Math.min(second.start.y, second.end.y) &&
    Math.max(second.start.y, second.end.y) + radius >= Math.min(first.start.y, first.end.y);
}

function pointMayBeNearPolygon(point: PointNm, polygon: BoardPolygon, radius: number): boolean {
  const bounds = polygonBounds(polygon);
  return point.x >= bounds.minX - radius && point.x <= bounds.maxX + radius && point.y >= bounds.minY - radius && point.y <= bounds.maxY + radius;
}

function segmentMayBeNearPolygon(segment: Segment, polygon: BoardPolygon, radius: number): boolean {
  const bounds = polygonBounds(polygon);
  return Math.max(segment.start.x, segment.end.x) + radius >= bounds.minX &&
    Math.min(segment.start.x, segment.end.x) - radius <= bounds.maxX &&
    Math.max(segment.start.y, segment.end.y) + radius >= bounds.minY &&
    Math.min(segment.start.y, segment.end.y) - radius <= bounds.maxY;
}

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
  if (!pointMayBeNearPolygon(point, outline, radius)) return false;
  if (!polygonContains(outline, point) && polygonEdges(outline).every(edge => pointToSegmentDistance(point, edge) > radius)) return false;
  return !holes.some(hole => polygonContains(hole, point) && polygonEdges(hole).every(edge => pointToSegmentDistance(point, edge) > radius));
}

function segmentOverlapsKeepout(segment: Segment, radius: number, outline: BoardPolygon, holes: BoardPolygon[]): boolean {
  if (!segmentMayBeNearPolygon(segment, outline, radius)) return false;
  if (!polygonContains(outline, segment.start) && !polygonContains(outline, segment.end) && polygonEdges(outline).every(edge => segmentDistance(segment, edge) > radius)) return false;
  return !holes.some(hole => polygonContains(hole, segment.start) && polygonContains(hole, segment.end) && polygonEdges(hole).every(edge => segmentDistance(segment, edge) > radius));
}

function clearanceLookup(board: CanonicalBoard): (leftNetId: string, rightNetId: string | null) => number {
  const cached = clearanceCache.get(board);
  if (cached) return cached;
  const classById = new Map((board.net_classes ?? []).map(item => [item.id, item]));
  const netById = new Map(board.nets.map(item => [item.id, item]));
  const lookup = (leftNetId: string, rightNetId: string | null) => {
    const leftClass = classById.get(netById.get(leftNetId)?.class_id ?? "");
    const rightClass = classById.get(netById.get(rightNetId ?? "")?.class_id ?? "");
    return Math.max(board.constraints.min_clearance_nm, leftClass?.clearance_nm ?? 0, rightClass?.clearance_nm ?? 0);
  };
  clearanceCache.set(board, lookup);
  return lookup;
}

/** Fast editor preflight. Canonical preview and save validation remain authoritative. */
export function hasPlatedLayerTransition(board: CanonicalBoard, position: PointNm, netId: string, fromLayerId: string, toLayerId: string): boolean {
  const drilledPads = new Set(packageDrills(board).filter(drill => drill.plated).map(drill => `${drill.component_id}:${drill.pad_id}`));
  const polygons = terminalPadPolygons(board);
  for (const terminal of board.terminals) {
    if (terminal.net_id !== netId || !terminal.layer_ids.includes(fromLayerId) || !terminal.layer_ids.includes(toLayerId) || !drilledPads.has(`${terminal.component_id}:${terminal.pad_id}`)) continue;
    const polygon = polygons.get(terminal.id);
    if (polygon ? polygonContains(polygon, position) : pointDistance(position, terminal.position) <= terminal.radius_nm) return true;
  }
  const orders = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const from = orders.get(fromLayerId), to = orders.get(toLayerId);
  if (from === undefined || to === undefined) return false;
  return board.vias.some(via => {
    const start = orders.get(via.start_layer_id ?? ""), end = orders.get(via.end_layer_id ?? "");
    return via.plated !== false && via.net_id === netId && start !== undefined && end !== undefined && Math.min(start, end) <= Math.min(from, to) && Math.max(start, end) >= Math.max(from, to) && pointDistance(position, via.position) <= via.diameter_nm / 2;
  });
}

export function routeClearanceIssue(board: CanonicalBoard, segments: readonly Segment[], netId: string, layerId: string, widthNm: number): string | null {
  for (const keepout of board.keepouts ?? []) {
    if (keepout.layer_ids.includes(layerId) && segments.some(segment => segmentOverlapsKeepout(segment, widthNm / 2, keepout.geometry, []))) return "Route intersects a copper keepout.";
  }
  for (const zone of board.zones ?? []) {
    if (zone.keepout && zone.layer_ids.includes(layerId) && segments.some(segment => segmentOverlapsKeepout(segment, widthNm / 2, zone.outline, zone.holes))) return "Route intersects a copper keepout zone.";
  }
  const requiredClearance = clearanceLookup(board);
  for (const drill of packageDrills(board)) {
    if (drill.plated) continue;
    const required = requiredClearance(netId, null) + (widthNm + drill.diameter_nm) / 2;
    if (segments.some(segment => pointMayBeNearSegment(drill.position, segment, required) && pointToSegmentDistance(drill.position, segment) < required)) return "Route is too close to a non-plated package hole.";
  }
  const padPolygons = terminalPadPolygons(board);
  for (const terminal of board.terminals) {
    if (terminal.net_id === netId || !terminal.layer_ids.includes(layerId)) continue;
    const polygon = padPolygons.get(terminal.id);
    if (polygon) {
      const required = requiredClearance(netId, terminal.net_id) + widthNm / 2;
      if (segments.some(segment => segmentMayBeNearPolygon(segment, polygon, required) && (polygonContains(polygon, segment.start) || polygonContains(polygon, segment.end) || polygonEdges(polygon).some(edge => segmentDistance(segment, edge) < required)))) return "Route is too close to another net's or an unassigned pad.";
      continue;
    }
    const required = requiredClearance(netId, terminal.net_id) + widthNm / 2 + terminal.radius_nm;
    if (segments.some(segment => pointMayBeNearSegment(terminal.position, segment, required) && pointToSegmentDistance(terminal.position, segment) < required)) return "Route is too close to another net's or an unassigned pad.";
  }
  for (const trace of board.traces) {
    if (trace.net_id === netId || trace.layer_id !== layerId) continue;
    const required = requiredClearance(netId, trace.net_id) + (widthNm + trace.width_nm) / 2;
    if (segments.some(segment => trace.segments.some(existing => segmentsMayBeNear(segment, existing, required) && segmentDistance(segment, existing) < required))) return "Route violates copper clearance to another net's track.";
  }
  const layerOrder = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const activeOrder = layerOrder.get(layerId);
  for (const via of board.vias) {
    if (via.net_id === netId || activeOrder === undefined) continue;
    const start = layerOrder.get(via.start_layer_id ?? ""), end = layerOrder.get(via.end_layer_id ?? "");
    if (start === undefined || end === undefined || activeOrder < Math.min(start, end) || activeOrder > Math.max(start, end)) continue;
    const required = requiredClearance(netId, via.net_id) + (widthNm + via.diameter_nm) / 2;
    if (segments.some(segment => pointMayBeNearSegment(via.position, segment, required) && pointToSegmentDistance(via.position, segment) < required)) return "Route violates copper clearance to another net's via.";
  }
  return null;
}

export function viaClearanceIssue(board: CanonicalBoard, position: PointNm, netId: string, diameterNm: number, drillNm: number, startLayerId: string, endLayerId: string): string | null {
  const requiredClearance = clearanceLookup(board);
  const layerOrder = new Map(board.layers.map(layer => [layer.id, layer.order]));
  const start = layerOrder.get(startLayerId), end = layerOrder.get(endLayerId);
  if (start === undefined || end === undefined) return "Via layers are unavailable.";
  const coveredLayers = new Set(board.layers.filter(layer => layer.kind.startsWith("copper") && layer.order >= Math.min(start, end) && layer.order <= Math.max(start, end)).map(layer => layer.id));
  for (const drill of packageDrills(board)) {
    const holeRequired = board.constraints.hole_to_hole_clearance_nm + (drillNm + drill.diameter_nm) / 2;
    const copperRequired = drill.plated ? 0 : requiredClearance(netId, null) + (diameterNm + drill.diameter_nm) / 2;
    const broad = Math.max(holeRequired, copperRequired);
    if (Math.abs(position.x - drill.position.x) > broad || Math.abs(position.y - drill.position.y) > broad) continue;
    const distance = pointDistance(position, drill.position);
    const sameHole = distance === 0 && drillNm === drill.diameter_nm && drill.plated;
    if (!sameHole && distance < holeRequired) return "Via violates hole-to-hole clearance to a package drill.";
    if (distance < copperRequired) return "Via is too close to a non-plated package hole.";
  }
  for (const keepout of board.keepouts ?? []) {
    if (keepout.layer_ids.some(layerId => coveredLayers.has(layerId)) && pointOverlapsKeepout(position, diameterNm / 2, keepout.geometry, [])) return "Via intersects a copper keepout.";
  }
  for (const zone of board.zones ?? []) {
    if (zone.keepout && zone.layer_ids.some(layerId => coveredLayers.has(layerId)) && pointOverlapsKeepout(position, diameterNm / 2, zone.outline, zone.holes)) return "Via intersects a copper keepout zone.";
  }
  const padPolygons = terminalPadPolygons(board);
  for (const terminal of board.terminals) {
    if (terminal.net_id === netId || !terminal.layer_ids.some(layerId => coveredLayers.has(layerId))) continue;
    const polygon = padPolygons.get(terminal.id);
    if (polygon) {
      const required = requiredClearance(netId, terminal.net_id) + diameterNm / 2;
      if (pointMayBeNearPolygon(position, polygon, required) && (polygonContains(polygon, position) || polygonEdges(polygon).some(edge => pointToSegmentDistance(position, edge) < required))) return "Via is too close to another net's or an unassigned pad.";
      continue;
    }
    const required = requiredClearance(netId, terminal.net_id) + diameterNm / 2 + terminal.radius_nm;
    if (Math.abs(position.x - terminal.position.x) <= required && Math.abs(position.y - terminal.position.y) <= required && pointDistance(position, terminal.position) < required) return "Via is too close to another net's or an unassigned pad.";
  }
  for (const trace of board.traces) {
    if (trace.net_id === netId || !coveredLayers.has(trace.layer_id)) continue;
    const required = requiredClearance(netId, trace.net_id) + (diameterNm + trace.width_nm) / 2;
    if (trace.segments.some(segment => pointMayBeNearSegment(position, segment, required) && pointToSegmentDistance(position, segment) < required)) return "Via violates copper clearance to another net's track.";
  }
  for (const via of board.vias) {
    const drillRequired = board.constraints.hole_to_hole_clearance_nm + (drillNm + (via.drill_nm ?? 0)) / 2;
    const copperRequired = via.net_id === netId ? 0 : requiredClearance(netId, via.net_id) + (diameterNm + via.diameter_nm) / 2;
    const broadRadius = Math.max(drillRequired, copperRequired);
    if (Math.abs(position.x - via.position.x) > broadRadius || Math.abs(position.y - via.position.y) > broadRadius) continue;
    const distance = pointDistance(position, via.position);
    if (distance < drillRequired) return "Via violates hole-to-hole clearance.";
    if (via.net_id !== netId && distance < copperRequired) return "Via violates copper clearance to another net's via.";
  }
  return null;
}
