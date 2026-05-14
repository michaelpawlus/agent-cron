"""Integration test: every read-only subcommand produces parseable JSON on stdout.

This is the canonical validation that the typer-duo migration delivers what the
spec calls "agent-friendliness" — `json.loads()` succeeds on the first run for
every command that has output.
"""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_json(*args: str) -> dict:
    """Invoke agent-cron with --json and return parsed stdout."""
    result = subprocess.run(
        [sys.executable, "-m", "agent_cron.cli", *args, "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1, 2), (
        f"unexpected exit {result.returncode}: stderr={result.stderr}"
    )
    return json.loads(result.stdout)


def test_list_emits_parseable_json():
    payload = _run_json("list")
    assert "workflows" in payload
    assert isinstance(payload["workflows"], list)


def test_dispatch_emits_parseable_json():
    payload = _run_json("dispatch")
    assert "dispatched_at" in payload
    assert "outcomes" in payload
    assert isinstance(payload["outcomes"], list)


def test_status_for_known_workflow_emits_parseable_json():
    """Find the first registered workflow and ask for its status."""
    workflows = _run_json("list")["workflows"]
    if not workflows:
        return  # no workflows registered — nothing to assert
    name = workflows[0]["name"]
    payload = _run_json("status", name)
    assert payload["workflow"]["name"] == name
    assert "tripwire" in payload
    assert "history" in payload


def test_missing_workflow_emits_parseable_error_json():
    """DuoError path: stdout is still valid JSON with the structured error shape."""
    result = subprocess.run(
        [sys.executable, "-m", "agent_cron.cli", "status", "does-not-exist", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert "error" in payload
    assert payload["code"] == 2


def test_human_mode_keeps_stdout_empty():
    """Without --json, human output goes to stderr; stdout must stay empty."""
    result = subprocess.run(
        [sys.executable, "-m", "agent_cron.cli", "list"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == "", f"human mode polluted stdout: {result.stdout!r}"
    assert result.stderr  # something landed on stderr
