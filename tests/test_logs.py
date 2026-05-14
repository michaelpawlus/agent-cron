"""Unit tests for agent_cron/logs.py — pure-function filter/format helpers.

These tests construct `Manifest` instances directly so they don't need a
fixture log directory.
"""

from datetime import datetime, timedelta, timezone

from agent_cron.config import parse_duration
from agent_cron.logs import (
    filter_failures,
    filter_since,
    format_manifest_row,
    parse_started_at,
    sort_newest_first,
)
from agent_cron.manifest import Manifest


def _mk(
    workflow: str = "wf",
    run_id: str = "2026-05-14T03-00-00Z",
    exit_code: int = 0,
    output_present: bool = True,
    output_size: int = 1000,
    started_at: str = "2026-05-14T03:00:00+00:00",
    ended_at: str = "2026-05-14T03:05:00+00:00",
    duration: float = 300.0,
) -> Manifest:
    return Manifest(
        workflow=workflow,
        run_id=run_id,
        phase=1,
        started_at=started_at,
        ended_at=ended_at,
        duration_seconds=duration,
        exit_code=exit_code,
        expected_output="/tmp/out.md",
        output_present=output_present,
        output_size_bytes=output_size,
        trigger="manual",
    )


def test_filter_failures_only_nonzero_by_default():
    ok = _mk(run_id="ok-1", exit_code=0, output_present=True)
    fail = _mk(run_id="fail-1", exit_code=1, output_present=False, output_size=0)
    silent = _mk(run_id="silent-1", exit_code=0, output_present=False, output_size=0)

    result = filter_failures([ok, fail, silent])
    assert [m.run_id for m in result] == ["fail-1"]


def test_filter_failures_include_silent():
    ok = _mk(run_id="ok-1", exit_code=0, output_present=True)
    fail = _mk(run_id="fail-1", exit_code=1, output_present=False, output_size=0)
    silent = _mk(run_id="silent-1", exit_code=0, output_present=False, output_size=0)

    result = filter_failures([ok, fail, silent], include_silent=True)
    assert sorted(m.run_id for m in result) == ["fail-1", "silent-1"]


def test_silent_failure_property_surfaces_via_to_dict():
    silent = _mk(exit_code=0, output_present=False, output_size=0)
    d = silent.to_dict()
    assert d["silent_failure"] is True
    assert d["success"] is False


def test_filter_since_boundary():
    now = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    cutoff = now - timedelta(days=7)

    inside = _mk(run_id="inside", started_at=(cutoff + timedelta(seconds=1)).isoformat())
    on_boundary = _mk(run_id="boundary", started_at=cutoff.isoformat())
    outside = _mk(run_id="outside", started_at=(cutoff - timedelta(seconds=1)).isoformat())

    kept = filter_since([inside, on_boundary, outside], cutoff)
    assert sorted(m.run_id for m in kept) == ["boundary", "inside"]


def test_filter_since_drops_unparseable_started_at():
    bad = _mk(run_id="bad", started_at="not-a-timestamp")
    cutoff = datetime(2026, 5, 1, tzinfo=timezone.utc)
    assert filter_since([bad], cutoff) == []


def test_parse_started_at_naive_treated_as_utc():
    m = _mk(started_at="2026-05-14T03:00:00")
    dt = parse_started_at(m)
    assert dt is not None
    assert dt.tzinfo is not None


def test_sort_newest_first_orders_descending():
    older = _mk(run_id="older", started_at="2026-05-01T03:00:00+00:00")
    newer = _mk(run_id="newer", started_at="2026-05-14T03:00:00+00:00")
    sorted_list = sort_newest_first([older, newer])
    assert [m.run_id for m in sorted_list] == ["newer", "older"]


def test_format_manifest_row_status_branches():
    ok_row = format_manifest_row(_mk(exit_code=0, output_present=True))
    fail_row = format_manifest_row(_mk(exit_code=1, output_present=False, output_size=0))
    silent_row = format_manifest_row(_mk(exit_code=0, output_present=False, output_size=0))
    assert ok_row.endswith("ok")
    assert fail_row.endswith("fail")
    assert silent_row.endswith("silent")


def test_parse_duration_supported_forms():
    assert parse_duration("1h") == timedelta(hours=1)
    assert parse_duration("24h") == timedelta(hours=24)
    assert parse_duration("7d") == timedelta(days=7)
    assert parse_duration("30d") == timedelta(days=30)


def test_parse_duration_rejects_bad_input():
    import pytest

    for bad in ["", "abc", "7", "7x", "-1d", "0h"]:
        with pytest.raises(ValueError):
            parse_duration(bad)
