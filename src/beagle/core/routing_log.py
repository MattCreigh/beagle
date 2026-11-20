"""Per-decision routing log (JSONL).

Each call to ``route_query_to_workflow`` appends one line, so keyword and
Clef routing can be compared on real traffic and τ_clef re-fitted later.
The log is local, private state: it holds the raw query.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from beagle.config.router_settings import load_router_settings


@dataclass(frozen=True)
class RoutingDecision:
    """One routing decision.

    Attributes:
        ts_utc: ISO-8601 UTC timestamp.
        query_sha256: Full SHA-256 hex digest of the query.
        query: The raw query.
        kw_workflow: Keyword router's workflow.
        kw_confidence: Keyword router's confidence.
        clef_workflow: Clef's workflow, or None when Clef did not answer.
        clef_confidence: Clef's confidence, or None.
        clef_latency_s: Clef call duration from time.monotonic(), or None.
        mode: "off", "shadow" or "live".
        final_workflow: The workflow returned to the caller.

    """

    ts_utc: str
    query_sha256: str
    query: str
    kw_workflow: str
    kw_confidence: float
    clef_workflow: str | None
    clef_confidence: float | None
    clef_latency_s: float | None
    mode: str
    final_workflow: str


def new_decision(
    query: str,
    kw_workflow: str,
    kw_confidence: float,
    final_workflow: str,
    *,
    mode: str = "off",
    clef_workflow: str | None = None,
    clef_confidence: float | None = None,
    clef_latency_s: float | None = None,
) -> RoutingDecision:
    """Build a RoutingDecision stamped with the current UTC time.

    Args:
        query: The raw query.
        kw_workflow: Keyword router's workflow.
        kw_confidence: Keyword router's confidence.
        final_workflow: The workflow returned to the caller.
        mode: "off", "shadow" or "live".
        clef_workflow: Clef's workflow, if it answered.
        clef_confidence: Clef's confidence, if it answered.
        clef_latency_s: Clef call duration, if it was called.

    Returns:
        The decision record.

    """
    return RoutingDecision(
        ts_utc=datetime.now(UTC).isoformat(),
        query_sha256=hashlib.sha256(query.encode("utf-8")).hexdigest(),
        query=query,
        kw_workflow=kw_workflow,
        kw_confidence=kw_confidence,
        clef_workflow=clef_workflow,
        clef_confidence=clef_confidence,
        clef_latency_s=clef_latency_s,
        mode=mode,
        final_workflow=final_workflow,
    )


def log_decision(decision: RoutingDecision) -> None:
    """Append one JSON line to the ``[router] decision_log`` file.

    Args:
        decision: The decision to record.

    Raises:
        OSError: if the directory cannot be created or the write fails.

    """
    path = load_router_settings().decision_log
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(asdict(decision), ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
