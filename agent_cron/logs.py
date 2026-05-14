"""Read-only views over per-run manifests.

Pure functions only — `cli.py` is the only module that resolves workflows from
disk. Tests construct `Manifest` instances directly and exercise these helpers
without needing a fixture log directory.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from .manifest import Manifest


def parse_started_at(m: Manifest) -> datetime | None:
    """Best-effort parse of a manifest's ISO-8601 `started_at` to a tz-aware datetime.

    Returns None if the value is unparseable so callers can decide whether to
    drop or keep the manifest.
    """
    try:
        dt = datetime.fromisoformat(m.started_at)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def filter_since(
    manifests: Iterable[Manifest],
    cutoff: datetime,
) -> list[Manifest]:
    """Keep manifests whose `started_at` is at or after `cutoff`.

    Manifests with an unparseable `started_at` are dropped.
    """
    out: list[Manifest] = []
    for m in manifests:
        t = parse_started_at(m)
        if t is None:
            continue
        if t >= cutoff:
            out.append(m)
    return out


def filter_failures(
    manifests: Iterable[Manifest],
    include_silent: bool = False,
) -> list[Manifest]:
    """Keep only failed runs.

    A failure is `exit_code != 0`. With `include_silent=True`, also keep
    `silent_failure` runs (exit 0 but expected output missing/too small).
    """
    out: list[Manifest] = []
    for m in manifests:
        if m.exit_code != 0:
            out.append(m)
            continue
        if include_silent and m.silent_failure:
            out.append(m)
    return out


def sort_newest_first(manifests: Iterable[Manifest]) -> list[Manifest]:
    """Stable sort manifests by `started_at` descending. Unparseable entries last."""
    items = list(manifests)
    items.sort(
        key=lambda m: (parse_started_at(m) or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )
    return items


def format_manifest_row(m: Manifest) -> str:
    """One-line tabular row for human output."""
    if m.success:
        status = "ok"
    elif m.silent_failure:
        status = "silent"
    else:
        status = "fail"
    return (
        f"{m.workflow:<20} "
        f"{m.run_id:<22} "
        f"{m.exit_code:<5} "
        f"{m.duration_seconds:<7.0f} "
        f"{m.output_size_bytes:<10} "
        f"{status}"
    )


TABLE_HEADER = (
    f"{'WORKFLOW':<20} "
    f"{'RUN_ID':<22} "
    f"{'EXIT':<5} "
    f"{'DUR(s)':<7} "
    f"{'OUT(B)':<10} "
    "STATUS"
)
