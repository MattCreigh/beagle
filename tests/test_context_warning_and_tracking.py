"""Regression tests for ContextWarning units and tracking DB test pollution.

Workstream 3 fixes:

1. ``ContextWarning.utilization`` is a fraction (0.0-1.0+, 1.0 == 100%), not a
   percentage. ``ContextAwareCostTracker.update_context`` previously published
   ``utilization_percent``, so consumers that treat it as a fraction multiplied
   it again (e.g. 2804% -> 280425%).
2. ``ContextWindowStatus.current_tokens`` tracks the active context window
   (latest prompt + reply), not an unbounded lifetime cumulative token sum.
3. ``TrackingDatabase()`` / ``RunRecorder()`` defaults must not write into the
   operator's live ``~/.beagle/tracking.db`` when running under pytest, and
   missing workflow names must not be persisted as bogus ``'unknown'`` rows.
"""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

from beagle.cost_tracker import (
    CONTEXT_WARNING_THRESHOLD,
    ContextAwareCostTracker,
)
from beagle.events import (
    ContextWarning,
    NodeStarted,
    WorkflowCompleted,
    WorkflowStarted,
)
from beagle.events.bus import get_event_bus
from beagle.tracking.database import TrackingDatabase, resolve_default_db_path
from beagle.tracking.recorder import RunRecorder

# ── ContextWarning unit / context-window accounting ──────────────────────────


def _subscribe_warnings() -> tuple[Any, str, list[ContextWarning]]:
    bus = get_event_bus()
    events: list[ContextWarning] = []

    def _capture(event: Any) -> None:
        if isinstance(event, ContextWarning):
            events.append(event)

    sub_id = bus.subscribe("context.warning", _capture)
    return bus, sub_id, events


def test_context_warning_utilization_is_fraction_not_percent() -> None:
    """A 104k/128k window must publish ~0.8125, never 81.25 or 8125."""
    workflow_id = "test-context-warning-unit"
    bus, sub_id, events = _subscribe_warnings()
    try:
        tracker = ContextAwareCostTracker(
            budget_usd=10.0,
            model="gemini-2.5-pro",
            context_window=128000,
            workflow_id=workflow_id,
        )
        asyncio.run(tracker.record_usage(104000, 0, model="gemini-2.5-pro"))

        status = tracker.context_status
        assert status.current_tokens == 104000
        assert status.utilization == pytest.approx(104000 / 128000)
        assert status.utilization >= CONTEXT_WARNING_THRESHOLD

        mine = [e for e in events if e.workflow_id == workflow_id]
        assert mine, "expected at least one ContextWarning for the tracker"

        for event in mine:
            # Fraction contract: valid range for a real window.
            assert 0.0 <= event.utilization <= 1.0
            # Guard against the 100x unit bug explicitly.
            assert event.utilization < 10.0
            assert event.current_tokens == 104000
            assert event.max_tokens == 128000
            # Explicit unit seam: metadata carries the unit and both forms.
            assert event.metadata["utilization_unit"] == "ratio_0_1"
            assert event.metadata["utilization_ratio"] == pytest.approx(
                104000 / 128000
            )
            assert event.metadata["utilization_pct"] == pytest.approx(
                104000 / 128000 * 100
            )

        assert any(e.utilization >= CONTEXT_WARNING_THRESHOLD for e in mine)
    finally:
        bus.unsubscribe(sub_id)


def test_current_tokens_tracks_active_window_not_lifetime_sum() -> None:
    """Repeated requests must not accumulate into fake 280,000% utilization."""
    workflow_id = "test-context-active-window"
    tracker = ContextAwareCostTracker(
        budget_usd=10.0,
        model="gemini-2.5-pro",
        context_window=128000,
        workflow_id=workflow_id,
    )

    async def drive() -> None:
        for _ in range(300):
            await tracker.record_usage(10000, 2000, model="gemini-2.5-pro")

    asyncio.run(drive())

    # Active context is the latest call (10k prompt + 2k reply), not 300 * 12k.
    assert tracker.context_status.current_tokens == 12000
    assert tracker.context_status.utilization == pytest.approx(12000 / 128000)
    assert tracker.context_status.utilization < 0.2
    # Lifetime accounting remains cumulative.
    assert tracker.total_tokens == 300 * 12000


def test_output_only_call_appends_to_active_window_and_reset_clears() -> None:
    tracker = ContextAwareCostTracker(
        budget_usd=10.0,
        model="gemini-2.5-pro",
        context_window=128000,
        workflow_id="test-context-reset",
    )
    asyncio.run(tracker.record_usage(10000, 2000, model="gemini-2.5-pro"))
    asyncio.run(tracker.record_usage(0, 500, model="gemini-2.5-pro"))
    assert tracker.context_status.current_tokens == 12500

    tracker.reset_context()
    assert tracker.context_status.current_tokens == 0
    assert tracker.context_status.peak_tokens == 0
    assert tracker.context_status.utilization == 0.0
    assert tracker.context_status.warning_issued is False
    assert tracker.context_status.critical_issued is False
    # Cumulative totals survive a session reset.
    assert tracker.total_tokens == 12500


# ── Tracking DB isolation and workflow_name validation ───────────────────────


def test_default_tracking_db_isolated_under_pytest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No-argument TrackingDatabase()/RunRecorder() must not touch ~/.beagle."""
    monkeypatch.delenv("BEAGLE_TRACKING_DB", raising=False)
    monkeypatch.delenv("BEAGLE_DATA_ROOT", raising=False)

    live_db = Path.home() / ".beagle" / "tracking.db"
    live_before = live_db.stat().st_mtime_ns if live_db.exists() else None

    default_path = resolve_default_db_path()
    assert default_path != live_db
    assert not default_path.is_relative_to(Path.home() / ".beagle")

    db = TrackingDatabase()
    assert db.db_path == default_path
    assert db.db_path != live_db

    rec = RunRecorder(db)
    wf_id = str(uuid.uuid4())
    rec.handle_event(
        WorkflowStarted(
            workflow_id=wf_id,
            query="pytest isolation probe",
            metadata={"workflow_name": "pytest_isolation_probe"},
        )
    )
    assert any(r.id == wf_id for r in db.get_workflow_runs(limit=50))

    live_after = live_db.stat().st_mtime_ns if live_db.exists() else None
    assert live_after == live_before, "pytest wrote into the live ~/.beagle/tracking.db"


def test_tracking_db_env_override_is_honoured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    explicit = tmp_path / "explicit.db"
    monkeypatch.setenv("BEAGLE_TRACKING_DB", str(explicit))

    assert resolve_default_db_path() == explicit
    db = TrackingDatabase()
    assert db.db_path == explicit
    assert explicit.exists()


def test_recorder_records_real_workflow_name_and_outcome(tmp_path: Path) -> None:
    db = TrackingDatabase(tmp_path / "tracking.db")
    rec = RunRecorder(db)
    wf_id = str(uuid.uuid4())

    rec.handle_event(
        WorkflowStarted(
            workflow_id=wf_id,
            query="audit query",
            mode="audit",
            budget_usd=2.0,
            metadata={"workflow_name": "code_audit"},
        )
    )
    rec.handle_event(
        WorkflowCompleted(
            workflow_id=wf_id,
            success=True,
            total_cost_usd=0.25,
            total_tokens=1000,
            duration_seconds=12.5,
            completed_nodes=2,
            errors=0,
        )
    )

    runs = db.get_workflow_runs(limit=10)
    assert len(runs) == 1
    assert runs[0].id == wf_id
    assert runs[0].workflow_name == "code_audit"
    assert runs[0].success  # SQLite stores boolean as 0/1
    assert runs[0].total_tokens == 1000
    assert runs[0].total_duration_seconds == pytest.approx(12.5)


def test_recorder_records_unnamed_runs_instead_of_dropping_them(tmp_path: Path) -> None:
    db = TrackingDatabase(tmp_path / "tracking.db")
    rec = RunRecorder(db)

    # The shape the orchestrator publishes when a run has no name: a UUID
    # workflow_id and no workflow_name. This is a real run and must be recorded
    # (an earlier version skipped it, which dropped every orchestrator run).
    orchestrator_id = str(uuid.uuid4())
    rec.handle_event(
        WorkflowStarted(
            workflow_id=orchestrator_id,
            query="q",
            metadata={"model": "gemini-2.5-pro", "workflow_name": ""},
        )
    )
    # An explicit placeholder is equally nameless.
    rec.handle_event(
        WorkflowStarted(
            workflow_id=str(uuid.uuid4()),
            query="q2",
            metadata={"workflow_name": "unknown"},
        )
    )
    runs = db.get_workflow_runs(limit=50)
    assert sorted(r.workflow_name for r in runs) == ["unnamed", "unnamed"]
    assert orchestrator_id in {r.id for r in runs}

    # A node row for a recorded run now has a parent run (no longer an orphan).
    rec.handle_event(
        NodeStarted(workflow_id=orchestrator_id, node_name="scan", metadata={})
    )
    with sqlite3.connect(db.db_path) as conn:
        orphans = conn.execute(
            "SELECT COUNT(*) FROM node_runs "
            "WHERE workflow_run_id NOT IN (SELECT id FROM workflow_runs)"
        ).fetchone()[0]
        node_rows = conn.execute("SELECT COUNT(*) FROM node_runs").fetchone()[0]
    assert node_rows == 1 and orphans == 0

    # A real name is still preferred over the fallback.
    rec.handle_event(
        WorkflowStarted(
            workflow_id="research_deep",
            query="q3",
            metadata={},
        )
    )
    names = sorted(r.workflow_name for r in db.get_workflow_runs(limit=50))
    assert names == ["research_deep", "unnamed", "unnamed"]

    # Nothing named 'unknown' is stored.
    with sqlite3.connect(db.db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM workflow_runs WHERE workflow_name = 'unknown'"
        ).fetchone()[0]
    assert count == 0
