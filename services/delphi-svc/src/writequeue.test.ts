import assert from "node:assert/strict";
import test from "node:test";

import { WriteQueue } from "./writequeue.js";

test("wallet writes run one at a time in submission order", async () => {
  const queue = new WriteQueue();
  const events: string[] = [];

  const first = queue.run(async () => {
    events.push("first:start");
    await new Promise((resolve) => setTimeout(resolve, 20));
    events.push("first:end");
    return 1;
  });
  const second = queue.run(async () => {
    events.push("second:start");
    events.push("second:end");
    return 2;
  });

  assert.deepEqual(await Promise.all([first, second]), [1, 2]);
  assert.deepEqual(events, ["first:start", "first:end", "second:start", "second:end"]);
});

test("a rejected wallet write does not poison the queue", async () => {
  const queue = new WriteQueue();
  const failed = queue.run(async () => {
    throw new Error("reverted");
  });
  const next = queue.run(async () => "landed");

  await assert.rejects(failed, /reverted/);
  assert.equal(await next, "landed");
});
