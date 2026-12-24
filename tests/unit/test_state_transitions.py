"""Transitions the engine's commands must never make, whatever fails part way or changes
between a plan and its apply. Each test names the rule it protects; docs/state-machines.md
has the tables."""

import json
import sys

import pytest
import responses

from pagerduty_ops.api import PD_API_BASE as B
from pagerduty_ops.commands import (
    apply_tags,
    bulk_extensions,
    bulk_maintenance_window,
    business_services,
    cmdb_enrichment,
    custom_fields,
    patch_role,
    remove_team_members,
    reorg,
    schedule_overrides,
    templates,
    update_team_roles,
)
from pagerduty_ops.plan import new_plan, write_plan

BAD = {"error": {"message": "no"}}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PD_API_TOKEN", "t")
    monkeypatch.setenv("PD_FROM_EMAIL", "ops@dallas.gov")


def writes():
    return [(c.request.method, c.request.url.split(B)[1]) for c in responses.calls
            if c.request.method != "GET"]


def bodies(method):
    return [json.loads(c.request.body) for c in responses.calls if c.request.method == method]


def file(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return str(path)


def reorg_plan(tmp_path, *items):
    path = tmp_path / "plan.json"
    write_plan(new_plan("pd-reorg", list(items), generated_by="test"), str(path))
    return str(path)


def mock_members(team, **roles):
    responses.get(f"{B}/teams/{team}/members", json={"more": False, "members": [
        {"user": {"id": u}, "role": r} for u, r in roles.items()]})


def mock_policy_teams(policy, *teams):
    responses.get(f"{B}/escalation_policies/{policy}", json={"escalation_policy": {
        "id": policy, "teams": [{"id": t} for t in teams]}})


# ---------- a removal never follows the failed addition it depends on ----------

@responses.activate
def test_reorg_keeps_a_resource_on_its_team_when_the_move_off_it_failed(tmp_path):
    # One team swapped for two compiles to two additions and a separate removal.
    mock_policy_teams("PE1", "PA")
    mock_policy_teams("PE2", "PA")
    plan = reorg_plan(
        tmp_path,
        {"op": "move_resource", "kind": "escalation_policy", "id": "PE1", "to_team": "PB"},
        {"op": "move_resource", "kind": "escalation_policy", "id": "PE1", "to_team": "PC"},
        {"op": "remove_resource_team", "kind": "escalation_policy", "id": "PE1",
         "team_id": "PA"},
        {"op": "remove_resource_team", "kind": "escalation_policy", "id": "PE2",
         "team_id": "PA"})
    responses.put(f"{B}/teams/PB/escalation_policies/PE1", status=400, json=BAD)
    responses.put(f"{B}/teams/PC/escalation_policies/PE1", status=400, json=BAD)
    responses.delete(f"{B}/teams/PA/escalation_policies/PE1", status=204)
    responses.delete(f"{B}/teams/PA/escalation_policies/PE2", status=204)
    assert reorg.main(["apply", plan, "-y"]) == 1
    assert [w for w in writes() if w[0] == "DELETE"] == [
        ("DELETE", "/teams/PA/escalation_policies/PE2")]  # unrelated removals still run


@responses.activate
def test_business_services_prune_deletes_nothing_after_a_failed_create(tmp_path):
    # Renaming in the file is create + delete: without the create, the delete loses it.
    responses.get(f"{B}/teams", json={"teams": [], "more": False})
    responses.get(f"{B}/business_services", json={"more": False, "business_services": [
        {"id": "B1", "name": "Water"}]})
    responses.post(f"{B}/business_services", status=400, json=BAD)
    responses.delete(f"{B}/business_services/B1", status=204)
    path = file(tmp_path, "b.json", {"business_services": [{"name": "Water Billing"}]})
    assert business_services.main(["apply", "-i", path, "--apply", "-y", "--prune"]) == 1
    assert writes() == [("POST", "/business_services")]


@responses.activate
def test_templates_prune_deletes_nothing_after_a_failed_create(tmp_path):
    live = {"id": "T1", "name": "Outage", "templated_fields": {"message": "m"}}
    responses.get(f"{B}/templates", json={"templates": [live], "more": False})
    responses.get(f"{B}/templates/T1", json={"template": live})
    responses.post(f"{B}/templates", status=400, json=BAD)
    responses.delete(f"{B}/templates/T1", status=204)
    path = file(tmp_path, "t.json", {"templates": [
        {"name": "Major outage", "templated_fields": {"message": "m"}}]})
    assert templates.main(["apply", "-i", path, "--apply", "-y", "--prune"]) == 1
    assert writes() == [("POST", "/templates")]


FIELDS = f"{B}/services/custom_fields"


@responses.activate
def test_custom_fields_prune_deletes_nothing_after_a_failed_create(tmp_path):
    # Deleting a field deletes its data on every service.
    responses.get(FIELDS, json={"more": False, "fields": [
        {"id": "F1", "name": "tier", "data_type": "string", "field_type": "single_value"}]})
    responses.post(FIELDS, status=400, json=BAD)
    responses.delete(f"{FIELDS}/F1", status=204)
    file(tmp_path, custom_fields.SERVICE_FILE, {"fields": [
        {"name": "service_tier", "data_type": "string", "field_type": "single_value"}]})
    assert custom_fields.main(["apply", "-i", str(tmp_path), "--apply", "-y", "--prune"]) == 1
    assert writes() == [("POST", "/services/custom_fields")]


# ---------- pd-reorg apply judges each item against live state ----------

@responses.activate
def test_reorg_never_puts_back_someone_who_left_the_team_since_the_plan(tmp_path):
    mock_members("PA", PU2="manager")
    plan = reorg_plan(tmp_path, {"op": "set_team_role", "team_id": "PA", "user_id": "PU1",
                                 "role": "manager"})
    responses.put(f"{B}/teams/PA/users/PU1", json={})  # a PUT would add them again
    assert reorg.main(["apply", plan, "-y"]) == 1
    assert writes() == []


@responses.activate
def test_reorg_never_changes_the_role_of_the_account_owner(tmp_path):
    responses.get(f"{B}/users/PU1", json={"user": {"id": "PU1", "role": "owner"}})
    responses.put(f"{B}/users/PU1", json={})
    plan = reorg_plan(tmp_path, {"op": "set_account_role", "user_id": "PU1", "role": "user"})
    assert reorg.main(["apply", plan, "-y"]) == 1
    assert writes() == []


@responses.activate
def test_reorg_rerun_skips_what_is_already_done(tmp_path):
    mock_members("PA")
    mock_members("PB", PU1="responder")
    mock_policy_teams("PE1", "PB")
    responses.get(f"{B}/users/PU2", json={"user": {"id": "PU2", "role": "observer"}})
    plan = reorg_plan(
        tmp_path,
        {"op": "add_member", "team_id": "PB", "user_id": "PU1", "role": "responder"},
        {"op": "set_account_role", "user_id": "PU2", "role": "observer"},
        {"op": "move_resource", "kind": "escalation_policy", "id": "PE1", "from_team": "PA",
         "to_team": "PB"},
        {"op": "remove_member", "team_id": "PA", "user_id": "PU1"})
    assert reorg.main(["apply", plan, "-y"]) == 0
    assert writes() == []


@responses.activate
def test_reorg_dry_run_changes_when_live_state_does(tmp_path, capsys):
    # The UI applies only if a fresh dry run matches the reviewed one (ADR 0011), so a dry run
    # that prints the plan without looking at PagerDuty would make that check meaningless.
    plan = reorg_plan(tmp_path, {"op": "set_team_role", "team_id": "PA", "user_id": "PU1",
                                 "role": "manager", "detail": "ann on PA"})
    previews = []
    for role in ("responder", "observer", "manager"):
        responses.reset()
        mock_members("PA", PU1=role)
        assert reorg.main(["apply", plan, "--dry-run"]) == 0
        previews.append([line for line in capsys.readouterr().err.splitlines()
                         if line.startswith("[dry-run]")])
        assert writes() == []
    assert len(previews[0]) == 1 and previews[0] != previews[1]
    assert previews[2] == []


@responses.activate
def test_a_reorg_item_the_plan_no_longer_describes_fails_the_dry_run_too(tmp_path):
    # PE1 left PA for PC since the plan; the UI only lets a dry run that succeeded be applied.
    mock_policy_teams("PE1", "PC")
    plan = reorg_plan(tmp_path, {"op": "move_resource", "kind": "escalation_policy", "id": "PE1",
                                 "from_team": "PA", "to_team": "PB"})
    assert reorg.main(["apply", plan, "--dry-run"]) == 1
    assert reorg.main(["apply", plan, "-y"]) == 1
    assert writes() == []


# ---------- re-running, or repeating a row, never repeats a write ----------

WINDOWS = "service_id,start_time,end_time,description\n"


@responses.activate
def test_an_existing_window_is_recognised_in_another_utc_offset(tmp_path):
    responses.get(f"{B}/maintenance_windows", json={"more": False, "maintenance_windows": [
        {"services": [{"id": "P1"}], "start_time": "2026-12-24T18:00:00-06:00",
         "end_time": "2026-12-24T20:00:00-06:00"}]})
    responses.post(f"{B}/maintenance_windows", json={})
    path = file(tmp_path, "w.csv",
                WINDOWS + "P1,2026-12-25T00:00:00Z,2026-12-25T02:00:00Z,patch\n")
    assert bulk_maintenance_window.main([path, "-y"]) == 0
    assert writes() == []


@responses.activate
def test_a_window_listed_twice_is_created_once(tmp_path):
    responses.get(f"{B}/maintenance_windows", json={"more": False, "maintenance_windows": []})
    responses.post(f"{B}/maintenance_windows", json={})
    path = file(tmp_path, "w.csv", WINDOWS
                + "P1,2026-12-25T00:00:00Z,2026-12-25T02:00:00Z,patch\n"
                + "P1,2026-12-24T18:00:00-06:00,2026-12-24T20:00:00-06:00,patch\n")
    assert bulk_maintenance_window.main([path, "-y"]) == 0
    assert len(writes()) == 1


@responses.activate
def test_an_extension_is_attached_once_to_a_service_listed_twice(tmp_path):
    responses.get(f"{B}/extension_schemas", json={"more": False, "extension_schemas": [
        {"id": "S1", "label": "Generic Webhook"}]})
    responses.get(f"{B}/extensions", json={"more": False, "extensions": []})
    responses.post(f"{B}/extensions", json={})
    path = file(tmp_path, "s.csv", "service_id\nP1\nP1\n")
    assert bulk_extensions.main(["--schema", "webhook", "--name", "n", "--endpoint-url",
                                 "https://x.example", "--services-csv", path, "-y"]) == 0
    assert len(writes()) == 1


OVERRIDES = "action,schedule_id,user_id,user_email,start,end\n"
SPAN = "PS1,PU1,,2026-12-24T00:00:00Z,2026-12-25T00:00:00Z\n"


@responses.activate
def test_an_override_listed_twice_is_created_once(tmp_path):
    responses.get(f"{B}/schedules/PS1/overrides", json={"overrides": []})
    responses.post(f"{B}/schedules/PS1/overrides", json=[{"status": 201}])
    path = file(tmp_path, "o.csv", OVERRIDES + f"create,{SPAN}create,{SPAN}")
    assert schedule_overrides.main([path, "-y"]) == 0
    assert len(bodies("POST")[0]["overrides"]) == 1


@responses.activate
def test_creating_and_deleting_the_same_override_is_refused(tmp_path):
    # Otherwise every run flips it: created when absent, deleted when present.
    path = file(tmp_path, "o.csv", OVERRIDES + f"create,{SPAN}delete,{SPAN}")
    responses.get(f"{B}/schedules/PS1/overrides", json={"overrides": []})
    responses.post(f"{B}/schedules/PS1/overrides", json=[{"status": 201}])
    with pytest.raises(SystemExit) as exc:
        schedule_overrides.main([path, "-y"])
    assert exc.value.code == 2 and writes() == []


@responses.activate
def test_adding_and_removing_the_same_tag_is_refused(tmp_path):
    responses.get(f"{B}/tags", json={"more": False, "tags": [{"id": "T1", "label": "tier1"}]})
    responses.post(f"{B}/users/PU1/change_tags", json={})
    path = file(tmp_path, "t.csv", "entity_type,entity_id,tag_label,action\n"
                                   "users,PU1,tier1,add\nusers,PU1,tier1,remove\n")
    with pytest.raises(SystemExit) as exc:
        apply_tags.main([path, "-y"])
    assert exc.value.code == 2 and writes() == []


@responses.activate
def test_a_table_left_disabled_by_a_failed_run_is_enabled_by_the_next(tmp_path):
    table = {"display_name": "Servers", "ci_table_name": "cmdb_ci_server", "field_mappings": [
        {"servicenow_field": f"f{i}", "event_field": f"e{i}"} for i in range(2)]}
    base = f"{B}/enrichment/integrations/servicenow/I1"
    responses.get(base, json={"integration": {"id": "I1", "cmdb_tables": [
        {"id": "T1", "status": "disabled", **table},
        {"id": "T2", "status": "active", **table, "display_name": "Apps"}]}})
    responses.post(f"{base}/tables/T1/enable", json={})
    path = file(tmp_path, "c.json", {"cmdb_tables": [table, {**table, "display_name": "Apps"}]})
    argv = ["tables-apply", path, "--integration-id", "I1", "--early-access"]
    assert cmdb_enrichment.main([*argv, "-y"]) == 0
    assert writes() == []  # only --enable enables
    assert cmdb_enrichment.main([*argv, "--enable", "-y"]) == 0
    assert writes() == [("POST", "/enrichment/integrations/servicenow/I1/tables/T1/enable")]


# ---------- an object that is already gone counts as removed ----------

@responses.activate
def test_deleting_a_field_that_is_already_gone_is_not_a_failure(tmp_path):
    # Also what a retried DELETE sees when the first attempt worked but its answer was lost.
    responses.get(FIELDS, json={"more": False, "fields": [
        {"id": "F1", "name": "old", "data_type": "string", "field_type": "single_value"}]})
    responses.delete(f"{FIELDS}/F1", status=404, json=BAD)
    file(tmp_path, custom_fields.SERVICE_FILE, {"fields": []})
    assert custom_fields.main(["apply", "-i", str(tmp_path), "--apply", "-y", "--prune"]) == 0


# ---------- team membership ----------

@responses.activate
def test_removing_a_member_who_is_already_gone_is_not_a_failure():
    responses.get(f"{B}/users/PU1", json={"user": {"id": "PU1", "name": "Ann"}})
    mock_members("PA", PU1="responder")
    responses.delete(f"{B}/teams/PA/users/PU1", status=404, json=BAD)
    assert remove_team_members.main(["--team-id", "PA", "--user-ids", "PU1", "-y"]) == 0


class Tty:
    def isatty(self):
        return True


def interactive(monkeypatch, schedule_put_status):
    """Ann is on schedule PS1's only layer with Bob; every prompt is answered yes."""
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    ann, bob = ({"user": {"id": i, "type": "user_reference"}} for i in ("PU1", "PU2"))
    responses.get(f"{B}/teams/PA/members", json={"more": False, "members": [
        {"user": {"id": "PU1", "summary": "Ann"}, "role": "responder"}]})
    responses.get(f"{B}/schedules", json={"more": False, "schedules": [{"id": "PS1"}]})
    responses.get(f"{B}/schedules/PS1/users", json={"users": [{"id": "PU1"}, {"id": "PU2"}]})
    responses.get(f"{B}/schedules/PS1", json={"schedule": {
        "id": "PS1", "name": "Primary", "schedule_layers": [{"id": "L1", "users": [ann, bob]}]}})
    responses.get(f"{B}/escalation_policies", json={"more": False, "escalation_policies": []})
    responses.put(f"{B}/schedules/PS1", status=schedule_put_status, json=BAD)
    responses.delete(f"{B}/teams/PA/users/PU1", status=204)


@responses.activate
def test_interactive_removal_takes_the_user_off_the_schedule_first(monkeypatch):
    interactive(monkeypatch, 200)
    assert remove_team_members.main(["--team-id", "PA"]) == 0
    assert writes() == [("PUT", "/schedules/PS1"), ("DELETE", "/teams/PA/users/PU1")]
    layer = bodies("PUT")[0]["schedule"]["schedule_layers"][0]
    assert [u["user"]["id"] for u in layer["users"]] == ["PU2"]


@responses.activate
def test_interactive_removal_keeps_a_user_whose_schedule_update_failed(monkeypatch):
    interactive(monkeypatch, 400)
    assert remove_team_members.main(["--team-id", "PA"]) == 1
    assert writes() == [("PUT", "/schedules/PS1")]


@responses.activate
def test_role_changes_use_the_documented_endpoints():
    # PagerDuty's API schema has PUT /teams/{id}/users/{user_id} and PUT /users/{id}; it has
    # no /teams/{id}/members/{user_id} and no PATCH /users/{id}.
    mock_members("PA", PU1="observer")
    responses.put(f"{B}/teams/PA/users/PU1", json={})
    assert update_team_roles.main(["--team-id", "PA", "--set-role", "manager", "-y"]) == 0
    responses.get(f"{B}/users", json={"more": False, "users": [{"id": "PU1", "role": "user"}]})
    responses.put(f"{B}/users/PU1", json={})
    assert patch_role.main(["--from-role", "user", "--to-role", "observer", "-y"]) == 0
