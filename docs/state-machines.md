# State machines

Most of this toolkit's state machines are implicit: no class names them, and the states are combinations of columns, files, plan items or live PagerDuty fields. This file lists them all, with their states, the rules that must always hold (invariants) and every transition the code makes.

**Keep it current.** A change that adds a state, a transition or a status column updates its table here, and adds a test for any new rule. `tests/ui/test_run_transitions.py`, `tests/unit/test_state_transitions.py` and `ui/tests/runState.test.mjs` hold the regression tests.

Terms such as Run, Apply and Approval are defined in [CONTEXT.md](../CONTEXT.md). In the tables, "atomic" means one conditional `UPDATE`, or one transaction, so of two racing callers only one succeeds.

- [Findings](#findings): invalid transitions the code could reach, and what was done
- UI service: [1 Run](#1-run) · [2 Writing slot](#2-the-writing-slot-and-an-applys-phases) · [3 Cancel](#3-cancel) · [4 Dry-run review and claim](#4-dry-run-review-and-claim) · [5 Approval](#5-approval) · [6 Expiry notice](#6-expiry-notice) · [7 Schedule](#7-schedule) · [8 Drift](#8-drift) · [9 Teams message](#9-teams-message) · [10 Run record, folder and Ledger](#10-run-record-folder-and-ledger) · [11 Run page](#11-run-page)
- Engine: [12 API request](#12-api-request) · [13 ServiceNow token](#13-servicenow-token) · [14 Bulk item](#14-bulk-item) · [15 Diff-first apply and Prune](#15-diff-first-apply-and-prune) · [16 Reorg item](#16-reorg-plan-item) · [17 Team removal](#17-team-removal) · [18 ServiceNow plan and receipt](#18-servicenow-plan-and-rehearsal-receipt) · [19 SCIM item](#19-scim-plan-item) · [20 Event Rules migration](#20-event-rules-migration) · [21 CMDB table](#21-cmdb-table)

## Findings

### Confirmed and fixed

Each was reproduced by a test that failed on `main` at 173f26c, unless the evidence column says otherwise. They are in order of impact.

| Issue | Impact | Invalid state or transition that was reachable | Trigger | Evidence |
|---|---|---|---|---|
| [#117](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/117) | High | An apply that succeeded recorded as `failed`, "can be applied again" | One database error as it finished | `test_a_database_error_after_an_apply_keeps_its_real_outcome` |
| #117 | High | A Run `running` for ever, with no process and no Ledger row | A longer outage at that moment, or an error before it started | same test; `..._before_a_run_starts_does_not_leave_it_running`; `test_a_report_runs_even_if_it_cannot_be_read_back`; `test_a_fresh_dry_run_that_cannot_start_does_not_stay_running` |
| #117 | High | A writing process killed part way, then recorded as never run | Storing its process ID failed | `test_a_database_error_while_an_apply_writes_does_not_kill_it` |
| #117 | High | A finished apply recorded as never run, its output lost | An output file held open | `test_an_apply_whose_output_files_cannot_be_read_...` |
| #117 | Low | `succeeded` and `cancelled_by` together | A cancel between the command's end and its record | `test_a_cancel_that_comes_too_late_is_not_recorded_on_the_run` |
| [#118](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/118) | High | A policy, schedule, business service, template or custom field on neither side of a move or rename | The addition failed, the removal still ran | `..._keeps_a_resource_on_its_team_...`; the three `..._prune_deletes_nothing_after_a_failed_create` |
| #118 | High | Someone off the team but still on call | Interactive removal: a failed schedule update was ignored, and schedule layers were never matched | the two `test_interactive_removal_...` |
| [#119](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/119) | High | Someone who left a team put back on it; the account owner's role changed | PagerDuty changed between plan and apply | `test_reorg_never_puts_back_...`; `test_reorg_never_changes_the_role_of_the_account_owner` |
| #119 | High | "Fresh dry run matches" without PagerDuty having been read | Any `pd-reorg` apply through the UI | `test_reorg_dry_run_changes_when_live_state_does` |
| [#120](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/120) | Medium | A dry run claimed for ever by an apply that was never stored or never ran | A crash or outage between two transactions | `test_an_outage_while_queueing_...`; `test_a_claim_by_an_apply_that_was_never_stored_...`; `..._frees_its_dry_run_in_the_same_step` |
| #120 | Medium | `rejected` or `approved` back to `awaiting-approval` | Two requests at once, with a decision between them | `test_a_decision_racing_a_second_request_stands` |
| #120 | Low | A used Approval shown as `expired` | 24 hours passing | `test_the_approval_of_an_applied_dry_run_is_used_not_expired` |
| [#121](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/121) | Medium | The same object created twice; an override that flips on every run; a CMDB table left disabled; "failed" for a delete already done | Re-runs, repeated or contradictory rows, another UTC offset, a lost response | the "never repeats a write" and "already gone" tests |
| [#122](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/122) | Medium | Off schedules and policies but never off the team | Requests to paths missing from PagerDuty's published schema | The [published schema](https://github.com/PagerDuty/api-schema) only; not tried on a live account |
| [#123](https://github.com/AJHMH/PagerDuty-Ops-Scripts/issues/123) | Low | A page that stops following an executing Run, or shows another Run | One failed read; a late answer after moving on | `ui/tests/runState.test.mjs`, and a browser check |

### Reachable, and accepted

These were considered and left as they are. Each errs on the safe side, or can't be decided from here.

| Where | What can happen | Why it is accepted |
|---|---|---|
| 1 Run | Killed between starting a process and storing its ID (Linux), a restart can't find the process to kill it | A window of milliseconds. Windows, the production platform, kills the Job Object with the service |
| 1 Run | The connection drops exactly as "start" commits: `running` with no process until the next restart | The service can't tell whether it committed. The restart records it as Stopped |
| 2 Slot | A shutdown between the fresh dry run and the apply gives Stopped, not back in the queue | Says "may have been partly applied" when nothing was. A fresh dry run shows the truth |
| 2 Slot | Two service instances on one store would run two applies at once, and each start would stop the other's Runs | Unsupported: one process only (ADR 0012) |
| 7 Schedule | An unexpected error after a firing is claimed loses that firing | At most once by design. The next time still fires |
| 9 Teams | A message is lost if the service stops while it waits | Notices are best effort. The Approval itself is in the store |
| 13 Token | A token that expires during 429 retries isn't refreshed again | The write fails with 401, the run aborts, and a re-run continues |
| 14 Bulk | Overrides: a delete still runs after a create for the same schedule failed | The rows are independent: nothing in the CSV links them |
| 14 Bulk | A schedule or policy edited by someone else between our read and write is overwritten | PagerDuty has no conditional update. Reads are made as late as possible |
| 18 Receipt | A receipt survives a later failed rehearsal of the same plan; one dated in the future never ages out | It still proves one clean rehearsal of that exact plan. Production also checks each live value |
| 20 Migration | `convert` counts as done whatever `convert_status` says | PagerDuty documents failure as HTTP 400. `inventory` shows the real state |

---

# UI service

## 1 Run

**Where:** `runs.status`, `outcome`, `pid`, `exit_code` (`store.py`); `Executor` (`executor.py`).

| State | Columns |
|---|---|
| Queued | `status=queued`. Applies only |
| Running | `status=running`, `started_at` set |
| Finished | `status=finished`, `finished_at` and exactly one `outcome` |

Outcomes: `succeeded`, `failed`, `usage-error` and `auth-error` come from the exit code; `stopped` from a cancel, timeout or shutdown; `changed` only for an apply whose fresh dry run differed.

**Invariants**
1. Finished is final. `finish`, `cancel_queued` and `stop_interrupted` all require the earlier status in their `UPDATE`.
2. `outcome` is set if, and only if, the Run is Finished.
3. If a command ran, its own outcome is recorded, however long that takes. "Nothing was applied; it can be applied again" is said only when no process was started.
4. A command whose output isn't all kept is never `succeeded`.
5. `cancelled_by` is on a Finished Run only if it is `stopped`.
6. A Finished apply has exactly one Ledger row (while the Ledger is on), written in the same transaction.

| From | Event | Guard | To | Code |
|---|---|---|---|---|
| – | Report or dry run requested | gate passed | Running, then a thread starts it | `start_now` |
| – | Apply requested | see [4](#4-dry-run-review-and-claim) | Queued | `queue_apply` |
| – | A due schedule is refused by the engine | – | Finished `usage-error`, in one step | `refuse_scheduled` |
| Queued | Its turn comes | atomic: still queued | Running | `store.start` |
| Queued | Cancelled | atomic: still queued | Finished `stopped` | `cancel_queued` |
| Running | The command ends | – | Finished, outcome by exit code | `_execute` |
| Running | Cancel, timeout or shutdown | – | process tree killed; Finished `stopped` | `run_command` |
| Running | The command never started | – | Finished `failed`, with a note | `_record_failure` |
| Running | Output or its files can't be kept | the command ended | Finished; `succeeded` becomes `failed`; exit code kept | `_incomplete` |
| Running | The store can't be reached | transient error | stays Running; the result is stored again after 0.5 s, then up to every 30 s | `_finish` |
| Running | … and the service stops | 3 more tries | stays Running for the next start | `Unrecorded` |
| Running (apply) | Shutdown during its fresh dry run | nobody cancelled it | Queued, in its old place | `requeue` |
| Running | The service starts | – | Finished `stopped`; leftover process killed | `stop_interrupted` |

While a Run is Running, its log grows (`update_log`, only while Running). A failed log or process-ID write is logged and never stops the command.

## 2 The writing slot, and an apply's phases

**Where:** `_write_loop`, `_write_next`, `_apply` (`executor.py`). ADRs 0011 and 0012.

The slot is free or held by one apply. The writer is one thread, so it can hold only one. An apply inside the slot passes through these phases, which aren't stored:

| Phase | Leaves by | To |
|---|---|---|
| Checks | phase lowered, or Approval no longer valid | `failed`, dry run freed |
| Checks | an input file changed | `changed`, dry run freed |
| Checks | all pass | Fresh dry run |
| Fresh dry run | cancelled or timed out | `stopped`, dry run stays claimed |
| Fresh dry run | the service is stopping | back to Queued |
| Fresh dry run | didn't succeed | `failed`, dry run freed |
| Fresh dry run | output hash differs | Approval withdrawn, then `changed`, dry run freed |
| Fresh dry run | matches, but the Approval expired meanwhile | `failed`, dry run freed |
| Fresh dry run | matches | Applying |
| Applying | the command ends | its outcome, dry run stays claimed |
| any before Applying | an unexpected error | `failed` ("nothing was applied"), dry run freed; a fresh dry run already stored is `failed` too |

**Invariants**
1. At most one apply executes, and nothing else is written between its fresh dry run and its writes.
2. Nothing is written unless the fresh dry run's `output_hash` equals the reviewed one. This is only as good as the command's dry run, so every dry run must read live state.
3. The slot is held until the apply's result is stored.
4. The writer outlives errors: it retries after 0.5 s, then up to every 30 s.

## 3 Cancel

**Where:** `Cancel` and `Executor.cancel`; `runs.cancelled_by`.

| From | Event | Guard | To |
|---|---|---|---|
| Not cancelled | Cancel a Queued apply | atomic | Finished `stopped`; nothing ran |
| Not cancelled | Cancel a Running Run | atomic: Running and `cancelled_by` empty | `cancelled_by` stored, then the signal is set |
| Requested | The command sees the signal within 0.2 s | – | Finished `stopped`, `cancelled_by` kept |
| Requested | The command had already ended | – | Finished with its real outcome, `cancelled_by` cleared |
| any | A second cancel, or the Run has finished | – | refused (409) |

**Invariants**
1. A cancel stored before its signal is registered still counts: the signal is registered first and the row read second.
2. An apply and its fresh dry run share one signal, so cancelling either cancels the apply before it writes.
3. After the command ends, who cancelled it is read from memory, not the store, so an outage can't change the outcome.

## 4 Dry-run review and claim

**Where:** `runs.reviewed_by`, `applied_run_id`; `queue_apply` and `finish(release=True)` (`store.py`).

| State | Columns |
|---|---|
| Unreviewed | `reviewed_by` empty |
| Reviewed | `reviewed_by` set, `applied_run_id` empty |
| Claimed | `applied_run_id` names its apply |

| From | Event | Guard | To |
|---|---|---|---|
| Unreviewed | Its requester reviews it | it `succeeded` | Reviewed |
| Reviewed | Its reviewer applies it | gate, phase, caps and Approval pass; atomic | Claimed, and the apply Queued, in one transaction |
| Claimed | The apply wrote nothing (`failed` in its checks, or `changed`) | – | Reviewed, in the transaction that finishes the apply |
| Claimed | The apply ran, or was `stopped` | – | stays Claimed; Stopped offers a fresh dry run instead |
| Claimed | The service starts, and the apply isn't in the store | left by an older version | Reviewed |

**Invariants**
1. A dry run is applied at most once.
2. `applied_run_id` always names a stored Run.
3. A freed dry run had nothing written from it.

## 5 Approval

**Where:** `runs.approval_*` (`approvals.py`, `store.py`). Expired and used aren't stored: they are worked out from the time and the claim.

| State | Stored status | Also |
|---|---|---|
| Not needed | empty, no reasons | the engine finds nothing irreversible |
| Needed | empty, with reasons | set at review |
| Awaiting | `awaiting-approval` | before `approval_expires_at` |
| Approved | `approved` | before `approval_expires_at`, dry run not claimed |
| Expired | either of the above | at or after `approval_expires_at` |
| Used | `approved` | on the apply, and on the dry run while Claimed |
| Rejected, Withdrawn | `rejected`, `withdrawn` | final |

| From | Event | Guard (atomic) | To |
|---|---|---|---|
| Needed, Expired | The requester asks | reviewed, not claimed, nobody has asked or it has expired | Awaiting, for 24 h |
| Awaiting | An Approver other than the requester approves | unexpired, not claimed | Approved, for 24 h |
| Awaiting | … rejects | same | Rejected |
| Awaiting, Approved | 24 h pass | – | Expired |
| Approved | The requester applies | unexpired | Used |
| Used | The apply wrote nothing, for a reason other than a new diff | dry run freed | Approved, or Expired |
| Approved, Used | The fresh dry run differs | – | Withdrawn |

**Invariants**
1. Rejected and Withdrawn never change again for that dry run.
2. Only one decision counts, and no request overwrites it.
3. An irreversible apply starts writing only with an unexpired Approval: checked when it is requested, when its turn comes, and after its fresh dry run.
4. The requester is never the Approver.

## 6 Expiry notice

**Where:** `approval_expiry_announced_at`; `claim_expiry_announcement`.

| From | Event | Guard (atomic) | To |
|---|---|---|---|
| Not announced | The sweep finds the Approval Expired | not claimed by an apply | Announced; one Teams message |
| Announced | The requester asks again | – | Not announced |

**Invariant:** each expiry is announced at most once, with the values it had when it expired.

## 7 Schedule

**Where:** `schedules.paused`, `next_run_at`; `Scheduler` (`schedules.py`). ADR 0014.

| From | Event | Guard | To |
|---|---|---|---|
| – | Created | the engine judges it read-only | Active, due at the next time |
| Active | `next_run_at` passes | atomic: not paused, `next_run_at` unchanged | Active, due after now; one Run starts |
| Active | The engine now refuses it | – | Active; a `usage-error` Run says why |
| Active | Paused | – | Paused |
| Paused | Resumed | – | Active, due after now |
| Active, Paused | Edited | judged again | same state, due after now |
| any | Deleted | – | gone; its Runs stay |

**Invariants**
1. Times missed while the service was down collapse into one Run. Times missed while paused don't run.
2. One due time starts at most one Run.
3. A schedule never starts a Run that writes.

## 8 Drift

**Where:** `runs.drift`; `judge_finished`. Only for Scheduled runs.

| From | Event | Guard (atomic) | To |
|---|---|---|---|
| Undecided (`NULL`) | A tick after the Run finished | still undecided | Found, and one Teams message; or None found |

**Invariant:** decided once, and only after the Run has finished. A command that failed before its summary line isn't Drift.

## 9 Teams message

**Where:** `TeamsNotifier` (`notify.py`). In memory only.

| From | Event | To |
|---|---|---|
| Waiting | Teams accepts it | Sent |
| Waiting | Network error, 429 or 5xx, tries left | Waiting, longer |
| Waiting | Other 4xx, or no tries left | Dropped, logged |
| Waiting | The service stops | Dropped, counted in the log |

**Invariant:** a message never delays or fails the Approval or Run it is about.

## 10 Run record, folder and Ledger

**Where:** `purge` (`store.py`), `retention.py`. ADR 0013.

| From | Event | Guard | To |
|---|---|---|---|
| Kept | The purge, at 90 days | it and every Run linked to it are Finished and old enough; rows locked | Record deleted, then the folder |
| Folder left behind | The sweep | no Run owns it, and it is old | Deleted |
| Ledger row | – | – | never deleted while the Ledger is on |

**Invariant:** a dry run, its applies and their fresh dry runs are kept or deleted together, so a claim never outlives its apply.

## 11 Run page

**Where:** `ui/src/runState.ts`, `RunPage.tsx`.

| From | Event | To |
|---|---|---|
| Loading | The Run arrives | Shown |
| Loading | The read fails | Error; reload to try again |
| Shown | The Run can still change | read again after 1 s, or 10 s for an open Approval, an unfinished apply of this dry run, or undecided Drift |
| Shown | A read fails | Out of date: the last Run stays, with a notice; next try after 2, 4, 8, then every 10 s |
| Out of date | A read works | Shown |
| Shown | A step returns this Run | Shown, updated |
| Shown | A step returns a new Run | that Run's page |
| any | An answer arrives for a Run no longer on the page | ignored |

---

# Engine

## 12 API request

**Where:** `api.request` (PagerDuty), `ServiceNowClient._request` (ServiceNow).

| Method | Network error | 429 | 5xx | Other 4xx |
|---|---|---|---|---|
| PagerDuty `GET`, `PUT`, `DELETE` | retried | retried, honours `Retry-After` | retried | fails |
| PagerDuty `POST`, `PATCH` | fails | retried, 4 tries | fails: it may have been carried out | fails |
| ServiceNow `GET` | retried | retried | retried | 401: new token once; else fails |
| ServiceNow `PATCH` | fails | retried | fails | 401: new token once; else fails |

**Invariants**
1. A request that may have been carried out is repeated only if repeating it is harmless.
2. A retried `DELETE` can see 404 because the first try worked, so callers count 404 as done.
3. 401 or 403 ends the whole run (exit 3). Other failures are counted (exit 1).

## 13 ServiceNow token

**Where:** `_TokenAuth` (`servicenow.py`).

| From | Event | To |
|---|---|---|
| None | A request | Valid |
| Valid | Within 60 s of expiry | fetched again |
| Valid | The first try gets 401 | None, then fetched once |

## 14 Bulk item

**Where:** every CSV or list command: maintenance windows, extensions, overrides, tags, renames, roles, associations, subscriptions, service fields and so on.

| From | Event | To |
|---|---|---|
| Row | Malformed, or it contradicts another row | the whole run is refused (exit 2) before any write |
| Row | Repeats an earlier row | Skipped, logged |
| Row | Live state already matches | Skipped |
| Row | Otherwise | To do |
| To do | `--dry-run` | Previewed |
| To do | The write works, or a delete finds nothing | Done |
| To do | The write fails | Failed; the run goes on and exits 1 |
| To do | 401 or 403 | the run stops (exit 3) |

**Invariants**
1. Re-running the same file reaches the same end state and then writes nothing.
2. Rows are the same if they ask for the same thing. Times compare as instants, not text.

## 15 Diff-first apply and Prune

**Where:** `business_services`, `templates`, `custom_fields`, and similar export and apply pairs.

| In the file | Live | `--prune` | Change |
|---|---|---|---|
| yes | no | – | create |
| yes | differs | – | update |
| yes | same | – | none |
| no | yes | off | none, reported by some commands |
| no | yes | on | delete, capped where the command has `--max-deletes` |

**Invariants**
1. Names are the key, so a rename is a create and a delete. Once a create fails, deletes are held back and counted as failed. For custom fields that applies within the same kind of object.
2. Without `--apply -y`, nothing is written.

## 16 Reorg plan item

**Where:** `judge`, `apply_main` (`commands/reorg.py`). Every item is judged against live PagerDuty before the first write.

| Item | Done | To do | Refused |
|---|---|---|---|
| `add_member` | on the team with that role | not on the team | on it with another role; team gone |
| `set_team_role` | has that role | has another role | not on the team; team gone |
| `remove_member` | not on the team; team gone | on the team | – |
| `set_account_role` | has that role | has another role | is the account owner; user gone |
| `move_resource` | on the new team, off the old | on the old team, or no old team is named | on neither; resource gone |
| `remove_resource_team` | off that team; resource gone | on that team | – |

| From | Event | To |
|---|---|---|
| Done | – | skipped, logged |
| Refused | – | counted as failed: make a new plan |
| To do | an addition for the same user or resource was refused or failed, and this is a removal | held back, counted as failed |
| To do | `--dry-run` | previewed, with the live value |
| To do | written | Done, or Failed |

**Invariants**
1. Nobody, and no resource, ends up on neither team because one step failed.
2. The dry run changes whenever live state changes what the apply would do.

## 17 Team removal

**Where:** `commands/remove_team_members.py`.

On rotations → off schedules → off escalation policies → off the team.

**Invariants**
1. Whoever couldn't be taken off a schedule or policy stays on the team, so a re-run can finish.
2. With `--user-ids`, a removal that would empty a layer or rule is refused before any write.
3. Someone who has already left counts as removed.

## 18 ServiceNow plan and rehearsal receipt

**Where:** `commands/sn_sync.py`, `receipts.py`, `plan.py`.

| From | Event | Guard | To |
|---|---|---|---|
| Planned | Applied on a rehearsal instance | not a dry run, no failures | Rehearsed: a receipt named by the plan's hash |
| Planned | Applied to production | – | refused (exit 2) |
| Rehearsed | The plan is edited | – | Planned: the hash no longer matches |
| Rehearsed | 7 days pass (`SN_RECEIPT_MAX_AGE_DAYS`) | – | Planned |
| Rehearsed | Applied to production | receipt matches | items written |

For each item, `live == value` is skipped and `live == expected` is written. Anything else is refused on production, and written with a warning elsewhere.

**Invariant:** production is never written without a clean rehearsal of that exact plan. Dry runs need the receipt too.

## 19 SCIM plan item

**Where:** `commands/scim_user_sync.py`.

| From | Event | To |
|---|---|---|
| Planned | The plan is over 24 h old, malformed or over `--max-deletes` | everything refused (exit 2) |
| Planned deletion | The user is gone | skipped |
| Planned deletion | Owner, on call, ambiguous, or can't be checked | blocked, counted as failed |
| Planned name change | Already right | skipped |
| Planned name change | Changed by someone else since | refused: re-plan |
| Planned | Otherwise | written |

**Invariant:** a deletion can't be undone, so every condition is checked again just before it.

## 20 Event Rules migration

**Where:** `service_state`, `_select` (`commands/event_rules_migrate.py`).

| State | Event Rules | Converted | Orchestration active |
|---|---|---|---|
| `no_event_rules` | 0 | – | either |
| `needs_convert` | some | no | either |
| `needs_activate` | some | yes | no |
| `migrated` | some | yes | yes |

| From | Command | To |
|---|---|---|
| `needs_convert` | `convert` (irreversible) | `needs_activate` |
| `needs_convert` | `activate` | refused: those rules would stop applying |
| `needs_activate`, `no_event_rules` | `activate` | active |
| any active | `deactivate` | inactive |

**Invariants**
1. This tool never activates a service that has unconverted rules. Someone can do it in PagerDuty, and `inventory` then shows `needs_convert` with `eo_active` true.
2. If any selected service can't be read, nothing is changed.

## 21 CMDB table

**Where:** `tables_apply_main` (`commands/cmdb_enrichment.py`). Early Access.

| From | Event | To |
|---|---|---|
| Missing | `tables-apply` | Disabled, as PagerDuty creates it |
| Missing | `tables-apply --enable` | Active; or Disabled if enabling fails |
| Disabled | `tables-apply --enable` | Active, even if nothing else differs |
| any | the file differs | updated |

**Invariant:** re-running with `--enable` always ends with the listed tables enabled. The tool never disables one.
