"""The repository's rules, as checks. A rule that can be tested lives here, not in CLAUDE.md.

Each check reads the source or the parsers, so it covers a new command without being told
about it. An exception is listed by name, and a listed exception that no longer applies fails.
"""

import argparse
import ast
import functools
import importlib
import json
import pathlib
import pkgutil
import re
import shutil
import subprocess

import pytest
import responses

from pagerduty_ops import commands
from pagerduty_ops.console_scripts import SCRIPTS
from pagerduty_ops.risk import APPLY_FLAG, Risk, declarations

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMANDS = sorted(m.name for m in pkgutil.iter_modules(commands.__path__))
SHIMS = [p for p in sorted(ROOT.glob("pd_*.py")) if p.name != "pd_common.py"]
SHIMS.append(ROOT / "update_service_notifications.py")


# ---------- reading the source ----------

@functools.cache
def tree(path):
    return ast.parse(path.read_text("utf-8"))


def command_tree(name):
    return tree(ROOT / "pagerduty_ops" / "commands" / f"{name}.py")


def calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == name]


def strings(node):
    return [n.value for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def is_write(call):
    """A request() that isn't a plain GET. A computed method counts as a write."""
    method = next((k.value for k in call.keywords if k.arg == "method"), None)
    return method is not None and not (isinstance(method, ast.Constant) and method.value == "GET")


def parsers():
    """(command, subcommand or None, parser, Risk) for every command."""
    for name in COMMANDS:
        module = importlib.import_module(f"pagerduty_ops.commands.{name}")
        for builder, declared in declarations(module).items():
            parser = getattr(module, builder)()
            if isinstance(declared, Risk):
                yield name, None, parser, declared
                continue
            subs = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
            for sub, risk in declared.items():
                yield name, sub, subs.choices[sub], risk


PARSERS = list(parsers())
WRITERS = [p for p in PARSERS if p[3].writes]


def ids(params):
    return ["-".join(filter(None, p[:2])) for p in params]


def options(parser):
    return {o for a in parser._actions for o in a.option_strings}


# ---------- every command is wired up everywhere ----------

def test_every_command_module_has_a_console_script():
    assert {module for module, _ in SCRIPTS.values()} == set(COMMANDS)


def _shim_target(path):
    """(module, function) of a shim, failing if it holds anything but the hand-over."""
    if path.name == "pd_get_teams_user_role.py":
        return "team_members", "main"  # also prints a deprecation notice
    doc, run_import, command_import, guard = tree(path).body
    assert isinstance(doc, ast.Expr)
    assert ast.unparse(run_import) == "from pagerduty_ops.cli import run"
    assert isinstance(command_import, ast.ImportFrom) and command_import.module
    function = command_import.names[0].name
    assert ast.unparse(guard) == f"if __name__ == '__main__':\n    run({function})"
    return command_import.module.removeprefix("pagerduty_ops.commands."), function


def test_every_console_script_has_a_root_shim_with_no_logic():
    assert {_shim_target(p) for p in SHIMS} == set(SCRIPTS.values())


@pytest.mark.parametrize("doc", ["README.md", "docs/usage.md"])
def test_every_console_script_is_documented(doc):
    text = (ROOT / doc).read_text("utf-8")
    missing = [s for s in SCRIPTS if not re.search(rf"{re.escape(s)}(?![\w-])", text)]
    assert not missing, f"add {missing} to {doc}"


def test_pd_common_gains_nothing():
    """pd_common is a deprecated re-export surface: put new helpers in pagerduty_ops."""
    exported = next(n for n in tree(ROOT / "pd_common.py").body
                    if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "__all__")
    assert set(ast.literal_eval(exported.value)) <= {
        "PD_API_BASE", "PD_API_HEADERS_ACCEPT", "REQUEST_TIMEOUT", "PDApiError",
        "build_headers", "expand_query_params", "fetch_all", "paginate", "paginate_cursor",
        "apply_name_affix_update", "_name_has_affix", "add_token_arguments",
        "get_pd_api_token", "get_pd_team_id", "make_api_request"}
    assert [n.name for n in tree(ROOT / "pd_common.py").body
            if isinstance(n, ast.FunctionDef)] == ["make_api_request"]


# ---------- write safety ----------

@pytest.mark.parametrize("name", COMMANDS)
def test_a_command_that_writes_says_so_and_asks_first(name):
    source = command_tree(name)
    if not any(is_write(c) for c in calls(source, "request")) and not calls(
            source, "patch_record"):
        return
    writers = [w for w in WRITERS if w[0] == name]
    assert writers, f"{name} sends writes but its RISK says it is read-only"
    if any(risk.write_switch != APPLY_FLAG for *_, risk in writers):
        assert calls(source, "confirm"), f"{name} writes without cli.confirm()"


@pytest.mark.parametrize("name,sub,parser,risk", WRITERS, ids=ids(WRITERS))
def test_every_writing_command_can_be_previewed_and_run_unattended(name, sub, parser, risk):
    assert {risk.write_switch, "-y", "--yes"} <= options(parser)


@pytest.mark.parametrize("name,sub,parser,risk", WRITERS, ids=ids(WRITERS))
def test_a_prune_that_writes_is_declared_irreversible(name, sub, parser, risk):
    if "--prune" in options(parser):
        assert "--prune" in risk.irreversible_flags


@pytest.mark.parametrize("name", COMMANDS)
def test_api_errors_are_never_swallowed(name):
    """A handler for PDApiError must be able to re-raise: 401 and 403 end the whole run."""
    for handler in (n for n in ast.walk(command_tree(name)) if isinstance(n, ast.ExceptHandler)):
        if handler.type is not None and "PDApiError" in ast.unparse(handler.type):
            assert any(isinstance(n, ast.Raise) for n in ast.walk(handler)), (
                f"{name}:{handler.lineno} hides auth errors: "
                "add `if e.is_auth_error: raise`")


# ---------- Early Access ----------

# Reads that predate the --early-access rule, and overrides, where --v3 is the opt-in.
EARLY_ACCESS_WITHOUT_FLAG = {"v3_schedules", "schedule_overrides"}


def _uses_early_access(name):
    source = command_tree(name)
    return ("V3_EARLY_ACCESS_HEADERS" in ast.unparse(source)
            or any(s.startswith("v3/") or s.upper() == "X-EARLY-ACCESS" for s in strings(source)))


def test_early_access_endpoints_need_the_early_access_flag():
    ungated = {name for name, _, parser, _ in PARSERS
               if _uses_early_access(name) and "--early-access" not in options(parser)}
    assert ungated == EARLY_ACCESS_WITHOUT_FLAG


# ---------- output and secrets ----------

@pytest.mark.parametrize("name", COMMANDS)
def test_diagnostics_go_to_stderr(name):
    for call in calls(command_tree(name), "print"):
        text = "".join(strings(call.args[0])[:1]) if call.args else ""
        if text.startswith(("Error", "[dry-run]", "Warning")):
            assert any(k.arg == "file" for k in call.keywords), (
                f"{name}:{call.lineno} prints a diagnostic to stdout, which is data only")


@pytest.mark.parametrize("name,sub,parser,risk", PARSERS, ids=ids(PARSERS))
def test_no_option_takes_a_secret(name, sub, parser, risk):
    secret = re.compile(r"token|secret|passw|api-?key|credential")
    found = {o for a in parser._actions for o in a.option_strings
             if a.nargs != 0 and secret.search(o)}
    assert found <= {"--token"}, "secrets come from the environment"  # --token: deprecated


# ---------- ServiceNow production ----------

@responses.activate
def test_no_combination_of_flags_gets_past_a_missing_rehearsal(tmp_path, monkeypatch):
    """Turns on every switch `pd-sn-sync apply` has, so a new bypass flag fails here."""
    from pagerduty_ops.commands import sn_sync
    from pagerduty_ops.plan import new_plan, write_plan
    from pagerduty_ops.servicenow import DEFAULT_FIELD_MAP

    for key, value in {"SN_PROD_INSTANCES": "dallastx", "SN_REHEARSAL_INSTANCES": "dallastx-test",
                       "SN_AUTH_METHOD": "basic", "SN_USER": "u", "SN_PASSWORD": "p"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    write_plan(new_plan("sn-sync", [{
        "op": "sn_set_field", "table": "sys_user_group", "key_field": "name", "key": "G",
        "sys_id": "0" * 32, "field": DEFAULT_FIELD_MAP["group_team"], "value": "PT1",
        "expected": "", "detail": ""}], generated_by="test"), "plan.json")
    apply = next(p for name, sub, p, _ in PARSERS if (name, sub) == ("sn_sync", "apply"))
    switches = [a.option_strings[-1] for a in apply._actions
                if a.nargs == 0 and a.dest not in ("help", "verbose", "quiet", "dry_run")]
    assert "--yes" in switches
    with pytest.raises(SystemExit) as exc:
        sn_sync.main(["apply", "plan.json", "--instance", "dallastx", *switches])
    assert exc.value.code == 2
    assert not responses.calls


# ---------- the UI is a thin layer (ADR 0001) ----------

def test_the_ui_service_imports_no_command_logic():
    allowed = {"pagerduty_ops.risk", "pagerduty_ops.console_scripts"}
    for path in (ROOT / "pagerduty_ops_ui").rglob("*.py"):
        for node in ast.walk(tree(path)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom)
                     and not node.level else [])
            engine = {n for n in names if n.split(".")[0] == "pagerduty_ops"}
            assert engine <= allowed, f"{path.name}:{node.lineno}: Runs are subprocesses"


# ---------- the text that is left ----------

CLAUDE_MD_MAX_BYTES = 2000


def test_claude_md_stays_small():
    """It is in every session's context. Prefer a check in this file to a new rule there."""
    assert len((ROOT / "CLAUDE.md").read_bytes().replace(b"\r\n", b"\n")) <= CLAUDE_MD_MAX_BYTES


def _docs():
    skipped = {"node_modules", ".git", "build", "dist"}
    return [p for p in ROOT.rglob("*.md")
            if not skipped & set(p.relative_to(ROOT).parts)]


def test_links_between_docs_resolve():
    broken = []
    for doc in _docs():
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", doc.read_text("utf-8")):
            if not re.match(r"[a-z]+:", link) and not (doc.parent / link).exists():
                broken.append(f"{doc.relative_to(ROOT)} -> {link}")
    assert not broken


def test_paths_named_in_claude_md_exist():
    named = re.findall(r"`([\w.-]+/[\w./-]*|[\w-]+\.(?:md|toml))`",
                       (ROOT / "CLAUDE.md").read_text("utf-8"))
    assert named
    assert not [n for n in named if not (ROOT / n).exists()]


# ---------- the guard hook ----------

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs Node")
@pytest.mark.parametrize("command,blocked", [
    ("pd-apply-tags tags.csv -y", True),
    ("python pd_apply_tags.py tags.csv --yes", True),
    ("python -m pagerduty_ops.commands.apply_tags tags.csv -vy", True),
    ("pd-apply-tags t.csv --dry-run && pd-apply-tags t.csv -y", True),
    ("(pd-reorg apply plan.json '--yes')", True),
    ("pd-apply-tags tags.csv --dry-run -y", False),
    ("pd-list-users -f csv", False),
    ("pip install -y something", False),
])
def test_the_guard_hook_blocks_live_writes(command, blocked):
    done = subprocess.run(
        [NODE, str(ROOT / ".claude" / "hooks" / "guard.mjs")],
        input=json.dumps({"tool_input": {"command": command}}),
        capture_output=True, text=True, timeout=30)
    assert done.returncode == (2 if blocked else 0), done.stderr
