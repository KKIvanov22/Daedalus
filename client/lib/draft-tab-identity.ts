export type DraftTabIdentity = { id: string; copiedFrom?: string };
type Claim = (id: string) => Promise<(() => void) | null>;

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A cloned sessionStorage ID must fork before either tab can change its draft. */
export async function chooseDraftTabIdentity(storedId: string | null, claim: Claim, createId: () => string, persist: (id: string) => void): Promise<DraftTabIdentity> {
  const previous = storedId && uuidPattern.test(storedId) ? storedId : null;
  let candidate = previous ?? createId();
  for (;;) {
    const release = await claim(candidate);
    if (release) {
      try { persist(candidate); }
      catch (error) { release(); throw error; }
      return { id: candidate, copiedFrom: previous && previous !== candidate ? previous : undefined };
    }
    candidate = createId();
  }
}

const storageKey = "daedalus-pcb-editor-tab-id";
let identityPromise: Promise<DraftTabIdentity> | undefined;

/** One long-lived exclusive lease per live browser context, not per board request. */
export function browserDraftTabIdentity(): Promise<DraftTabIdentity> {
  if (identityPromise) return identityPromise;
  identityPromise = (async () => {
    if (!navigator.locks) throw new Error("Secure multi-tab draft storage requires a current browser over HTTPS or localhost.");
    return chooseDraftTabIdentity(sessionStorage.getItem(storageKey), id => new Promise<(() => void) | null>((resolve, reject) => {
      void navigator.locks.request(`pcb-draft-tab-${id}`, { ifAvailable: true }, async lock => {
        if (!lock) { resolve(null); return; }
        await new Promise<void>(release => resolve(release));
      }).catch(reject);
    }), () => crypto.randomUUID(), id => sessionStorage.setItem(storageKey, id));
  })().catch(error => { identityPromise = undefined; throw error; });
  return identityPromise;
}
