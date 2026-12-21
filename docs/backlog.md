# Backlog

Work that was discussed and deliberately deferred. Each entry records the agreed design so it
can be picked up without re-deciding it.

## Decided not to build: incident storm cleanup (`pd-incidents`)

Status: **declined by the maintainer** (2026-12-20). It was tabled on 2026-11-20 and will not be
implemented. Reopen it only as a new proposal.

The design that had been agreed, kept for reference: select incidents by service, a required
`--since` window, status and an optional title regex (or a CSV of IDs); `storm-plan` groups them
by service and normalized title with the oldest incident as the merge target; `storm-apply` runs
merge (default), resolve, ack, reassign or set-priority through `PUT /incidents` (max 250 per
call) and `PUT /incidents/{id}/merge`, with `--max-incidents` defaulting to 500 and merges kept
within one service unless `--allow-cross-service`.

## Candidates from the PagerDuty API schema (not yet discussed)

| Area | Endpoints | Bulk value |
|---|---|---|
| Incident Workflow definition writes | `PUT /incident_workflows/{id}` | Apply edited workflow steps from git. Deferred from `pd-incident-workflows`, which exports, diffs and manages trigger links: verify the step update format against a live account first. |
| Automation Actions | `/automation_actions/actions`, runners, service/team associations | Bulk-associate actions with services and teams. |
| Team escalation-policy ownership audit | `/teams/{id}/escalation_policies` | Covered by `pd-reorg`; a standalone report may still help. |
| Slack / MS Teams / Jira integration specs | separate specs under `reference/` | Bulk channel or project mappings per service. |

## Follow-ups from this round

- **First live runs:** run `pd-validate` (read-only), then `pd-sn-sync report` against
  `dallastx-dev`. Then do `--dry-run` passes of each write command against a sandbox scope.
- **Okta inbound OIDC for ServiceNow:** complete the setup with the Okta and ServiceNow admins
  ([servicenow-okta-setup.md](servicenow-okta-setup.md)).
- **PagerDuty-app business rules:** check whether they fire when `x_pd_integration_*` fields
  are updated, and tune the default `--max-writes` for `pd-sn-sync`.
- **Schedule team ownership:** confirm on one schedule that `PUT /schedules/{id}` with `teams`
  behaves as expected (`pd-reorg` relies on it; the OpenAPI schema marks it read-only).
