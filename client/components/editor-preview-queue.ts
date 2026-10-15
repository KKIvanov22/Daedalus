/** Keep at most one expensive preview in flight, retaining only the newest draft. */
export function createLatestPreviewQueue() {
  let running = false;
  let queued: (() => Promise<void>) | null = null;

  const start = (task: () => Promise<void>) => {
    running = true;
    void task().catch(() => {}).finally(() => {
      const next = queued;
      queued = null;
      if (next) start(next);
      else running = false;
    });
  };

  return {
    submit(task: () => Promise<void>) {
      if (running) queued = task;
      else start(task);
    },
    clear() { queued = null; },
  };
}
