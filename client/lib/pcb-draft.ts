"use client";

import type { CanonicalBoard, PcbOperation } from "@/lib/contracts";
import { committedDraftRequest } from "./draft-transaction";
import { browserDraftTabIdentity } from "./draft-tab-identity";
import { advanceDraftGeneration, currentDraftGeneration, draftGenerationMatches } from "./draft-generation";
import { createDraftMutationQueue } from "./draft-mutation-queue";

const DATABASE = "daedalus-pcb";
const STORE = "drafts";
const VERSION = 1;
const checkedForkSources = new Set<string>();
const mutateDraft = createDraftMutationQueue();

export type CommitAttempt = { id: string; baseRevisionId: string; operations: PcbOperation[] };
export type BoardDraft = { baseRevisionId: string; baseBoard?: CanonicalBoard; board: CanonicalBoard; operations: PcbOperation[]; commitAttempt?: CommitAttempt; savedAt: number; generation?: string | null };

function draftKey(boardId: string, tabId: string): string { return `${boardId}:${tabId}`; }

function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, VERSION);
    request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains(STORE)) request.result.createObjectStore(STORE); };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Unable to open local drafts."));
  });
}

async function transaction<T>(mode: IDBTransactionMode, action: (store: IDBObjectStore) => IDBRequest<T>) {
  const db = await database();
  try {
    const tx = db.transaction(STORE, mode);
    return await committedDraftRequest(tx, () => action(tx.objectStore(STORE)));
  } finally { db.close(); }
}

export async function loadBoardDraft(boardId: string): Promise<BoardDraft | null> {
  const identity = await browserDraftTabIdentity();
  let value = await transaction<unknown>("readonly", store => store.get(draftKey(boardId, identity.id)));
  if (!value && identity.copiedFrom && !checkedForkSources.has(boardId)) {
    value = await transaction<unknown>("readonly", store => store.get(draftKey(boardId, identity.copiedFrom!)));
    if (value) await transaction("readwrite", store => store.put(value, draftKey(boardId, identity.id)));
  }
  // A saved fork must not resurrect its source draft on later SPA navigation.
  checkedForkSources.add(boardId);
  value ??= await transaction<unknown>("readonly", store => store.get(boardId));
  if (!value || typeof value !== "object") return null;
  const draft = value as Partial<BoardDraft>;
  return typeof draft.baseRevisionId === "string" && typeof draft.savedAt === "number" && Array.isArray(draft.operations) && draft.board && draftGenerationMatches(draft.generation ?? undefined, currentDraftGeneration(sessionStorage, boardId)) ? draft as BoardDraft : null;
}

export async function saveBoardDraft(boardId: string, draft: BoardDraft) {
  const generation = currentDraftGeneration(sessionStorage, boardId);
  await mutateDraft(boardId, async () => {
    const identity = await browserDraftTabIdentity();
    await transaction("readwrite", store => store.put({ ...draft, generation }, draftKey(boardId, identity.id)));
  });
}
export async function clearBoardDraft(boardId: string) {
  advanceDraftGeneration(sessionStorage, boardId, crypto.randomUUID());
  await mutateDraft(boardId, async () => {
    const identity = await browserDraftTabIdentity();
    const key = draftKey(boardId, identity.id);
    await transaction("readwrite", (store) => {
      store.delete(key);
      return store.delete(boardId);
    });
  });
}
