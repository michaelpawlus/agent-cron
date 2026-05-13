"""Scheduler entry point. Called by Windows Task Scheduler (or cron, or systemd).

Iterates enabled, Phase-3+ workflows whose cron schedule matches "now" and
runs them. Evaluates tripwires before running — trip-fired workflows are
skipped and the user is notified.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import notifier, tripwires
from .config import Workflow, discover_workflows, set_enabled
from .manifest import build_manifest, new_run_id, write_manifest
from .runner import run_post_run_hooks, run_workflow


@dataclass
class DispatchOutcome:
    workflow: str
    status: str  # "ran" | "skipped" | "tripped"
    detail: str = ""
    run_id: str | None = None


def _parse_cron_field(field: str, lo: int, hi: int) -> set[int]:
    """Parse one cron field. Supports *, comma lists, ranges, and */N steps."""
    out: set[int] = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            base, step_s = part.split("/", 1)
            step = int(step_s)
        else:
            base = part
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = end = int(base)
        for v in range(start, end + 1, step):
            if lo <= v <= hi:
                out.add(v)
    return out


def cron_matches(expr: str, when: datetime) -> bool:
    """Tiny 5-field cron matcher (minute hour dom month dow). Sunday = 0."""
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"Invalid cron expression: {expr!r}")
    minute, hour, dom, month, dow = fields
    return (
        when.minute in _parse_cron_field(minute, 0, 59)
        and when.hour in _parse_cron_field(hour, 0, 23)
        and when.day in _parse_cron_field(dom, 1, 31)
        and when.month in _parse_cron_field(month, 1, 12)
        and (when.weekday() + 1) % 7 in _parse_cron_field(dow, 0, 6)
    )


def _due(workflow: Workflow, when: datetime) -> bool:
    if workflow.schedule is None or not workflow.enabled or workflow.phase < 3:
        return False
    try:
        return cron_matches(workflow.schedule, when)
    except ValueError:
        return False


def dispatch(when: datetime | None = None) -> list[DispatchOutcome]:
    when = when or datetime.now().astimezone()
    outcomes: list[DispatchOutcome] = []
    for wf in discover_workflows():
        if not _due(wf, when):
            continue

        report = tripwires.evaluate(wf)
        if report.tripped:
            set_enabled(wf.name, False)
            reason = "; ".join(report.reasons)
            notifier.notify_failure(wf, f"Tripwire fired, auto-disabled: {reason}", "tripwire")
            outcomes.append(DispatchOutcome(wf.name, "tripped", reason))
            continue

        run_id = new_run_id()
        try:
            result = run_workflow(wf, run_id)
        except FileNotFoundError as e:
            notifier.notify_failure(wf, f"Runner error: {e}", run_id)
            outcomes.append(DispatchOutcome(wf.name, "skipped", str(e), run_id))
            continue

        expected = wf.expand_expected_output()
        m = build_manifest(
            wf,
            run_id,
            result.started_at,
            result.ended_at,
            result.exit_code,
            expected,
            trigger="scheduled",
        )
        write_manifest(wf, m)

        if not m.success:
            reason = (
                f"exit {m.exit_code}"
                if m.exit_code != 0
                else f"output missing or below min_bytes ({m.output_size_bytes} bytes)"
            )
            notifier.notify_failure(wf, reason, run_id)
            outcomes.append(DispatchOutcome(wf.name, "ran", f"FAIL: {reason}", run_id))
        else:
            if wf.post_run:
                run_post_run_hooks(wf.post_run)
            outcomes.append(DispatchOutcome(wf.name, "ran", "ok", run_id))

    return outcomes
