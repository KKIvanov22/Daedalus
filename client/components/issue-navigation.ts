import type { CanonicalBoard, PointNm } from "../lib/contracts";
import type { BoardObjectSelection } from "./board-hit-testing";

export type IssueTarget = {
  position: PointNm;
  layerIds: string[];
  componentId?: string;
  object?: BoardObjectSelection;
  netId?: string;
};

function center(points: readonly PointNm[]): PointNm | null {
  if (!points.length) return null;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const point of points) {
    minX = Math.min(minX, point.x); minY = Math.min(minY, point.y);
    maxX = Math.max(maxX, point.x); maxY = Math.max(maxY, point.y);
  }
  return { x: (minX + maxX) / 2, y: (minY + maxY) / 2 };
}

/** Built once per board, shared by canvas markers and issue navigation. */
export function buildIssueTargets(board: Pick<CanonicalBoard, "id" | "outline" | "components" | "terminals" | "traces" | "vias" | "layers" | "graphics" | "zones" | "nets">): Map<string, IssueTarget> {
  const targets = new Map<string, IssueTarget>();
  const netPoints = new Map<string, PointNm[]>();
  const netLayers = new Map<string, Set<string>>();
  const addNet = (netId: string | null | undefined, points: PointNm[], layers: string[]) => {
    if (!netId) return;
    const positions = netPoints.get(netId) ?? [];
    for (const point of points) positions.push(point);
    netPoints.set(netId, positions);
    const layerIds = netLayers.get(netId) ?? new Set<string>();
    for (const layer of layers) layerIds.add(layer);
    netLayers.set(netId, layerIds);
  };
  const boardCenter = center(board.outline.vertices);
  if (boardCenter) targets.set(board.id, { position: boardCenter, layerIds: [] });
  for (const component of board.components) targets.set(component.id, { position: component.position, componentId: component.id, layerIds: [] });
  for (const terminal of board.terminals) {
    targets.set(terminal.id, { position: terminal.position, componentId: terminal.component_id, layerIds: terminal.layer_ids, netId: terminal.net_id ?? undefined });
    addNet(terminal.net_id, [terminal.position], terminal.layer_ids);
    const component = targets.get(terminal.component_id);
    if (component) component.layerIds = [...new Set([...component.layerIds, ...terminal.layer_ids])];
  }
  for (const trace of board.traces) {
    const points = trace.segments.flatMap(segment => [segment.start, segment.end]);
    const position = center(points);
    if (position) targets.set(trace.id, { position, layerIds: [trace.layer_id], object: { kind: "track", id: trace.id }, netId: trace.net_id });
    addNet(trace.net_id, points, [trace.layer_id]);
  }
  const layerOrder = new Map(board.layers.map(layer => [layer.id, layer.order]));
  for (const via of board.vias) {
    const start = layerOrder.get(via.start_layer_id ?? ""), end = layerOrder.get(via.end_layer_id ?? "");
    const layers = start === undefined || end === undefined ? [] : board.layers.filter(layer => layer.kind.startsWith("copper") && layer.order >= Math.min(start, end) && layer.order <= Math.max(start, end)).map(layer => layer.id);
    targets.set(via.id, { position: via.position, layerIds: layers, object: { kind: "via", id: via.id }, netId: via.net_id });
    addNet(via.net_id, [via.position], layers);
  }
  for (const graphic of board.graphics ?? []) {
    const position = center(graphic.points);
    if (position) targets.set(graphic.id, { position, layerIds: [graphic.layer_id], object: { kind: "graphic", id: graphic.id } });
  }
  for (const zone of board.zones ?? []) {
    const position = center(zone.outline.vertices);
    if (position) targets.set(zone.id, { position, layerIds: zone.layer_ids, object: { kind: "zone", id: zone.id }, netId: zone.net_id ?? undefined });
    addNet(zone.net_id, zone.outline.vertices, zone.layer_ids);
  }
  for (const net of board.nets) {
    const position = center(netPoints.get(net.id) ?? []);
    if (position) targets.set(net.id, { position, layerIds: [...(netLayers.get(net.id) ?? [])], netId: net.id });
  }
  return targets;
}

export function resolveIssueTarget(targets: ReadonlyMap<string, IssueTarget>, issue: { entity_ids?: string[]; location?: [number, number] | null }): IssueTarget | null {
  const target = issue.entity_ids?.map(id => targets.get(id)).find(item => item !== undefined);
  if (issue.location?.length === 2 && issue.location.every(Number.isFinite)) return { ...target, position: { x: issue.location[0], y: issue.location[1] }, layerIds: target?.layerIds ?? [] };
  return target ?? null;
}

export function issueComponentIds(
  targets: ReadonlyMap<string, IssueTarget>,
  issues: readonly { severity: string; entity_ids?: readonly string[] }[],
): ReadonlySet<string> {
  const ids = new Set<string>();
  for (const issue of issues) {
    if (issue.severity !== "error" && issue.severity !== "fatal") continue;
    for (const id of issue.entity_ids ?? []) {
      const componentId = targets.get(id)?.componentId;
      if (componentId) ids.add(componentId);
    }
  }
  return ids;
}
