import type { CanonicalBoard } from "../lib/contracts";

export function netHasBoardReferences(board: CanonicalBoard, netId: string): boolean {
  return board.terminals.some((item) => item.net_id === netId) ||
    board.traces.some((item) => item.net_id === netId) ||
    board.vias.some((item) => item.net_id === netId) ||
    (board.zones ?? []).some((item) => item.net_id === netId);
}
