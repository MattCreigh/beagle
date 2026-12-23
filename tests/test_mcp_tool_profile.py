"""Tool-profile tests for the unified Beagle MCP server.

Covers the opt-in ``BEAGLE_MCP_PROFILE`` surface filter:
- default / ``full`` exposes the complete toolset (backwards compatible);
- ``hermes`` exposes only the curated lean set (<= 24 tools);
- unknown values log a warning and fail safe to ``full``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest

from beagle.infrastructure import mcp_beagle_server as mbs

REQUIRED_HERMES_TOOLS = frozenset(
    {
        # RAG & code graph
        "rag_search",
        "rag_status",
        "rag_health_check",
        "rag_hotswap_ingest",
        "code_search",
        "code_context",
        "graph_callers",
        "graph_callees",
        "graph_imports",
        "graph_dependents",
        "graph_class_hierarchy",
        # Style guides
        "list_style_guides",
        "get_style_guide",
        # Session/context continuity
        "beagle_session_bootstrap",
        "beagle_progress_update",
        "check_and_fold_context",
        "post_compaction_rehydrate",
        "query_fold",
        # Workflow execution
        "list_available_workflows",
        "route_query_to_workflow",
        "run_beagle_workflow",
        # Diagnostics
        "health_check",
    }
)

FORBIDDEN_HERMES_PREFIXES = ("beagle_extension_", "config_render_", "meta_")
FORBIDDEN_HERMES_NAMES = frozenset(
    {"web_search", "arxiv_search", "plugin_status", "plugin_reload"}
)


@pytest.fixture()
def surface(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Build the unified surface and guarantee a full-profile teardown."""
    monkeypatch.delenv(mbs.TOOL_PROFILE_ENV, raising=False)
    mbs.build_app()
    # Reconcile against the ambient registry so sibling tests that swapped in
    # an isolated config root cannot leave plugin tools unmounted here.
    mbs.reconcile_plugins(reason="test-profile")
    mbs.apply_tool_profile("full")
    yield mbs.app
    monkeypatch.delenv(mbs.TOOL_PROFILE_ENV, raising=False)
    mbs.apply_tool_profile("full")


def _tool_names(app: Any) -> set[str]:
    return {t.name for t in app._tool_manager.list_tools()}


# ── full / default profile ─────────────────────────────────────────────────────


class TestFullProfile:
    def test_default_profile_exposes_full_toolset(self, surface: Any) -> None:
        assert mbs.resolve_tool_profile() == "full"
        names = _tool_names(surface)
        assert len(names) > 60
        # Full-only surfaces must remain available on the default profile.
        assert {
            "web_search",
            "arxiv_search",
            "plugin_status",
            "plugin_reload",
            "meta_list",
            "suggest_tools",
        } <= names

    def test_explicit_full_profile_keeps_every_tool(self, surface: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        baseline = _tool_names(surface)
        monkeypatch.setenv(mbs.TOOL_PROFILE_ENV, "FULL")
        kept = set(mbs.apply_tool_profile())
        assert kept == baseline


# ── hermes profile ─────────────────────────────────────────────────────────────


class TestHermesProfile:
    def test_hermes_profile_exposes_only_curated_set(self, surface: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        resources_before = set(surface._resource_manager._resources)
        monkeypatch.setenv(mbs.TOOL_PROFILE_ENV, "hermes")
        kept = mbs.apply_tool_profile()
        names = set(kept)

        assert len(names) <= 24
        assert len(names) == len(kept)  # no duplicates
        assert REQUIRED_HERMES_TOOLS <= names
        assert names == set(REQUIRED_HERMES_TOOLS)
        assert _tool_names(surface) == names

        for name in names:
            assert not name.startswith(FORBIDDEN_HERMES_PREFIXES)
        assert not (FORBIDDEN_HERMES_NAMES & names)

        # Resources are not filtered by the tool profile.
        assert set(surface._resource_manager._resources) == resources_before

    def test_hermes_profile_is_case_insensitive(self, surface: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mbs.TOOL_PROFILE_ENV, "  HeRmEs  ")
        assert mbs.resolve_tool_profile() == "hermes"
        kept = set(mbs.apply_tool_profile())
        assert kept == set(REQUIRED_HERMES_TOOLS)
        assert len(kept) <= 24

    def test_switching_back_to_full_restores_surface(self, surface: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        baseline = _tool_names(surface)
        monkeypatch.setenv(mbs.TOOL_PROFILE_ENV, "hermes")
        mbs.apply_tool_profile()
        assert len(_tool_names(surface)) <= 24
        restored = set(mbs.apply_tool_profile("full"))
        assert restored == baseline


# ── invalid profile fail-safe ──────────────────────────────────────────────────


class TestInvalidProfile:
    def test_unknown_profile_falls_back_to_full(
        self,
        surface: Any,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        baseline = _tool_names(surface)
        monkeypatch.setenv(mbs.TOOL_PROFILE_ENV, "nonexistent-profile")
        with caplog.at_level(logging.WARNING, logger=mbs.logger.name):
            assert mbs.resolve_tool_profile() == "full"
            kept = set(mbs.apply_tool_profile())

        assert "falling back" in caplog.text.lower()
        assert kept == baseline
        assert len(kept) > 60
        assert {"web_search", "plugin_status", "beagle_extension_status"} <= kept
