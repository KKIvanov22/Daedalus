import type { CanonicalBoard, PcbOperation } from "../lib/contracts";
import { inverseOperations } from "./placement-geometry.ts";

/** Treat replay onto a newer revision as one edit; stale snapshots are never reused. */
export function rebasedDraftHistory(baseBoard: CanonicalBoard, operations: PcbOperation[]) {
  return {
    board: baseBoard,
    operations: [] as PcbOperation[],
    forward: [...operations],
    inverse: inverseOperations(baseBoard, operations),
  };
}
