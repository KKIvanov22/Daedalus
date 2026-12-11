export const ASSISTANT_RECOVERY_PREFIX = "pcb-assistant-command-recovery-v1:";
export const LEGACY_ASSISTANT_UNDO_PREFIX = "pcb-assistant-undo-request-v1:";
export const ASSISTANT_RECOVERY_SCHEMA = "assistant_command_recovery/1";
export const ASSISTANT_RECOVERY_REQUEST_TTL_MS = 24 * 60 * 60 * 1000;
export const ASSISTANT_RECOVERY_DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_RECORDS = 24;
const MAX_BYTES = 2 * 1024 * 1024;

export type AssistantRecoveryKind = "document" | "parse" | "analysis" | "scenario" | "spice_scenario" | "proposal_spice" | "proposal_command";
export type AssistantRecoveryRecord = {
  kind: AssistantRecoveryKind;
  key: string;
  request_id: string | null;
  revision: number | null;
  input: unknown;
  updated_at: number;
  expires_at: number;
};
type Envelope = {
  schema: typeof ASSISTANT_RECOVERY_SCHEMA;
  owner_id: string;
  board_id: string;
  records: AssistantRecoveryRecord[];
};

const validId = (value: unknown): value is string => typeof value === "string" && value.length > 0 && value.length <= 160 && !/[\u0000-\u001f]/.test(value);
const validKind = (value: unknown): value is AssistantRecoveryKind => ["document", "parse", "analysis", "scenario", "spice_scenario", "proposal_spice", "proposal_command"].includes(String(value));
const storageKey = (ownerId: string, boardId: string) => `${ASSISTANT_RECOVERY_PREFIX}${ownerId}:${boardId}`;

function safeInput(value: unknown, depth = 0): boolean {
  if (depth > 32) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.length <= 20_000 && value.every(item => safeInput(item, depth + 1));
  if (typeof value !== "object") return false;
  return Object.entries(value as Record<string, unknown>).every(([key, item]) =>
    !/(?:token|password|cookie|secret|authorization|credential)/i.test(key) && safeInput(item, depth + 1));
}

function validRecord(value: unknown, now: number): value is AssistantRecoveryRecord {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Partial<AssistantRecoveryRecord>;
  return validKind(record.kind) && validId(record.key) && (record.request_id === null || validId(record.request_id)) &&
    (record.revision === null || Number.isSafeInteger(record.revision) && record.revision! > 0) && safeInput(record.input) &&
    Number.isSafeInteger(record.updated_at) && Number.isSafeInteger(record.expires_at) &&
    record.updated_at! <= now + 60_000 && record.expires_at! > record.updated_at! && record.expires_at! - record.updated_at! <= ASSISTANT_RECOVERY_DRAFT_TTL_MS;
}

function readEnvelope(storage: Storage, ownerId: string, boardId: string, now: number): Envelope {
  const raw = storage.getItem(storageKey(ownerId, boardId));
  if (raw === null) return { schema: ASSISTANT_RECOVERY_SCHEMA, owner_id: ownerId, board_id: boardId, records: [] };
  if (raw.length > MAX_BYTES) throw new Error("Saved assistant recovery is larger than the supported storage limit.");
  let value: unknown;
  try { value = JSON.parse(raw); } catch { throw new Error("Saved assistant recovery is invalid. Remove it before continuing."); }
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Saved assistant recovery is invalid. Remove it before continuing.");
  const envelope = value as Partial<Envelope>;
  if (envelope.schema !== ASSISTANT_RECOVERY_SCHEMA || envelope.owner_id !== ownerId || envelope.board_id !== boardId || !Array.isArray(envelope.records) || envelope.records.length > MAX_RECORDS || !envelope.records.every(record => validRecord(record, now))) {
    throw new Error("Saved assistant recovery does not match this account and board. Remove it before continuing.");
  }
  const unique = new Set<string>();
  for (const record of envelope.records) {
    const identity = `${record.kind}:${record.key}`;
    if (unique.has(identity)) throw new Error("Saved assistant recovery contains duplicate request identities. Remove it before continuing.");
    unique.add(identity);
  }
  return { schema: ASSISTANT_RECOVERY_SCHEMA, owner_id: ownerId, board_id: boardId, records: envelope.records.filter(record => record.expires_at > now) };
}

function persist(storage: Storage, envelope: Envelope) {
  const raw = JSON.stringify(envelope);
  if (raw.length > MAX_BYTES) throw new Error("Assistant recovery storage is full. Resolve an earlier saved request or draft before continuing.");
  storage.setItem(storageKey(envelope.owner_id, envelope.board_id), raw);
}

export function readAssistantRecovery(storage: Storage, ownerId: string, boardId: string, now = Date.now()): AssistantRecoveryRecord[] {
  if (!validId(ownerId) || !validId(boardId)) throw new Error("A signed-in account and board are required for assistant recovery.");
  const envelope = readEnvelope(storage, ownerId, boardId, now);
  if (envelope.records.length === 0) storage.removeItem(storageKey(ownerId, boardId));
  else persist(storage, envelope);
  return envelope.records;
}

export function saveAssistantRecovery(storage: Storage, ownerId: string, boardId: string, record: Omit<AssistantRecoveryRecord, "updated_at" | "expires_at">, options: { now?: number; ttlMs?: number } = {}): AssistantRecoveryRecord[] {
  const now = options.now ?? Date.now();
  const ttl = options.ttlMs ?? (record.kind === "scenario" || record.kind === "spice_scenario" ? ASSISTANT_RECOVERY_DRAFT_TTL_MS : ASSISTANT_RECOVERY_REQUEST_TTL_MS);
  if (!validId(ownerId) || !validId(boardId) || !validKind(record.kind) || !validId(record.key) || !(record.request_id === null || validId(record.request_id)) || !(record.revision === null || Number.isSafeInteger(record.revision) && record.revision > 0) || !safeInput(record.input) || !Number.isSafeInteger(ttl) || ttl <= 0 || ttl > ASSISTANT_RECOVERY_DRAFT_TTL_MS) {
    throw new Error("Assistant recovery record is incomplete or contains unsupported data.");
  }
  const envelope = readEnvelope(storage, ownerId, boardId, now);
  const identity = `${record.kind}:${record.key}`;
  const updated: AssistantRecoveryRecord = { ...record, updated_at: now, expires_at: now + ttl };
  const records = [...envelope.records.filter(item => item.expires_at > now && `${item.kind}:${item.key}` !== identity), updated];
  if (records.length > MAX_RECORDS) throw new Error("Assistant recovery has too many unresolved requests. Resolve an earlier request before continuing.");
  persist(storage, { ...envelope, records });
  return records;
}

export function removeAssistantRecovery(storage: Storage, ownerId: string, boardId: string, kind: AssistantRecoveryKind, key: string, now = Date.now()): AssistantRecoveryRecord[] {
  const envelope = readEnvelope(storage, ownerId, boardId, now);
  const records = envelope.records.filter(record => record.expires_at > now && !(record.kind === kind && record.key === key));
  if (records.length) persist(storage, { ...envelope, records });
  else storage.removeItem(storageKey(ownerId, boardId));
  return records;
}

export function clearAssistantRecovery(storage: Storage, ownerId: string, boardId: string) {
  storage.removeItem(storageKey(ownerId, boardId));
}

export function clearAssistantRecoveryForBoard(storage: Storage, boardId: string) {
  const keys: string[] = [];
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index);
    if ((key?.startsWith(ASSISTANT_RECOVERY_PREFIX) || key?.startsWith(LEGACY_ASSISTANT_UNDO_PREFIX)) && key.endsWith(`:${boardId}`)) keys.push(key);
  }
  for (const key of keys) storage.removeItem(key);
}

export function clearAllAssistantRecovery(storage: Storage) {
  const keys: string[] = [];
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index);
    if (key?.startsWith(ASSISTANT_RECOVERY_PREFIX) || key?.startsWith(LEGACY_ASSISTANT_UNDO_PREFIX)) keys.push(key);
  }
  for (const key of keys) storage.removeItem(key);
}
