"""The Run, dry-run claim and Approval state machines under faults and races: a database
outage at the worst moment, two requests at once, a cancel that comes too late. Each test
names the rule it protects; docs/state-machines.md has the tables."""

import threading
from contextlib import contextmanager

import pytest
from conftest import HERE, OPERATOR, HeaderIdentity, explain, wait
from fastapi.testclient import TestClient
from sqlalchemy import event, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from test_approvals import apply as post_apply
from test_approvals import ask, decide, irreversible, reviewed, run

import pagerduty_ops_ui.app as app_module
import pagerduty_ops_ui.executor as executor_module
from pagerduty_ops_ui.app import create_app
from pagerduty_ops_ui.store import RunRecord, RunStore


def outage():
    return OperationalError("UPDATE runs", {}, Exception("database unavailable"))


def apply(client, dry_id):
    response = post_apply(client, dry_id)
    assert response.status_code == 201, response.text
    return response.json()


def ledger_outcomes(client, run_id):
    rows = client.get("/api/ledger", headers=OPERATOR).json()["rows"]
    return [r["outcome"] for r in rows if r["run_id"] == run_id]


# ---------- a finished command's real outcome is always recorded ----------

@pytest.mark.parametrize("failures", [1, 2])
def test_a_database_error_after_an_apply_keeps_its_real_outcome(client, monkeypatch, failures):
    dry = reviewed(client)
    real, seen = RunStore.finish, []

    def flaky(self, run_id, *args, **kwargs):
        if kwargs.get("stdout") == "APPLIED\n" or seen:  # from the apply's own result on
            seen.append(run_id)
            if len(seen) <= failures:
                raise outage()
        return real(self, run_id, *args, **kwargs)

    monkeypatch.setattr(RunStore, "finish", flaky)
    applied = wait(client, apply(client, dry["id"])["id"], timeout=15)
    assert (applied["outcome"], applied["stdout"]) == ("succeeded", "APPLIED\n"), explain(applied)
    assert ledger_outcomes(client, applied["id"]) == ["succeeded"]


def test_retries_keep_their_longest_wait_however_long_an_outage_lasts():
    assert [executor_module.backoff(n) for n in (1, 2, 7, 5000)] == [0.5, 1.0, 30.0, 30.0]


def test_a_database_error_before_a_run_starts_does_not_leave_it_running(client, monkeypatch):
    real, failed = RunStore.record, []

    def flaky(self, run_id):
        if not failed and threading.current_thread().name.startswith("pd-ops-run-"):
            failed.append(run_id)
            raise outage()
        return real(self, run_id)

    monkeypatch.setattr(RunStore, "record", flaky)
    created = client.post("/api/runs", json={"command": "ui-fixture", "argv": []},
                          headers=OPERATOR).json()
    assert wait(client, created["id"], timeout=10)["outcome"] == "failed"
    assert failed


def test_a_database_error_while_an_apply_writes_does_not_kill_it(client, monkeypatch, settings):
    dry = reviewed(client)
    settings.extra_env["UI_FIXTURE_APPLY_SLEEP"] = "1"
    real = RunStore.update

    def flaky(self, run_id, **values):
        if "pid" in values and self.record(run_id).kind == "apply":
            raise outage()
        return real(self, run_id, **values)

    monkeypatch.setattr(RunStore, "update", flaky)
    applied = wait(client, apply(client, dry["id"])["id"])
    assert applied["outcome"] == "succeeded", explain(applied)


def test_an_apply_whose_output_files_cannot_be_read_is_not_said_to_be_unapplied(
        client, monkeypatch, settings):
    dry = reviewed(client)
    real = executor_module.run_files.collect_outputs

    def locked(run_dir, inputs):
        record = RunStore(settings.database_url).record(run_dir.name)
        if record.kind == "apply":
            raise PermissionError("the file is open in another process")
        return real(run_dir, inputs)

    monkeypatch.setattr(executor_module.run_files, "collect_outputs", locked)
    applied = wait(client, apply(client, dry["id"])["id"])
    assert (applied["outcome"], applied["exit_code"], applied["stdout"]) == (
        "failed", 0, "APPLIED\n"), explain(applied)
    assert "open in another process" in applied["message"]
    assert "can be applied again" not in applied["message"]
    assert run(client, dry["id"])["applied_run_id"] == applied["id"]


def test_a_cancel_that_comes_too_late_is_not_recorded_on_the_run(client, monkeypatch, settings):
    real = executor_module.run_files.collect_outputs

    def cancelled_meanwhile(run_dir, inputs):  # the command has ended; its Run has not yet
        assert RunStore(settings.database_url).request_cancel(run_dir.name, "ann@dallas.gov")
        return real(run_dir, inputs)

    monkeypatch.setattr(executor_module.run_files, "collect_outputs", cancelled_meanwhile)
    created = client.post("/api/runs", json={"command": "ui-fixture", "argv": []},
                          headers=OPERATOR).json()
    done = wait(client, created["id"])
    assert (done["outcome"], done["cancelled_by"]) == ("succeeded", None)


def test_a_fresh_dry_run_that_cannot_start_does_not_stay_running(client, monkeypatch):
    dry = reviewed(client)

    def no_process(*args, **kwargs):
        raise OSError("cannot start a process")

    monkeypatch.setattr(executor_module, "run_command", no_process)
    applied = wait(client, apply(client, dry["id"])["id"])
    assert applied["outcome"] == "failed"
    fresh = run(client, applied["fresh_dry_run_id"])
    assert (fresh["status"], fresh["outcome"]) == ("finished", "failed")
    assert run(client, dry["id"])["applied_run_id"] is None


def test_a_report_runs_even_if_it_cannot_be_read_back(client, monkeypatch):
    real, failed = RunStore.get, []

    def flaky(self, run_id):
        if not failed:
            failed.append(run_id)
            raise outage()
        return real(self, run_id)

    monkeypatch.setattr(RunStore, "get", flaky)
    with pytest.raises(OperationalError):
        client.post("/api/runs", json={"command": "ui-fixture", "argv": []}, headers=OPERATOR)
    assert wait(client, failed[0], timeout=10)["outcome"] == "succeeded"


# ---------- a dry run is claimed only by an apply that exists ----------

@contextmanager
def database_lost_when(matches, failures=None):
    """From the first statement `matches` picks, every matching statement (or, with
    `failures` None, every statement at all) fails, as when the database goes away."""
    state = {"lost": False, "count": 0}

    def hook(_conn, _cursor, statement, parameters, _context, _many):
        if matches(statement, parameters):
            state["lost"] = True
        elif failures is not None:
            return
        if state["lost"] and (failures is None or state["count"] < failures):
            state["count"] += 1
            raise outage()

    event.listen(Engine, "before_cursor_execute", hook)
    try:
        yield state
    finally:
        event.remove(Engine, "before_cursor_execute", hook)


def test_an_outage_while_queueing_an_apply_leaves_the_dry_run_applicable(client):
    dry = reviewed(client)
    with database_lost_when(lambda sql, params: sql.startswith("INSERT INTO runs")
                            and "apply" in params) as state:
        with pytest.raises(OperationalError):
            post_apply(client, dry["id"])
    assert state["lost"]
    assert run(client, dry["id"])["applied_run_id"] is None
    assert wait(client, apply(client, dry["id"])["id"])["outcome"] == "succeeded"


def test_a_claim_by_an_apply_that_was_never_stored_is_released_at_startup(
        settings, catalog, monkeypatch):
    # Left by an older version, which claimed the dry run and stored the apply separately.
    monkeypatch.syspath_prepend(str(HERE))

    def service():
        return TestClient(create_app(settings, identity=HeaderIdentity(), catalog=catalog),
                          headers={"X-PD-Ops-Request": "1"})

    with service() as client:
        dry, applied = reviewed(client), reviewed(client)
        kept = wait(client, apply(client, applied["id"])["id"])
    with RunStore(settings.database_url).engine.begin() as db:
        db.execute(update(RunRecord).where(RunRecord.id == dry["id"])
                   .values(applied_run_id="never-stored"))
    with service() as client:
        assert run(client, dry["id"])["applied_run_id"] is None
        assert run(client, applied["id"])["applied_run_id"] == kept["id"]  # a real one stays


def test_a_claimed_dry_run_says_how_far_its_apply_is(client, settings):
    # So an open page knows whether the claim can still be released.
    dry = reviewed(client)
    assert run(client, dry["id"])["applied_run_status"] is None
    settings.extra_env["UI_FIXTURE_APPLY_SLEEP"] = "1"
    queued = apply(client, dry["id"])
    assert run(client, dry["id"])["applied_run_status"] in ("queued", "running")
    wait(client, queued["id"])
    assert run(client, dry["id"])["applied_run_status"] == "finished"


def test_an_apply_that_did_not_run_frees_its_dry_run_in_the_same_step(client, settings):
    dry = reviewed(client)
    settings.extra_env["UI_FIXTURE_DRIFT"] = "1"
    queued = apply(client, dry["id"])
    with database_lost_when(lambda sql, params: sql.startswith("UPDATE runs SET applied_run_id=")
                            and params[0] is None, failures=2):
        blocked = wait(client, queued["id"])
        free_at_once = run(client, dry["id"])["applied_run_id"] is None
    assert blocked["outcome"] == "changed"
    assert free_at_once


# ---------- an Approver's decision is never overwritten ----------

@pytest.mark.parametrize("verdict, status", [("reject", "rejected"), ("approve", "approved")])
def test_a_decision_racing_a_second_request_stands(client, monkeypatch, verdict, status):
    # Two requests at once (a double click, two tabs): the slower one has passed its checks
    # when the faster one is recorded and an Approver decides it.
    dry = irreversible(client)
    real, raced = app_module.verify_inputs, []

    def meanwhile(*args):
        if not raced:
            raced.append(1)
            assert ask(client, dry["id"]).status_code == 200
            assert decide(client, dry["id"], verdict).status_code == 200
        return real(*args)

    monkeypatch.setattr(app_module, "verify_inputs", meanwhile)
    assert ask(client, dry["id"]).status_code == 409
    approval = run(client, dry["id"])["approval"]
    assert (approval["status"], approval["decided_by"]) == (status, "cat@dallas.gov")


def test_the_approval_of_an_applied_dry_run_is_used_not_expired(client, clock):
    dry = irreversible(client)
    ask(client, dry["id"])
    decide(client, dry["id"], "approve")
    wait(client, apply(client, dry["id"])["id"])
    clock.advance(hours=48)
    assert run(client, dry["id"])["approval"]["status"] == "used"
