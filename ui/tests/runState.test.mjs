// Run with `npm test` (Node strips the types from the .ts it imports).
import assert from "node:assert/strict";
import { test } from "node:test";
import { afterStep, nextPoll } from "../src/runState.ts";

const run = (over = {}) => ({ status: "finished", kind: "report", approval: null,
  applied_run_status: null, schedule_id: null, drift: null, ...over });

test("an executing Run is read every second until it finishes", () => {
  assert.equal(nextPoll(run({ status: "queued" }), 0), 1000);
  assert.equal(nextPoll(run({ status: "running" }), 0), 1000);
  assert.equal(nextPoll(run(), 0), null);
});

test("a failed read is tried again, ever more slowly, and never ends the watch", () => {
  const waits = [1, 2, 3, 4, 50].map((n) => nextPoll(run({ status: "running" }), n));
  assert.deepEqual(waits, [2000, 4000, 8000, 10000, 10000]);
});

test("a finished Run is still read while its Approval or Drift can change", () => {
  for (const [status, wait] of [["awaiting-approval", 10000], ["approved", 10000],
    ["rejected", null], ["used", null], ["expired", null], [null, null]]) {
    assert.equal(nextPoll(run({ kind: "dry-run", approval: { status } }), 0), wait, status);
  }
  assert.equal(nextPoll(run({ schedule_id: "s" }), 0), 10000);
  assert.equal(nextPoll(run({ schedule_id: "s", drift: false }), 0), null);
});

test("a dry run is read until its apply has finished, because that can free it again", () => {
  const claimed = (applied_run_status) => nextPoll(
    run({ kind: "dry-run", approval: { status: "used" }, applied_run_status }), 0);
  assert.equal(claimed("queued"), 10000);
  assert.equal(claimed("running"), 10000);
  assert.equal(claimed("finished"), null);
});

test("a step's late answer never touches another Run's page", () => {
  assert.equal(afterStep("a", "a", "a"), "show");
  assert.equal(afterStep("b", "a", "a"), "open"); // e.g. the apply made from a dry run
  assert.equal(afterStep("a", "a", "b"), "ignore");
  assert.equal(afterStep("c", "a", "b"), "ignore");
});
