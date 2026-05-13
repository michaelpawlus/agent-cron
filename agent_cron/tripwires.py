"""Quantitative pull-back conditions.

Evaluated against a workflow's recent manifest history. A tripped workflow
gets auto-disabled and the user is notified. Re-enabling requires
`agent-cron enable <workflow> --acknowledge-trip`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .config import Workflow
from .manifest import Manifest, read_manifests


@dataclass
class TripwireReport:
    tripped: bool
    reasons: list[str]
    silent_failures_30d: int
    runtime_anomalies_30d: int


def _parse_run_id(run_id: str) -> datetime | None:
    try:
        return datetime.strptime(run_id, "%Y-%m-%dT%H-%M-%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def evaluate(workflow: Workflow, now: datetime | None = None) -> TripwireReport:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=30)
    manifests = read_manifests(workflow)
    recent: list[Manifest] = []
    for m in manifests:
        t = _parse_run_id(m.run_id)
        if t is None or t >= cutoff:
            recent.append(m)

    silent = sum(1 for m in recent if m.silent_failure)
    runtime_threshold = 2 * workflow.expected_runtime_seconds
    anomalies = sum(
        1
        for m in recent
        if workflow.expected_runtime_seconds > 0 and m.duration_seconds > runtime_threshold
    )

    reasons: list[str] = []
    if silent >= workflow.tripwires.max_silent_failures_30d:
        reasons.append(
            f"{silent} silent failure(s) in 30d "
            f"(threshold {workflow.tripwires.max_silent_failures_30d})"
        )
    if anomalies >= workflow.tripwires.max_runtime_anomalies_30d:
        reasons.append(
            f"{anomalies} runtime anomaly/anomalies in 30d "
            f"(threshold {workflow.tripwires.max_runtime_anomalies_30d})"
        )

    return TripwireReport(
        tripped=bool(reasons),
        reasons=reasons,
        silent_failures_30d=silent,
        runtime_anomalies_30d=anomalies,
    )
