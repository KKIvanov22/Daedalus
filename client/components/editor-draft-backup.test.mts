import assert from "node:assert/strict";
import test from "node:test";
import { createCoalescedDraftBackup } from "./editor-draft-backup.ts";

function fakeClock() {
  const tasks = new Map<number, () => void>();
  let nextId = 1;
  return {
    tasks,
    schedule(callback: () => void) { const id = nextId++; tasks.set(id, callback); return id as unknown as ReturnType<typeof setTimeout>; },
    cancel(timer: ReturnType<typeof setTimeout>) { tasks.delete(timer as unknown as number); },
    fire() { const [id, callback] = tasks.entries().next().value!; tasks.delete(id); callback(); },
  };
}

test("continuous edits retain the first deadline and write the latest snapshot", () => {
  const clock = fakeClock();
  const saved: string[] = [];
  const backup = createCoalescedDraftBackup<string>(value => { saved.push(value); }, 700, clock);
  backup.update("first");
  assert.deepEqual(saved, ["first"]);
  backup.update("second");
  backup.update("third");
  assert.equal(clock.tasks.size, 1);
  clock.fire();
  assert.deepEqual(saved, ["first", "third"]);
  backup.update("fourth");
  clock.fire();
  assert.deepEqual(saved, ["first", "third", "fourth"]);
});

test("cancel drops an undone draft; flush persists once before leaving", () => {
  const clock = fakeClock();
  const saved: string[] = [];
  const backup = createCoalescedDraftBackup<string>(value => { saved.push(value); }, 700, clock);
  backup.update("initial");
  backup.update("undone");
  backup.cancel();
  assert.equal(clock.tasks.size, 0);
  backup.update("leaving-first");
  backup.update("leaving-last");
  backup.flush();
  assert.deepEqual(saved, ["initial", "leaving-first", "leaving-last"]);
  assert.equal(clock.tasks.size, 0);
  backup.flush();
  assert.deepEqual(saved, ["initial", "leaving-first", "leaving-last"]);
});
