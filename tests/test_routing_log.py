"""Routing decision log and the live τ_kw knob (WP-4)."""

from __future__ import annotations

import json

import pytest

from beagle.config import router_settings
from beagle.core import router
from beagle.core.routing_log import log_decision, new_decision
from beagle.meta.builtin import RoutingProcess


@pytest.fixture(autouse=True)
def _restore_threshold() -> object:
    saved = router.ROUTING_THRESHOLD
    yield
    router.ROUTING_THRESHOLD = saved


def test_routing_process_sets_threshold() -> None:
    proc = RoutingProcess(confidence_threshold=0.6)
    assert router.ROUTING_THRESHOLD == 0.6
    proc.tune("confidence_threshold", 0.42)
    assert router.ROUTING_THRESHOLD == 0.42


def test_log_decision_appends_one_json_line() -> None:
    log_decision(new_decision("fix the build", "build", 0.8, "build"))
    log_decision(new_decision("audit it", "audit", 0.5, "audit", mode="shadow"))
    lines = (
        router_settings.load_router_settings().decision_log.read_text(encoding="utf-8").splitlines()
    )
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["kw_workflow"] == "build"
    assert first["mode"] == "off"
    assert first["clef_workflow"] is None
    assert first["ts_utc"].endswith("+00:00")


def test_query_hash_is_full_sha256() -> None:
    d = new_decision("q", "research", 0.3, "research")
    assert len(d.query_sha256) == 64
