"""Headless `claude -p` wrapper.

Pipes the prompt via stdin (sidesteps the `--add-dir` variadic gotcha noted in
the spec, 2026-05-11). Captures full stdout/stderr to a per-run log file and
returns a structured result the manifest writer consumes.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Workflow


@dataclass
class RunResult:
    run_id: str
    started_at: datetime
    ended_at: datetime
    exit_code: int
    log_path: Path


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_claude() -> str:
    exe = shutil.which("claude")
    if exe is None:
        raise FileNotFoundError(
            "claude CLI not found on PATH. Install Claude Code: https://claude.com/claude-code"
        )
    return exe


def run_workflow(
    workflow: Workflow,
    run_id: str,
    extra_args: list[str] | None = None,
) -> RunResult:
    """Execute a workflow headlessly and return timing/exit info.

    The full prompt is piped on stdin. stdout+stderr are tee'd to
    logs/{workflow}/{run_id}.log. The caller (CLI/dispatcher) builds the
    manifest from this result.
    """
    if not workflow.prompt_file.exists():
        raise FileNotFoundError(f"Prompt file not found: {workflow.prompt_file}")
    if not workflow.working_dir.exists():
        raise FileNotFoundError(f"Working dir not found: {workflow.working_dir}")

    log_dir = workflow.log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{run_id}.log"

    prompt_text = workflow.prompt_file.read_text()

    claude = _resolve_claude()
    cmd = [
        claude,
        "-p",
        "--permission-mode",
        "bypassPermissions",
    ]
    if extra_args:
        cmd.extend(extra_args)

    started_at = _now_utc()
    with log_path.open("w") as log_file:
        log_file.write(f"# agent-cron run\n")
        log_file.write(f"# workflow: {workflow.name}\n")
        log_file.write(f"# run_id:   {run_id}\n")
        log_file.write(f"# cwd:      {workflow.working_dir}\n")
        log_file.write(f"# cmd:      {' '.join(cmd)}\n")
        log_file.write(f"# started:  {started_at.isoformat()}\n")
        log_file.write("# --- prompt (piped to stdin) ---\n")
        log_file.write(prompt_text)
        log_file.write("\n# --- claude stdout/stderr ---\n")
        log_file.flush()

        proc = subprocess.run(
            cmd,
            cwd=str(workflow.working_dir),
            input=prompt_text,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )

    ended_at = _now_utc()

    with log_path.open("a") as log_file:
        log_file.write(f"\n# ended:    {ended_at.isoformat()}\n")
        log_file.write(f"# exit:     {proc.returncode}\n")

    return RunResult(
        run_id=run_id,
        started_at=started_at,
        ended_at=ended_at,
        exit_code=proc.returncode,
        log_path=log_path,
    )


def run_post_run_hooks(commands: list[str]) -> list[tuple[str, int]]:
    """Execute optional post_run shell commands. Returns (cmd, exit_code) pairs."""
    results: list[tuple[str, int]] = []
    for raw in commands:
        try:
            proc = subprocess.run(raw, shell=True, check=False, timeout=60)
            results.append((raw, proc.returncode))
        except subprocess.TimeoutExpired:
            results.append((raw, 124))
    return results
