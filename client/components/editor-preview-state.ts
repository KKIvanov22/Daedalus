import type { CanonicalBoard, PcbOperation } from "../lib/contracts";

/** A response from an earlier revision or command batch cannot update the active draft. */
export function previewMatchesDraft(
  expectedSignature: string,
  pending: readonly PcbOperation[],
  expectedBaseBoard: CanonicalBoard | null,
  currentBaseBoard: CanonicalBoard | null,
): boolean {
  return expectedBaseBoard === currentBaseBoard && pending.map(operation => operation.operation_id).join(":") === expectedSignature;
}
