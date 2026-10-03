type Timer = ReturnType<typeof setTimeout>;

type Clock = {
  schedule(callback: () => void, delayMs: number): Timer;
  cancel(timer: Timer): void;
};

const browserClock: Clock = {
  schedule: (callback, delayMs) => setTimeout(callback, delayMs),
  cancel: timer => clearTimeout(timer),
};

/** Start a backup immediately, then coalesce later edits into bounded trailing writes. */
export function createCoalescedDraftBackup<T>(write: (snapshot: T) => void, delayMs = 700, clock: Clock = browserClock) {
  let latest: T | null = null;
  let timer: Timer | null = null;

  function writeLatest() {
    const snapshot = latest;
    latest = null;
    if (snapshot !== null) write(snapshot);
  }

  function tick() {
    timer = null;
    if (latest !== null) {
      writeLatest();
      timer = clock.schedule(tick, delayMs);
    }
  }

  function flush() {
    if (timer !== null) clock.cancel(timer);
    timer = null;
    writeLatest();
  }

  return {
    update(snapshot: T) {
      if (timer === null) {
        write(snapshot);
        timer = clock.schedule(tick, delayMs);
      } else latest = snapshot;
    },
    cancel() {
      if (timer !== null) clock.cancel(timer);
      timer = null;
      latest = null;
    },
    flush,
  };
}
