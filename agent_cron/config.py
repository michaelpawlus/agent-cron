"""Workflow config: YAML schema, discovery, and path expansion."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / "workflows"
LOGS_DIR = REPO_ROOT / "logs"


@dataclass
class Tripwires:
    max_silent_failures_30d: int = 3
    max_runtime_anomalies_30d: int = 2
    on_trip: str = "disable_and_notify"


@dataclass
class Workflow:
    name: str
    description: str
    phase: int
    enabled: bool
    schedule: str | None
    working_dir: Path
    prompt_file: Path
    expected_output: str
    expected_output_min_bytes: int
    expected_runtime_seconds: int
    post_run: list[str] = field(default_factory=list)
    tripwires: Tripwires = field(default_factory=Tripwires)
    source_path: Path | None = None

    def expand_expected_output(self, today: date | None = None) -> Path:
        today = today or date.today()
        s = os.path.expandvars(self.expected_output)
        s = s.replace("{date}", today.isoformat())
        return Path(s).expanduser()

    def log_dir(self) -> Path:
        return LOGS_DIR / self.name


_ENV_VAR_RE = re.compile(r"\$\{([^}]+)\}")

_DURATION_RE = re.compile(r"^\s*(\d+)\s*([hdwm])\s*$")


def parse_duration(s: str) -> timedelta:
    """Parse '1h', '24h', '7d', '30d' (also 'm' minutes, 'w' weeks) into a timedelta.

    Raises ValueError on unrecognised input. Shared parser so future `--since` /
    `--until` flags across the CLI use the same syntax.
    """
    if not isinstance(s, str):
        raise ValueError(f"Invalid duration: {s!r}")
    m = _DURATION_RE.match(s)
    if not m:
        raise ValueError(
            f"Invalid duration: {s!r}. Expected forms like '1h', '24h', '7d', '30d'."
        )
    n = int(m.group(1))
    if n <= 0:
        raise ValueError(f"Duration must be positive: {s!r}")
    unit = m.group(2)
    if unit == "m":
        return timedelta(minutes=n)
    if unit == "h":
        return timedelta(hours=n)
    if unit == "d":
        return timedelta(days=n)
    if unit == "w":
        return timedelta(weeks=n)
    raise ValueError(f"Invalid duration: {s!r}")


def _expand_path(raw: str, base: Path | None = None) -> Path:
    expanded = os.path.expandvars(raw)
    p = Path(expanded).expanduser()
    if not p.is_absolute() and base is not None:
        p = base / p
    return p


def load_workflow(path: Path) -> Workflow:
    with path.open("r") as f:
        data = yaml.safe_load(f) or {}

    name = data["name"]
    working_dir = _expand_path(data["working_dir"])
    prompt_file = _expand_path(data["prompt_file"], base=working_dir)

    tw_raw = data.get("tripwires") or {}
    tripwires = Tripwires(
        max_silent_failures_30d=int(tw_raw.get("max_silent_failures_30d", 3)),
        max_runtime_anomalies_30d=int(tw_raw.get("max_runtime_anomalies_30d", 2)),
        on_trip=str(tw_raw.get("on_trip", "disable_and_notify")),
    )

    return Workflow(
        name=name,
        description=data.get("description", ""),
        phase=int(data.get("phase", 1)),
        enabled=bool(data.get("enabled", True)),
        schedule=data.get("schedule"),
        working_dir=working_dir,
        prompt_file=prompt_file,
        expected_output=data["expected_output"],
        expected_output_min_bytes=int(data.get("expected_output_min_bytes", 0)),
        expected_runtime_seconds=int(data.get("expected_runtime_seconds", 600)),
        post_run=list(data.get("post_run") or []),
        tripwires=tripwires,
        source_path=path,
    )


def discover_workflows(workflows_dir: Path | None = None) -> list[Workflow]:
    d = workflows_dir or WORKFLOWS_DIR
    if not d.exists():
        return []
    out: list[Workflow] = []
    for path in sorted(d.glob("*.yaml")):
        out.append(load_workflow(path))
    return out


def get_workflow(name: str, workflows_dir: Path | None = None) -> Workflow:
    for wf in discover_workflows(workflows_dir):
        if wf.name == name:
            return wf
    raise KeyError(f"Workflow not found: {name}")


def set_enabled(name: str, enabled: bool, workflows_dir: Path | None = None) -> Workflow:
    wf = get_workflow(name, workflows_dir)
    assert wf.source_path is not None
    with wf.source_path.open("r") as f:
        data = yaml.safe_load(f) or {}
    data["enabled"] = enabled
    with wf.source_path.open("w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    return load_workflow(wf.source_path)


def set_phase(name: str, phase: int, workflows_dir: Path | None = None) -> Workflow:
    wf = get_workflow(name, workflows_dir)
    assert wf.source_path is not None
    with wf.source_path.open("r") as f:
        data = yaml.safe_load(f) or {}
    data["phase"] = phase
    with wf.source_path.open("w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    return load_workflow(wf.source_path)
