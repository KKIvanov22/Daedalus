"use client";

import type { CanonicalBoard, PcbOperation } from "@/lib/contracts";

const DATABASE = "daedalus-pcb";
const STORE = "drafts";
const VERSION = 1;
const TAB_KEY = "daedalus-pcb-editor-tab-id";

export type BoardDraft = { baseRevisionId: string; baseBoard?: CanonicalBoard; board: CanonicalBoard; operations: PcbOperation[]; savedAt: number };

function draftKey(boardId: string): string {
  let tabId = sessionStorage.getItem(TAB_KEY);
  if (!tabId) {
    tabId = crypto.randomUUID();
    sessionStorage.setItem(TAB_KEY, tabId);
  }
  return `${boardId}:${tabId}`;
}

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
    return await new Promise<T>((resolve, reject) => {
      const request = action(db.transaction(STORE, mode).objectStore(STORE));
      request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error ?? new Error("Local draft operation failed."));
    });
  } finally { db.close(); }
}

export async function loadBoardDraft(boardId: string): Promise<BoardDraft | null> {
  const value = await transaction<unknown>("readonly", (store) => store.get(draftKey(boardId)))
    ?? await transaction<unknown>("readonly", (store) => store.get(boardId));
  if (!value || typeof value !== "object") return null;
  const draft = value as Partial<BoardDraft>;
  return typeof draft.baseRevisionId === "string" && typeof draft.savedAt === "number" && Array.isArray(draft.operations) && draft.board ? draft as BoardDraft : null;
}

export async function saveBoardDraft(boardId: string, draft: BoardDraft) { await transaction("readwrite", (store) => store.put(draft, draftKey(boardId))); }
export async function clearBoardDraft(boardId: string) {
  await transaction("readwrite", (store) => store.delete(draftKey(boardId)));
  await transaction("readwrite", (store) => store.delete(boardId));
}
