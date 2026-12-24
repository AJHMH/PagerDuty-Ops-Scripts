"""Shared fixtures. Run from the repo root: python -m pytest"""

import argparse
import logging
from urllib.parse import urlsplit

import pytest
import requests

from pagerduty_ops.api import reset_session


@pytest.fixture(autouse=True)
def _fresh_session():
    """Each test gets a fresh requests.Session (responses patches per-test)."""
    reset_session()
    yield
    reset_session()


@pytest.fixture(autouse=True)
def _quiet_logs():
    """Keep pd_ops logging configured but quiet during tests."""
    logger = logging.getLogger("pd_ops")
    if not any(isinstance(h, logging.NullHandler) for h in logger.handlers):
        logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    yield


@pytest.fixture
def token():
    return "test-token-not-real"


_WRITE_HOSTS = (".pagerduty.com", ".service-now.com")


@pytest.fixture(autouse=True)
def _dry_runs_never_write(monkeypatch):
    """Fail any test in which a command parsed as a dry run then sends a write.

    A dry run is `--dry-run`, or a diff-first command without `--apply`. This holds for every
    command, new ones included, without each test having to assert it.
    """
    state = {"dry_run": False}
    parse_args, send = argparse.ArgumentParser.parse_args, requests.Session.request

    def parsed(self, *args, **kwargs):
        ns = parse_args(self, *args, **kwargs)
        state["dry_run"] = (bool(ns.dry_run) if hasattr(ns, "dry_run")
                            else getattr(ns, "apply", None) is False)
        return ns

    def guarded(self, method, url, *args, **kwargs):
        parts = urlsplit(url)
        is_write = (method.upper() not in ("GET", "HEAD")
                    and f".{parts.hostname}".endswith(_WRITE_HOSTS)
                    and parts.path != "/oauth_token.do")
        assert not (state["dry_run"] and is_write), f"a dry run sent {method} {url}"
        return send(self, method, url, *args, **kwargs)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    monkeypatch.setattr(requests.Session, "request", guarded)
