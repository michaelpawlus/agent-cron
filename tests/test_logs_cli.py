"""Integration tests for the `agent-cron logs` sub-app.

Hits the real CLI via subprocess (so we exercise the typer-duo wrapping and
the real workflow discovery). For the "no workflows configured" path we use
an in-process CliRunner with a monkeypatched workflows dir.
"""

import json
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_json(*args: str) -> tuple[int, dict]:
    result = subprocess.run(
        [sys.executable, "-m", "agent_cron.cli", *args, "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(result.stdout) if result.stdout.strip() else {}
    return result.returncode, payload


def _run_human(*args: str) -> tuple[int, str, str]:
    result = subprocess.run(
        [sys.executable, "-m", "agent_cron.cli", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout, result.stderr


def test_logs_tail_json_shape():
    code, payload = _run_json("logs", "tail", "--n", "5")
    assert code == 0, payload
    for key in ("schema_version", "generated_at", "query", "count", "manifests"):
        assert key in payload, f"missing {key}"
    assert payload["schema_version"] == 1
    assert payload["query"]["workflow"] is None
    assert payload["query"]["n"] == 5
    assert isinstance(payload["manifests"], list)
    assert payload["count"] == len(payload["manifests"])
    assert payload["count"] <= 5


def test_logs_failures_json_shape():
    code, payload = _run_json("logs", "failures", "--since", "30d")
    assert code == 0, payload
    assert payload["query"]["since"] == "30d"
    assert payload["query"]["include_silent"] is False
    assert isinstance(payload["manifests"], list)
    # Every entry must be a real failure (no silent).
    for m in payload["manifests"]:
        assert m["exit_code"] != 0


def test_logs_failures_include_silent_flag_propagates():
    code, payload = _run_json("logs", "failures", "--since", "30d", "--include-silent")
    assert code == 0, payload
    assert payload["query"]["include_silent"] is True


def test_logs_failures_invalid_since_exits_one():
    code, payload = _run_json("logs", "failures", "--since", "garbage")
    assert code == 1
    assert "error" in payload
    assert payload["code"] == 1


def test_logs_unknown_workflow_exits_one():
    code, payload = _run_json("logs", "tail", "--workflow", "does-not-exist")
    assert code == 1
    assert "error" in payload
    assert payload["code"] == 1


def test_logs_tail_human_mode_renders_table_or_empty_message():
    code, stdout, stderr = _run_human("logs", "tail", "--n", "5")
    assert code == 0
    # JSON stays off stdout in human mode.
    assert stdout == "", f"stdout polluted: {stdout!r}"
    assert stderr  # either the table header or 'no matching runs'


def test_logs_no_workflows_configured_exits_two(tmp_path, monkeypatch):
    """In-process: point discovery at an empty workflows dir."""
    from agent_cron import cli, config

    empty = tmp_path / "workflows"
    empty.mkdir()
    monkeypatch.setattr(config, "WORKFLOWS_DIR", empty)

    runner = CliRunner()
    result = runner.invoke(cli.app, ["logs", "tail", "--json"])
    assert result.exit_code == 2, result.output
    # JSON error payload is on stdout; result.output captures stdout in --json mode.
    payload = json.loads(result.output)
    assert payload["code"] == 2
