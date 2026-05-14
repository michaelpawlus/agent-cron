"""agent-cron CLI — built on typer-duo for dual-output (JSON to stdout, human to stderr).

DuoApp injects `--json` on every command. Commands return JSON-serializable values;
typer-duo serializes them to stdout in JSON mode, or auto-formats them to stderr
otherwise. Where the human output diverges from the auto-format (tables with flags,
multi-section status reports), this module defines `format_<func_name>` hooks.
"""

import json
import sys
from datetime import datetime, timezone
from statistics import mean
from typing import Any

import typer
from typer_duo import DuoApp, DuoError, duo_print, is_json_mode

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

app = DuoApp(
    name="agent-cron",
    help="Scheduled headless Claude Code workflows.",
    no_args_is_help=True,
    add_completion=False,
)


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


def _emit_result_and_exit(payload: dict, code: int, human: str) -> None:
    """Emit a structured result payload + exit nonzero.

    DuoError is for simple errors (`{"error": ..., "code": ...}`); this helper is
    for richer failure payloads we want to preserve verbatim in both output modes.
    """
    if is_json_mode():
        json.dump(payload, sys.stdout, default=str)
        sys.stdout.write("\n")
    else:
        duo_print(human)
    raise SystemExit(code)


def _get_workflow_or_raise(name: str) -> Workflow:
    try:
        return get_workflow(name)
    except KeyError as e:
        raise DuoError(str(e), code=2)


@app.command("list")
def cmd_list() -> dict:
    """List registered workflows."""
    workflows = discover_workflows()
    return {"workflows": [_workflow_summary(wf) for wf in workflows]}


def format_cmd_list(result: dict) -> str:
    rows = result["workflows"]
    if not rows:
        return "No workflows registered. Add YAML files to workflows/."
    lines = [
        f"{'NAME':<20} {'PHASE':<6} {'ENABLED':<8} {'LAST':<16} {'SCHEDULE':<14}"
    ]
    for r in rows:
        flags = []
        if r["tripped"]:
            flags.append("TRIPPED")
        if r["notifier_broken"]:
            flags.append("NOTIFIER_BROKEN")
        suffix = f"  [{', '.join(flags)}]" if flags else ""
        lines.append(
            f"{r['name']:<20} "
            f"{r['phase']:<6} "
            f"{str(r['enabled']):<8} "
            f"{r['last_result']:<16} "
            f"{(r['schedule'] or '-'):<14}"
            f"{suffix}"
        )
    return "\n".join(lines)


@app.command("run")
def cmd_run(
    workflow: str = typer.Argument(..., help="Workflow name."),
    trigger: str = typer.Option("manual", "--trigger", help="Trigger label written to the manifest."),
) -> dict:
    """Run a workflow once, foreground. The manual trust-ladder path."""
    wf = _get_workflow_or_raise(workflow)

    if not wf.enabled:
        duo_print(f"NOTE: {wf.name} is disabled in its YAML, but running anyway (manual override).")

    run_id = new_run_id()
    duo_print(f"agent-cron run {wf.name} (run_id={run_id})")
    duo_print(f"  cwd:    {wf.working_dir}")
    duo_print(f"  prompt: {wf.prompt_file}")

    try:
        result = run_workflow(wf, run_id)
    except FileNotFoundError as e:
        notifier.notify_failure(wf, f"Runner error: {e}", run_id)
        raise DuoError(str(e), code=1, details={"run_id": run_id})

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
        _emit_result_and_exit(payload, 1, f"FAIL: {reason}\n  log: {result.log_path}")

    if wf.post_run:
        run_post_run_hooks(wf.post_run)

    return {
        "run_id": run_id,
        "status": "ok",
        "manifest": manifest.to_dict(),
        "manifest_path": str(manifest_path),
        "log_path": str(result.log_path),
        "expected_output": str(expected),
    }


def format_cmd_run(result: dict) -> str:
    m = result["manifest"]
    return (
        f"OK ({m['duration_seconds']:.0f}s, {m['output_size_bytes']} bytes)\n"
        f"  output: {result['expected_output']}\n"
        f"  log:    {result['log_path']}"
    )


@app.command("status")
def cmd_status(
    workflow: str = typer.Argument(..., help="Workflow name."),
    limit: int = typer.Option(10, "--limit", help="Recent runs to show."),
) -> dict:
    """Show recent run history, runtime trend, and tripwire state."""
    wf = _get_workflow_or_raise(workflow)

    history = read_manifests(wf, limit=limit)
    report = tripwires.evaluate(wf)
    runtimes = [m.duration_seconds for m in history]
    runtime_avg = mean(runtimes) if runtimes else None

    return {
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


def format_cmd_status(result: dict) -> str:
    wf = result["workflow"]
    tw = result["tripwire"]
    history = result["history"]
    runtime_avg = result["runtime_avg_seconds"]

    lines = [
        f"workflow:  {wf['name']}",
        f"phase:     {wf['phase']}  enabled: {wf['enabled']}  schedule: {wf['schedule']}",
        f"tripped:   {tw['tripped']} {('— ' + '; '.join(tw['reasons'])) if tw['tripped'] else ''}",
    ]
    if runtime_avg is not None:
        lines.append(
            f"avg runtime ({len(history)} runs): {runtime_avg:.0f}s "
            f"(expected {tw['expected_runtime_seconds']}s)"
        )
    lines.append("")
    lines.append(f"{'RUN_ID':<22} {'EXIT':<5} {'DUR(s)':<7} {'OUT(B)':<10} {'STATUS'}")
    for m in history:
        status = "ok" if m["success"] else ("silent" if m["silent_failure"] else "fail")
        lines.append(
            f"{m['run_id']:<22} {m['exit_code']:<5} {m['duration_seconds']:<7.0f} "
            f"{m['output_size_bytes']:<10} {status}"
        )
    return "\n".join(lines)


@app.command("enable")
def cmd_enable(
    workflow: str = typer.Argument(...),
    acknowledge_trip: bool = typer.Option(
        False, "--acknowledge-trip", help="Required if the notifier sentinel is present."
    ),
) -> dict:
    """Enable a workflow."""
    wf = _get_workflow_or_raise(workflow)

    if notifier.has_sentinel(wf) and not acknowledge_trip:
        raise DuoError(
            f"NOTIFIER_BROKEN sentinel present for {wf.name}. "
            "Re-run with --acknowledge-trip after fixing notifications.",
            code=1,
        )

    if acknowledge_trip:
        notifier.clear_sentinel(wf)
    wf2 = set_enabled(wf.name, True)
    return {"name": wf2.name, "enabled": wf2.enabled}


def format_cmd_enable(result: dict) -> str:
    return f"enabled: {result['name']}"


@app.command("disable")
def cmd_disable(workflow: str = typer.Argument(...)) -> dict:
    """Disable a workflow."""
    wf = _get_workflow_or_raise(workflow)
    wf2 = set_enabled(wf.name, False)
    return {"name": wf2.name, "enabled": wf2.enabled}


def format_cmd_disable(result: dict) -> str:
    return f"disabled: {result['name']}"


@app.command("promote")
def cmd_promote(
    workflow: str = typer.Argument(...),
    phase: int = typer.Option(..., "--phase", help="Target phase (1-4)."),
    yes: bool = typer.Option(False, "-y", "--yes", help="Skip confirmation."),
) -> dict:
    """Move a workflow up the trust ladder."""
    if phase < 1 or phase > 4:
        raise DuoError("phase must be 1-4", code=2)
    wf = _get_workflow_or_raise(workflow)

    if not yes and not is_json_mode():
        confirm = input(f"Promote {wf.name} from phase {wf.phase} to phase {phase}? [y/N] ")
        if confirm.strip().lower() != "y":
            duo_print("aborted")
            raise SystemExit(1)

    wf2 = set_phase(wf.name, phase)
    return {"name": wf2.name, "phase": wf2.phase}


def format_cmd_promote(result: dict) -> str:
    return f"promoted {result['name']} to phase {result['phase']}"


@app.command("dispatch")
def cmd_dispatch() -> dict:
    """Entry point invoked by the OS scheduler. Runs due workflows."""
    outcomes = dispatcher.dispatch()
    return {
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
        "outcomes": [
            {"workflow": o.workflow, "status": o.status, "detail": o.detail, "run_id": o.run_id}
            for o in outcomes
        ],
    }


def format_cmd_dispatch(result: dict) -> str:
    outcomes = result["outcomes"]
    if not outcomes:
        return "no workflows due"
    return "\n".join(f"{o['workflow']}: {o['status']}  {o['detail']}" for o in outcomes)


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
