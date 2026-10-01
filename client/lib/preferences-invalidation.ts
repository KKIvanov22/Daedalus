export const PREFERENCES_INVALIDATION_KEY = "pcb-preferences-invalidated-v1";

/** Only a random invalidation nonce crosses tabs. Consumers must fetch authorized preferences again. */
export function notifyPreferencesChanged(storage: Pick<Storage, "setItem">, nonce: string): void {
  storage.setItem(PREFERENCES_INVALIDATION_KEY, nonce);
}
