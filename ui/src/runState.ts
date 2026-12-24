// The Run page's own state machine, apart from React so it can be tested
// (ui/tests/runState.test.mjs; docs/state-machines.md has the table).
import type { Run } from "./api";

export const POLL_MS = 1000;
export const APPROVAL_POLL_MS = 10000;
export const MAX_RETRY_MS = 10000;

type Watched = Pick<Run, "status" | "kind" | "approval" | "schedule_id" | "drift"
  | "applied_run_status">;

// How long until the shown Run is read again, or null once nothing about it can change.
// `failures` counts the reads that failed since the last one that worked: each waits longer,
// and none ends the watch, because the Run goes on without this page.
export function nextPoll(run: Watched, failures: number): number | null {
  const unfinished = run.status !== "finished";
  // While an Approval can still change (an Approver's decision, or expiry), so a page left
  // open shows it without a reload (#77).
  const approvalOpen = run.kind === "dry-run"
    && (run.approval?.status === "awaiting-approval" || run.approval?.status === "approved");
  // An apply that wrote nothing frees its dry run, which can then be applied again.
  const applyPending = run.applied_run_status !== null && run.applied_run_status !== "finished";
  // A finished Scheduled run's Drift is decided on the scheduler's next tick (#80).
  const driftPending = !unfinished && run.schedule_id !== null && run.drift === null;
  if (!unfinished && !approvalOpen && !applyPending && !driftPending) return null;
  const wait = unfinished ? POLL_MS : APPROVAL_POLL_MS;
  return failures ? Math.max(wait, Math.min(MAX_RETRY_MS, POLL_MS * 2 ** failures)) : wait;
}

// What to do with the Run a step (cancel, review, apply, …) returned, given the Run it was
// taken on and the one on the page now: a late answer must not move or replace another Run.
export function afterStep(result: string, takenOn: string, shown: string
                          ): "show" | "open" | "ignore" {
  if (takenOn !== shown) return "ignore";
  return result === takenOn ? "show" : "open";
}
