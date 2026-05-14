"""Per-run manifest: append-only history under logs/{workflow}/{run-id}.json."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Workflow


def new_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H-%M-%SZ")


@dataclass
class Manifest:
    workflow: str
    run_id: str
    phase: int
    started_at: str
    ended_at: str
    duration_seconds: float
    exit_code: int
    expected_output: str
    output_present: bool
    output_size_bytes: int
    trigger: str
    notes: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["silent_failure"] = self.silent_failure
        data["success"] = self.success
        return data

    @property
    def silent_failure(self) -> bool:
        """Exit 0 but expected output missing or too small."""
        return self.exit_code == 0 and not self.output_present

    @property
    def success(self) -> bool:
        return self.exit_code == 0 and self.output_present


def write_manifest(workflow: Workflow, manifest: Manifest) -> Path:
    log_dir = workflow.log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{manifest.run_id}.json"
    with path.open("w") as f:
        json.dump(asdict(manifest), f, indent=2)
    return path


def read_manifests(workflow: Workflow, limit: int | None = None) -> list[Manifest]:
    log_dir = workflow.log_dir()
    if not log_dir.exists():
        return []
    paths = sorted(log_dir.glob("*.json"), reverse=True)
    if limit is not None:
        paths = paths[:limit]
    out: list[Manifest] = []
    for p in paths:
        try:
            with p.open("r") as f:
                data = json.load(f)
            out.append(Manifest(**data))
        except (json.JSONDecodeError, TypeError, KeyError):
            continue
    return out


def build_manifest(
    workflow: Workflow,
    run_id: str,
    started_at: datetime,
    ended_at: datetime,
    exit_code: int,
    expected_output_path: Path,
    trigger: str,
    notes: str = "",
) -> Manifest:
    output_present = expected_output_path.exists()
    output_size = expected_output_path.stat().st_size if output_present else 0
    if (
        output_present
        and workflow.expected_output_min_bytes
        and output_size < workflow.expected_output_min_bytes
    ):
        output_present = False

    return Manifest(
        workflow=workflow.name,
        run_id=run_id,
        phase=workflow.phase,
        started_at=started_at.isoformat(),
        ended_at=ended_at.isoformat(),
        duration_seconds=(ended_at - started_at).total_seconds(),
        exit_code=exit_code,
        expected_output=str(expected_output_path),
        output_present=output_present,
        output_size_bytes=output_size,
        trigger=trigger,
        notes=notes,
    )
