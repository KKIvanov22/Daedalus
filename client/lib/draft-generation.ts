export const DRAFT_GENERATION_PREFIX = "pcb-draft-generation-v1:";

export type DraftGenerationStorage = Pick<Storage, "getItem" | "setItem">;

export function currentDraftGeneration(storage: DraftGenerationStorage, boardId: string): string | null {
  return storage.getItem(`${DRAFT_GENERATION_PREFIX}${boardId}`);
}

/** A synchronous generation change makes any older in-flight draft invalid on the next load. */
export function advanceDraftGeneration(storage: DraftGenerationStorage, boardId: string, generation: string): void {
  storage.setItem(`${DRAFT_GENERATION_PREFIX}${boardId}`, generation);
}

export function draftGenerationMatches(saved: string | undefined, current: string | null): boolean {
  return current === null || saved === current;
}
