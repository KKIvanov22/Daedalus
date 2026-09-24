import type { BoardEnvelope, CanonicalBoard, PointNm } from "../lib/contracts";

export type Airwire = { net_id: string; start: PointNm; end: PointNm };

export function airwiresForBoard(board: CanonicalBoard, connectivity: BoardEnvelope["connectivity"]): Airwire[] {
  if (!connectivity) return [];
  const islandOf = new Map<string, number>();
  connectivity.islands.forEach((ids, index) => ids.forEach(id => islandOf.set(id, index)));
  const terminals = new Map(board.terminals.map(item => [item.id, item]));
  const result: Airwire[] = [];
  for (const net of board.nets) {
    const representatives = new Map<number, PointNm>();
    for (const id of net.terminal_ids) {
      const terminal = terminals.get(id), island = islandOf.get(id);
      if (terminal?.net_id === net.id && island !== undefined && !representatives.has(island)) representatives.set(island, terminal.position);
    }
    const points = [...representatives.values()];
    if (points.length < 2) continue;
    if (points.length > 512) {
      points.sort((a, b) => a.x - b.x || a.y - b.y);
      for (let index = 1; index < points.length; index++) result.push({ net_id: net.id, start: points[index - 1], end: points[index] });
      continue;
    }
    const visited = new Uint8Array(points.length);
    const distance = Array<number>(points.length).fill(Number.POSITIVE_INFINITY);
    const parent = Array<number>(points.length).fill(-1);
    distance[0] = 0;
    for (let count = 0; count < points.length; count++) {
      let closest = -1;
      for (let index = 0; index < points.length; index++) if (!visited[index] && (closest < 0 || distance[index] < distance[closest])) closest = index;
      if (closest < 0) break;
      visited[closest] = 1;
      if (parent[closest] >= 0) result.push({ net_id: net.id, start: points[parent[closest]], end: points[closest] });
      for (let index = 0; index < points.length; index++) {
        if (visited[index]) continue;
        const deltaX = points[index].x - points[closest].x, deltaY = points[index].y - points[closest].y;
        const nextDistance = deltaX * deltaX + deltaY * deltaY;
        if (nextDistance < distance[index]) { distance[index] = nextDistance; parent[index] = closest; }
      }
    }
  }
  return result;
}
