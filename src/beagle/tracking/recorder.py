"""Event bus subscriber that records run data to the database."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any

from beagle.events import (
    BeagleEvent,
    NodeCompleted,
    NodeFailed,
    NodeStarted,
    WorkflowCompleted,
    WorkflowStarted,
    get_event_bus,
)

from .database import TrackingDatabase
from .models import Finding, NodeRun, WorkflowRun

logger = logging.getLogger("Beagle.tracking.recorder")

#: Workflow names that carry no attribution and must never be persisted as
#: if they were a workflow name.
_PLACEHOLDER_WORKFLOW_NAMES = frozenset({"", "unknown", "none", "null"})

#: Name recorded for a real run whose emitter supplied no workflow name.
UNNAMED_WORKFLOW_NAME = "unnamed"


def _is_uuid(value: str) -> bool:
    """Return True when ``value`` is a bare UUID (an ID, not a workflow name)."""
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def _resolve_workflow_name(event: WorkflowStarted) -> str:
    """Resolve a real workflow name for a WorkflowStarted event.

    ``WorkflowStarted`` has no dedicated ``workflow_name`` field; emitters put
    it in ``metadata`` (``workflow_name`` / ``workflow`` / ``name``). Some
    emitters instead pass the workflow name as ``workflow_id`` (mcp utility
    server), while the orchestrator uses a UUID ``workflow_id`` and historically
    omitted the name from metadata. Falling back to the literal ``"unknown"``
    in that case filled ``tracking.db`` with unattributable failure rows, so
    this resolver only accepts an explicit metadata name or a non-UUID
    workflow_id. Returns ``""`` when no trustworthy name is available and the
    caller records the run as ``UNNAMED_WORKFLOW_NAME``.
    """
    metadata = event.metadata or {}
    for key in ("workflow_name", "workflow", "name"):
        candidate = metadata.get(key)
        if isinstance(candidate, str):
            cleaned = candidate.strip()
            if cleaned and cleaned.lower() not in _PLACEHOLDER_WORKFLOW_NAMES:
                return cleaned

    workflow_id = (event.workflow_id or "").strip()
    if (
        workflow_id
        and workflow_id.lower() not in _PLACEHOLDER_WORKFLOW_NAMES
        and not _is_uuid(workflow_id)
    ):
        return workflow_id

    return ""


class RunRecorder:
    """Subscriber that persists events to the tracking database."""

    def __init__(self, db: TrackingDatabase | None = None):
        self.db = db or TrackingDatabase.get_instance()
        self._node_run_ids: dict[
            tuple[str, str], str
        ] = {}  # (workflow_id, node_name) -> node_run_id

    def handle_event(self, event: BeagleEvent) -> None:
        """Process incoming events and update database."""
        try:
            if isinstance(event, WorkflowStarted):
                self._record_workflow_start(event)
            elif isinstance(event, WorkflowCompleted):
                self._record_workflow_completion(event)
            elif isinstance(event, NodeStarted):
                self._record_node_start(event)
            elif isinstance(event, NodeCompleted):
                self._record_node_completion(event)
            elif isinstance(event, NodeFailed):
                self._record_node_failure(event)
        except Exception as e:  # ruff: ignore[BLE001]  # broad catch intentional
            logger.error(f"RunRecorder failed to process event {type(event).__name__}: {e}")

    def _record_workflow_start(self, event: WorkflowStarted) -> None:
        # A start event with no resolvable name is still a real run: record it
        # as "unnamed". Skipping it (the first version of this guard) dropped
        # every orchestrator run, which publishes a UUID id and no name, and
        # left its node rows orphaned.
        workflow_name = _resolve_workflow_name(event) or UNNAMED_WORKFLOW_NAME
        run = WorkflowRun(
            id=event.workflow_id,
            workflow_name=workflow_name,
            query=event.query,
            mode=event.mode,
            started_at=event.timestamp,
            budget_usd=event.budget_usd,
        )
        self.db.insert_workflow_run(run)

    def _record_workflow_completion(self, event: WorkflowCompleted) -> None:
        # Retrieve existing run or create minimal
        run = WorkflowRun(
            id=event.workflow_id,
            workflow_name="",
            query="",
            completed_at=event.timestamp,
            success=event.success,
            total_cost_usd=event.total_cost_usd,
            total_tokens=event.total_tokens,
            total_duration_seconds=event.duration_seconds,
            nodes_completed=event.completed_nodes,
            nodes_failed=event.errors,
        )
        self.db.update_workflow_run(run)

    def _record_node_start(self, event: NodeStarted) -> None:
        node_run_id = str(uuid.uuid4())
        self._node_run_ids[event.workflow_id, event.node_name] = node_run_id

        run = NodeRun(
            id=node_run_id,
            workflow_run_id=event.workflow_id,
            node_name=event.node_name,
            skill_name=event.skill_name,
            model=event.model,
            started_at=event.timestamp,
        )
        self.db.insert_node_run(run)

    def _record_node_completion(self, event: NodeCompleted) -> None:
        node_run_id = self._node_run_ids.get((event.workflow_id, event.node_name))
        if not node_run_id:
            return

        # NodeRun stores the token split (input_tokens / output_tokens are
        # separate DB columns); it has never had a `tokens` field. Passing
        # one raised TypeError on EVERY node completion, so update_node_run()
        # never ran and the tracking DB recorded no cost, tokens, duration or
        # success — which is why `beagle stats` reported 0 runs and $0.00 after
        # real workflows. The `# type: ignore[call-arg]` here was mypy
        # correctly flagging the bad kwarg; it was silenced instead of fixed.
        run = NodeRun(
            id=node_run_id,
            workflow_run_id=event.workflow_id,
            node_name=event.node_name,
            skill_name="",
            model="",
            started_at=0,
            completed_at=event.timestamp,
            success=event.success,
            cost_usd=event.cost,
            input_tokens=event.input_tokens,
            output_tokens=event.output_tokens,
            duration_seconds=event.duration_seconds,
            result_hash=hashlib.sha256(event.result.encode()).hexdigest() if event.result else None,
        )
        self.db.update_node_run(run)

    def _record_node_failure(self, event: NodeFailed) -> None:
        node_run_id = self._node_run_ids.get((event.workflow_id, event.node_name))
        if not node_run_id:
            return

        run = NodeRun(
            id=node_run_id,
            workflow_run_id=event.workflow_id,
            node_name=event.node_name,
            skill_name="",
            model="",
            started_at=0,
            completed_at=event.timestamp,
            success=False,
            error=event.error,
            attempts=event.attempt,
        )
        self.db.update_node_run(run)

    def record_findings(self, output: Any) -> None:
        """Extract and persist findings from a WorkflowOutput object."""
        # Use local import to avoid circular dependency if schema imports anything from here
        from beagle.output.schema import WorkflowOutput

        if not isinstance(output, WorkflowOutput):
            return

        db_findings = []
        for finding in output.findings:
            # Map Finding (output) to Finding (tracking/models)
            db_finding = Finding(
                id=finding.id,
                workflow_run_id=output.workflow_id,
                node_name="synthesis",  # Or specific node if known
                severity=finding.severity,
                category=finding.category,
                title=finding.title,
                description=finding.description,
                file_path=finding.file_path,
                line_number=finding.line_start,
                suggested_fix=finding.suggested_fix,
                status="open",
            )
            self.db.insert_finding(db_finding)
            db_findings.append(db_finding)

        # Phase 8.2: Update Memory Index
        if db_findings:
            try:
                from beagle.memory.memory_index import MemoryIndex
                from beagle.utils.env_manager import (
                    get_workspace_root,
                )

                memory_index = MemoryIndex(get_workspace_root())
                # Use output.findings (original objects) for indexing
                memory_index.update_from_findings(output.findings)
                logger.info(f"Updated memory index with {len(output.findings)} findings")
            except ImportError as e:
                logger.warning(f"Failed to update memory index: {e}")

    def start(self) -> None:
        """Subscribe to the global event bus."""
        get_event_bus().subscribe("*", self.handle_event)
        logger.debug("RunRecorder active and subscribed to all events")


# Global recorder instance
_recorder: RunRecorder | None = None


def get_recorder() -> RunRecorder:
    """Get or create the global run recorder."""
    global _recorder
    if _recorder is None:
        _recorder = RunRecorder()
    return _recorder


def start_recorder() -> None:
    """Start the global run recorder."""
    get_recorder().start()
