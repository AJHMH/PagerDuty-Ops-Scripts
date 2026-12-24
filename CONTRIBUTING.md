# Contributing

Thank you for helping improve **PagerDuty-Ops-Scripts**. This document describes how we work together and what to expect when you contribute. The repository's rules are checks where they can be (`tests/unit/test_contracts.py` and ruff), and [CLAUDE.md](CLAUDE.md) holds the few that can't.

## Code of conduct

Everyone participating in issues, pull requests, and discussions is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Python 3.10+.** Install the package with its dev tools, then install the pre-commit hooks (ruff and gitleaks):

  ```bash
  pip install -e ".[dev]"
  pre-commit install
  ```

- Read the [README](README.md) for the command list and environment variables (`PD_API_TOKEN`, `PD_TEAM_ID`, `PD_FROM_EMAIL`, and the `SN_*` / `OKTA_*` settings for ServiceNow).
- Many commands perform **bulk writes** against PagerDuty or ServiceNow. Always run `--dry-run` first, against a sandbox account or a narrow scope.

## How to contribute

1. **Issues first (optional but helpful).** For larger changes or new commands, opening an issue lets maintainers agree on scope before you invest time.
2. **One branch per feature.** Branch from up-to-date `main` with a name such as `feature/<topic>` or `fix/<topic>`. If your change depends on another unmerged branch, stack it on that branch and say so in the PR description.
3. **One pull request per branch, into `main`.** Use the [pull request template](.github/pull_request_template.md) as a checklist.

## Adding or changing a command

[docs/architecture.md](docs/architecture.md) says what each module is for. To add a command, write
`pagerduty_ops/commands/<name>.py` with `build_parser()`, `main(argv=None) -> int` and a `RISK`
declaration ([`risk.py`](pagerduty_ops/risk.py)), using `apply_tags.py` as a model, then run
`python -m pytest tests/unit`. It fails until the shim, `console_scripts.py`, `pyproject.toml`
(reinstall with `pip install -e .`), the README table and `docs/usage.md` all have the command,
and it checks most of the write-safety rules. You add the behavior tests: a dry run, a re-run
that writes nothing, bad input, a partial failure and an auth error.

For ServiceNow writes, read [docs/servicenow.md](docs/servicenow.md) first.

## Coding conventions

- **Never commit secrets,** `.env` files with real credentials or customer-specific identifiers.
- **Dependencies:** add new packages to `[project.dependencies]` in `pyproject.toml` (the source of truth) and to `requirements.txt`, with a version floor, and mention them in the PR.

## Testing and verification

Run all three before every commit. CI (`.github/workflows/ci.yml`) runs them too, on Python 3.10 and 3.12 on Linux and Python 3.12 on Windows (the UI host's platform), along with `pip-audit` and a gitleaks history scan.

```bash
python -m pytest tests/unit
```

```bash
ruff check .
```

```bash
python -m mypy
```

- Unit tests mock HTTP with `responses`. Never make live PagerDuty or ServiceNow calls in unit tests.
- Integration tests are opt-in and read-only:

  ```bash
  PD_TEST_TOKEN=your_sandbox_token python -m pytest tests/integration
  ```

- For write commands, also run a `--dry-run` against a sandbox account or a narrow scope.
- Say in the PR how you verified the change: tests added, commands run, or "documentation only".

## Documentation

- Update the README and `docs/usage.md` when you add a command, change flags, or change environment variables. Add a `CHANGELOG.md` entry under "Unreleased".
- Keep usage examples copy-pasteable and accurate.

## Licensing

By contributing, you agree that your contributions will be licensed under the same terms as the project ([MIT License](LICENSE)).
