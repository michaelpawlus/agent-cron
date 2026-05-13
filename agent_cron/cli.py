"""agent-cron Typer CLI.

Per the global Agent-Friendly Interface Standards convention, every command
supports --json. JSON goes to stdout, human-readable output to stderr.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any

import typer

from . import dispatcher, notifier, tripwires
from .config import (
    Workflow,
    discover_workflows,
    get_workflow,
    set_enabled,
    set_phase,
)
from .manifest import build_manifest, new_run_id, read_manifests, write_manifest
from .runner import run_post_run_hooks, run_workflow

app = typer.Typer(
    name="agent-cron",
    help="Scheduled headless Claude Code workflows.",
    no_args_is_help=True,
    add_completion=False,
)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _emit(payload: Any, json_out: bool, human: str | None = None) -> None:
    if json_out:
        json.dump(payload, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    elif human is not None:
        print(human, file=sys.stderr)


def _workflow_summary(wf: Workflow) -> dict:
    history = read_manifests(wf, limit=1)
    last = history[0] if history else None
    report = tripwires.evaluate(wf)
    return {
        "name": wf.name,
        "phase": wf.phase,
        "enabled": wf.enabled,
        "schedule": wf.schedule,
        "description": wf.description,
        "last_run_id": last.run_id if last else None,
        "last_result": (
            "ok"
            if last and last.success
            else ("silent_failure" if last and last.silent_failure else
                  ("fail" if last else "never_run"))
        ),
        "tripped": report.tripped,
        "tripwire_reasons": report.reasons,
        "notifier_broken": notifier.has_sentinel(wf),
    }


@app.command("list")
def cmd_list(
    json_output: bool = typer.Option(False, "--json", help="Emit JSON to stdout."),
) -> None:
    """List registered workflows."""
    workflows = discover_workflows()
    rows = [_workflow_summary(wf) for wf in workflows]

    if json_output:
        _emit({"workflows": rows}, json_out=True)
        return

    if not rows:
        _err("No workflows registered. Add YAML files to workflows/.")
        return

    _err(f"{'NAME':<20} {'PHASE':<6} {'ENABLED':<8} {'LAST':<16} {'SCHEDULE':<14}")
    for r in rows:
        flags = []
        if r["tripped"]:
            flags.append("TRIPPED")
        if r["notifier_broken"]:
            flags.append("NOTIFIER_BROKEN")
        suffix = f"  [{', '.join(flags)}]" if flags else ""
        _err(
            f"{r['name']:<20} "
            f"{r['phase']:<6} "
            f"{str(r['enabled']):<8} "
            f"{r['last_result']:<16} "
            f"{(r['schedule'] or '-'):<14}"
            f"{suffix}"
        )


@app.command("run")
def cmd_run(
    workflow: str = typer.Argument(..., help="Workflow name."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON to stdout."),
    trigger: str = typer.Option("manual", "--trigger", help="Trigger label written to the manifest."),
) -> None:
    """Run a workflow once, foreground. The manual trust-ladder path."""
    try:
        wf = get_workflow(workflow)
    except KeyError as e:
        _emit({"error": str(e), "code": 2}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=2)

    if not wf.enabled:
        _err(f"NOTE: {wf.name} is disabled in its YAML, but running anyway (manual override).")

    run_id = new_run_id()
    _err(f"agent-cron run {wf.name} (run_id={run_id})")
    _err(f"  cwd:    {wf.working_dir}")
    _err(f"  prompt: {wf.prompt_file}")

    try:
        result = run_workflow(wf, run_id)
    except FileNotFoundError as e:
        notifier.notify_failure(wf, f"Runner error: {e}", run_id)
        _emit({"error": str(e), "code": 1, "run_id": run_id}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=1)

    expected = wf.expand_expected_output()
    manifest = build_manifest(
        wf,
        run_id,
        result.started_at,
        result.ended_at,
        result.exit_code,
        expected,
        trigger=trigger,
    )
    manifest_path = write_manifest(wf, manifest)

    if not manifest.success:
        reason = (
            f"exit {manifest.exit_code}"
            if manifest.exit_code != 0
            else f"output missing or below min_bytes ({manifest.output_size_bytes} bytes)"
        )
        notifier.notify_failure(wf, reason, run_id)
        payload = {
            "run_id": run_id,
            "status": "fail",
            "reason": reason,
            "manifest": manifest.to_dict(),
            "manifest_path": str(manifest_path),
            "log_path": str(result.log_path),
        }
        _emit(payload, json_out=json_output, human=f"FAIL: {reason}\n  log: {result.log_path}")
        raise typer.Exit(code=1)

    if wf.post_run:
        run_post_run_hooks(wf.post_run)

    payload = {
        "run_id": run_id,
        "status": "ok",
        "manifest": manifest.to_dict(),
        "manifest_path": str(manifest_path),
        "log_path": str(result.log_path),
    }
    human = (
        f"OK ({manifest.duration_seconds:.0f}s, {manifest.output_size_bytes} bytes)\n"
        f"  output: {expected}\n"
        f"  log:    {result.log_path}"
    )
    _emit(payload, json_out=json_output, human=human)


@app.command("status")
def cmd_status(
    workflow: str = typer.Argument(..., help="Workflow name."),
    limit: int = typer.Option(10, "--limit", help="Recent runs to show."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON to stdout."),
) -> None:
    """Show recent run history, runtime trend, and tripwire state."""
    try:
        wf = get_workflow(workflow)
    except KeyError as e:
        _emit({"error": str(e), "code": 2}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=2)

    history = read_manifests(wf, limit=limit)
    report = tripwires.evaluate(wf)
    runtimes = [m.duration_seconds for m in history]
    runtime_avg = mean(runtimes) if runtimes else None

    payload = {
        "workflow": _workflow_summary(wf),
        "tripwire": {
            "tripped": report.tripped,
            "reasons": report.reasons,
            "silent_failures_30d": report.silent_failures_30d,
            "runtime_anomalies_30d": report.runtime_anomalies_30d,
            "expected_runtime_seconds": wf.expected_runtime_seconds,
        },
        "runtime_avg_seconds": runtime_avg,
        "history": [m.to_dict() for m in history],
    }

    if json_output:
        _emit(payload, json_out=True)
        return

    _err(f"workflow:  {wf.name}")
    _err(f"phase:     {wf.phase}  enabled: {wf.enabled}  schedule: {wf.schedule}")
    _err(f"tripped:   {report.tripped} {('— ' + '; '.join(report.reasons)) if report.tripped else ''}")
    if runtime_avg is not None:
        _err(f"avg runtime ({len(runtimes)} runs): {runtime_avg:.0f}s "
             f"(expected {wf.expected_runtime_seconds}s)")
    _err("")
    _err(f"{'RUN_ID':<22} {'EXIT':<5} {'DUR(s)':<7} {'OUT(B)':<10} {'STATUS'}")
    for m in history:
        status = "ok" if m.success else ("silent" if m.silent_failure else "fail")
        _err(f"{m.run_id:<22} {m.exit_code:<5} {m.duration_seconds:<7.0f} "
             f"{m.output_size_bytes:<10} {status}")


@app.command("enable")
def cmd_enable(
    workflow: str = typer.Argument(...),
    acknowledge_trip: bool = typer.Option(
        False, "--acknowledge-trip", help="Required if the notifier sentinel is present."
    ),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Enable a workflow."""
    try:
        wf = get_workflow(workflow)
    except KeyError as e:
        _emit({"error": str(e), "code": 2}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=2)

    if notifier.has_sentinel(wf) and not acknowledge_trip:
        msg = (
            f"NOTIFIER_BROKEN sentinel present for {wf.name}. "
            "Re-run with --acknowledge-trip after fixing notifications."
        )
        _emit({"error": msg, "code": 1}, json_out=json_output, human=f"ERROR: {msg}")
        raise typer.Exit(code=1)

    if acknowledge_trip:
        notifier.clear_sentinel(wf)
    wf2 = set_enabled(wf.name, True)
    _emit({"name": wf2.name, "enabled": wf2.enabled}, json_out=json_output,
          human=f"enabled: {wf2.name}")


@app.command("disable")
def cmd_disable(
    workflow: str = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Disable a workflow."""
    try:
        wf = get_workflow(workflow)
    except KeyError as e:
        _emit({"error": str(e), "code": 2}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=2)
    wf2 = set_enabled(wf.name, False)
    _emit({"name": wf2.name, "enabled": wf2.enabled}, json_out=json_output,
          human=f"disabled: {wf2.name}")


@app.command("promote")
def cmd_promote(
    workflow: str = typer.Argument(...),
    phase: int = typer.Option(..., "--phase", help="Target phase (1-4)."),
    yes: bool = typer.Option(False, "-y", "--yes", help="Skip confirmation."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Move a workflow up the trust ladder."""
    if phase < 1 or phase > 4:
        _emit({"error": "phase must be 1-4", "code": 2}, json_out=json_output,
              human="ERROR: phase must be 1-4")
        raise typer.Exit(code=2)
    try:
        wf = get_workflow(workflow)
    except KeyError as e:
        _emit({"error": str(e), "code": 2}, json_out=json_output, human=f"ERROR: {e}")
        raise typer.Exit(code=2)

    if not yes and not json_output:
        confirm = input(f"Promote {wf.name} from phase {wf.phase} to phase {phase}? [y/N] ")
        if confirm.strip().lower() != "y":
            _err("aborted")
            raise typer.Exit(code=1)

    wf2 = set_phase(wf.name, phase)
    _emit({"name": wf2.name, "phase": wf2.phase}, json_out=json_output,
          human=f"promoted {wf2.name} to phase {wf2.phase}")


@app.command("dispatch")
def cmd_dispatch(
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Entry point invoked by the OS scheduler. Runs due workflows."""
    outcomes = dispatcher.dispatch()
    payload = {
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
        "outcomes": [
            {"workflow": o.workflow, "status": o.status, "detail": o.detail, "run_id": o.run_id}
            for o in outcomes
        ],
    }
    if json_output:
        _emit(payload, json_out=True)
        return
    if not outcomes:
        _err("no workflows due")
        return
    for o in outcomes:
        _err(f"{o.workflow}: {o.status}  {o.detail}")


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
