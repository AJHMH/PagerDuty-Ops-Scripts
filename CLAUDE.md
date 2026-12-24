# CLAUDE.md

Python CLI toolkit for bulk PagerDuty administration (`pagerduty_ops/`), and a team web UI that
runs its commands as subprocesses (`pagerduty_ops_ui/`, `ui/`).

Most rules here are checks, not text: `tests/unit/test_contracts.py`, the ruff bans in
`pyproject.toml`, and `.claude/hooks/`. To see how a command should look, read
`pagerduty_ops/commands/apply_tags.py`. If a check blocks you, change your code, not the check.
To add a rule, add a check; add text here only for what a check can't decide.

## Commands

- Setup: `pip install -e ".[dev,ui]"`
- Before every commit: `python -m pytest`, `ruff check .`, `python -m mypy`
- Front end: `npm --prefix ui ci`, then `npm --prefix ui test` and `npm --prefix ui run build`

## Rules no check can decide

- A live write to PagerDuty or ServiceNow is the user's to run. Run `--dry-run`, then give them
  the real command.
- Early Access endpoints need an explicit `--early-access` flag, labelled in the help and README.
  `pd-v3-schedules` predates this: don't copy it.
- A dry run reads and shows live state. The UI compares two of them before it applies.
- Before changing a status, claim, approval, retry or timeout, read that machine's invariants in
  `docs/state-machines.md`, and update its table with the code. If a request would break an
  invariant, say so and offer the safe part.

## Pull requests

- Branch `feature/<topic>` or `fix/<topic>` from up-to-date `main`; one PR per branch. Stack on an
  unmerged branch only if you depend on it, and say so.

## Agent skills

Issues are on GitHub (`docs/agents/issue-tracker.md`), with the default triage labels
(`docs/agents/triage-labels.md`). Domain docs are single-context (`docs/agents/domain.md`).
