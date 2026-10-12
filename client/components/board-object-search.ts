import type { CanonicalBoard } from "../lib/contracts";
import type { BoardObjectSelection } from "./board-hit-testing";

export type BoardObjectSearchResult = BoardObjectSelection & { label: string };

/** Bounded results keep the properties panel small even on large boards. */
export function searchBoardObjects(board: CanonicalBoard, query: string, limit = 20): BoardObjectSearchResult[] {
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const terms = normalizedQuery.split(/\s+/).filter(Boolean);
  if (!terms.length || limit < 1) return [];
  const results: BoardObjectSearchResult[] = [];
  const netNames = new Map(board.nets.map(net => [net.id, net.name]));
  const layerNames = new Map(board.layers.map(layer => [layer.id, layer.name]));
  const add = (kind: BoardObjectSelection["kind"], id: string, label: string) => {
    if (terms.every(term => label.toLocaleLowerCase().includes(term)) || id.toLocaleLowerCase().includes(normalizedQuery)) {
      results.push({ kind, id, label });
    }
    return results.length >= limit;
  };
  for (const [index, track] of board.traces.entries()) {
    if (add("track", track.id, `Track ${index + 1} · ${netNames.get(track.net_id) ?? "Unknown net"} · ${layerNames.get(track.layer_id) ?? "Unknown layer"}`)) return results;
  }
  for (const [index, via] of board.vias.entries()) {
    if (add("via", via.id, `Via ${index + 1} · ${netNames.get(via.net_id) ?? "Unknown net"}`)) return results;
  }
  for (const [index, graphic] of (board.graphics ?? []).entries()) {
    if (add("graphic", graphic.id, `Graphic ${index + 1} · ${layerNames.get(graphic.layer_id) ?? "Unknown layer"}`)) return results;
  }
  for (const [index, zone] of (board.zones ?? []).entries()) {
    if (add("zone", zone.id, `Zone ${index + 1} · ${netNames.get(zone.net_id ?? "") ?? "Keepout"} · ${zone.layer_ids.map(layerId => layerNames.get(layerId) ?? "Unknown layer").join(", ")}`)) return results;
  }
  return results;
}
