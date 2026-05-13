"""Failure-loud notifier: Windows toast via wsl-notify-send.

If notification itself fails, drop a NOTIFIER_BROKEN sentinel in the workflow log
dir so `agent-cron list` can surface it on the next manual touch.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .config import Workflow

NOTIFIER_BROKEN_SENTINEL = "NOTIFIER_BROKEN"


def _wsl_notify_send_path() -> str | None:
    return shutil.which("wsl-notify-send")


def notify_failure(workflow: Workflow, reason: str, run_id: str) -> bool:
    """Fire a desktop notification about a failed run.

    Returns True on success. On failure, writes a sentinel file so the next
    `agent-cron list` flags the notifier itself as broken.
    """
    title = f"agent-cron: {workflow.name} FAILED"
    body = (
        f"{reason}\n"
        f"run_id={run_id}\n"
        f"Inspect: agent-cron status {workflow.name}"
    )

    exe = _wsl_notify_send_path()
    if exe is None:
        _write_sentinel(workflow, f"wsl-notify-send not on PATH (run_id={run_id}): {reason}")
        return False

    try:
        result = subprocess.run(
            [exe, "--category", "agent-cron", title, body],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            _write_sentinel(
                workflow,
                f"wsl-notify-send exit {result.returncode} (run_id={run_id}): "
                f"{result.stderr.strip() or 'no stderr'}",
            )
            return False
    except (subprocess.TimeoutExpired, OSError) as e:
        _write_sentinel(workflow, f"wsl-notify-send raised {e!r} (run_id={run_id})")
        return False
    return True


def _write_sentinel(workflow: Workflow, message: str) -> Path:
    log_dir = workflow.log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / NOTIFIER_BROKEN_SENTINEL
    with path.open("a") as f:
        f.write(message + "\n")
    return path


def sentinel_path(workflow: Workflow) -> Path:
    return workflow.log_dir() / NOTIFIER_BROKEN_SENTINEL


def has_sentinel(workflow: Workflow) -> bool:
    return sentinel_path(workflow).exists()


def clear_sentinel(workflow: Workflow) -> None:
    p = sentinel_path(workflow)
    if p.exists():
        p.unlink()
