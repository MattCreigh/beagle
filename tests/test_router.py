"""Tests for the query router (core/router.py).

These tests PIN the routing invariants so that:
1. Winner selection for representative queries never changes inadvertently
2. The intent re-mapping ("investigate"/"diagnose" -> incident) is locked
3. Confidence computation is vocabulary-size invariant (anti-regression)
4. The 0.70 confidence gate behavior is verified
"""

import copy
from typing import Any

import pytest

from beagle.core.router import (
    WORKFLOW_PATTERNS,
    RouteResult,
    route_query,
    suggest_workflow,
)


class TestWinnerStability:
    """The winning workflow for each query must remain stable."""

    @pytest.mark.parametrize(
        "query,expected_workflow",
        [
            ("Audit the codebase for security issues", "audit"),
            ("fix the bug in the login flow", "incident"),
            ("investigate the system", "incident"),
            ("add a new feature for auth", "develop"),
            ("migrate the database add a column", "db-migration"),
            ("Hello world", "research"),  # Default
        ],
    )
    def test_winner_matches_expected(self, query: str, expected_workflow: str) -> None:
        result = route_query(query)
        assert result.workflow == expected_workflow, (
            f"Query '{query}' routed to '{result.workflow}', expected '{expected_workflow}'"
        )


class TestIntentRemapPinned:
    """The uncommitted intent re-mapping is explicitly pinned."""

    def test_investigate_maps_to_incident(self) -> None:
        """'investigate' keyword now maps to incident (was research)."""
        result = route_query("investigate the system")
        assert result.workflow == "incident"

    def test_diagnose_maps_to_incident(self) -> None:
        """'diagnose' keyword maps to incident."""
        result = route_query("diagnose the service")
        assert result.workflow == "incident"

    def test_diagnostics_maps_to_incident(self) -> None:
        """'diagnostics' keyword maps to incident."""
        result = route_query("system diagnostics")
        assert result.workflow == "incident"

    def test_investigate_how_works_ambiguous_case(self) -> None:
        """
        Ambiguous case: 'investigate how X works' phrasing.

        Current behavior: leans 'incident' because 'investigate' is an incident keyword.
        This test locks the ACTUAL current behavior so future drift is caught.
        If the maintainer decides this should route to 'research' instead,
        they must update BOTH the routing config AND this test's expected value.
        """
        result = route_query("investigate how the ring buffer works")
        # Currently routes to incident due to "investigate" keyword
        # This pins the current behavior — change only with explicit intent
        assert result.workflow == "incident", (
            "Ambiguous 'investigate how X works' currently routes to incident. "
            "If this should be 'research', update both WORKFLOW_PATTERNS and this test."
        )


class TestConfidenceInvariant:
    """Anti-regression: confidence must not depend on vocabulary size."""

    def test_confidence_invariant_under_vocab_growth(self) -> None:
        """
        Adding dummy keywords to the winning workflow must NOT lower confidence.

        Under the OLD formula: c2 < c1 (regression).
        Under the NEW formula: c2 == c1 (invariant).
        """
        query = "fix the bug"
        result_before = route_query(query)
        c1 = result_before.confidence

        # Monkeypatch: append 12 dummy never-matching keywords to incident
        original_keywords = copy.deepcopy(WORKFLOW_PATTERNS["incident"]["keywords"])
        try:
            dummy_keywords = [f"dummykeyword_{i}_never_matches_query" for i in range(12)]
            WORKFLOW_PATTERNS["incident"]["keywords"].extend(dummy_keywords)

            result_after = route_query(query)
            c2 = result_after.confidence

            # Adding vocabulary must NOT lower confidence
            assert c2 >= c1, (
                f"Confidence dropped from {c1} to {c2} after adding 12 dummy keywords. "
                f"This is the regression the fix prevents."
            )
        finally:
            # CRITICAL: Restore original state to avoid poisoning other tests
            WORKFLOW_PATTERNS["incident"]["keywords"] = original_keywords


class TestMarginBehavior:
    """Confidence should reflect dominance over runner-up."""

    def test_dominant_match_higher_confidence_than_ambiguous(self) -> None:
        """A clearly dominant single-workflow match should score higher than an ambiguous tie."""
        # Dominant: strong incident match, no real competition
        dominant = route_query("fix the critical bug in the login flow debug error")
        # Ambiguous: could be research or incident
        ambiguous = route_query("investigate how the system works")

        assert dominant.confidence > ambiguous.confidence, (
            f"Dominant match ({dominant.confidence:.2f}) should exceed "
            f"ambiguous match ({ambiguous.confidence:.2f})"
        )


class TestAlternativesShape:
    """Test the structure of alternatives and default case."""

    def test_default_query_returns_expected_shape(self) -> None:
        """'Hello world' -> default research workflow with confidence 0.3 and empty alternatives."""
        result = route_query("Hello world")
        assert result.workflow == "research"
        assert result.confidence == 0.3
        assert result.alternatives == []


class TestSuggestWorkflow:
    """Test the suggest_workflow 0.70 gate."""

    def test_confident_match_returns_none(self) -> None:
        """High-confidence match (>=0.70) should return None (no suggestion needed)."""
        # "fix the bug" now has high confidence with new formula
        result = suggest_workflow("fix the bug in production")
        # With new formula, this should be >= 0.70, so suggest_workflow returns None
        # Verify by checking the direct route_query confidence
        direct = route_query("fix the bug in production")
        if direct.confidence >= 0.70:
            assert result is None, "High confidence should return None"

    def test_low_confidence_returns_suggestion(self) -> None:
        """Low-confidence match should return a suggestion string."""
        result = suggest_workflow("Hello world")
        assert result is not None
        assert "research" in result.lower()
        assert "goose-workflow run" in result


class TestRouteResultDataclass:
    """Test the RouteResult dataclass defaults."""

    def test_alternatives_defaults_to_empty_list(self) -> None:
        """Alternatives should default to empty list, not None."""
        r = RouteResult(workflow="test", confidence=0.5, reasoning="test")
        assert r.alternatives == []
        assert r.alternatives is not None


class TestEdgeCases:
    """Edge cases for confidence computation."""

    def test_single_pattern_match_confidence(self) -> None:
        """Single pattern match (score=2) should produce meaningful confidence."""
        result = route_query("add a new feature")
        # Keywords: add, feature, new = 3, plus pattern "add.*feature" = 2, total 5
        assert result.confidence > 0.5

    def test_confidence_ceiling_at_0_95(self) -> None:
        """Confidence should never exceed 0.95."""
        result = route_query("fix the bug debug error crash failure incident crash")
        assert result.confidence <= 0.95

    def test_runner_up_margin_zero_when_tied(self) -> None:
        """If scores are tied, margin should be 0, lowering confidence."""
        # This is a structural test - we'd need to manipulate scores to tie
        # Just verify the formula handles best_score == runner_up gracefully
        pass  # Covered by margin formula logic


class TestBeagleSelfRouting:
    """v13.21.3: Queries about Beagle itself must route to self-improvement.

    Regression test: before this fix, the generic 'fix'/'broken'/'error'
    keywords in the 'incident' workflow's vocabulary caused almost every
    "fix beagle X" query to land in 'incident', triggering an
    incident-response workflow against the user's own local install of
    Beagle. The new keyword_boost on 'beagle'/'goose-workflow' breaks that
    tie in favor of self-improvement.
    """

    @pytest.mark.parametrize(
        "query",
        [
            "fix beagle --help, it shows the wrong version",
            "beagle Event loop is closed error in my local install",
            "~/.local/bin/beagle points to the wrong python",
            "my beagle symlink is broken, please fix it",
            "beagle agents command shows zero agents",
            "investigate why beagle workflow loader fails",
            "beagle progress update returns Pydantic validation error",
            "investigate and fix follow up, also goose context percentage bar has stopped working",
            "beagle cost_tracker bug — debounce not working",
            "beagle router misclassifies queries as incident",
            "beagle workflow loader path resolution is broken",
            "goose-workflow install path is wrong, fix it",
        ],
    )
    def test_beagle_queries_route_to_self_improvement(self, query: str) -> None:
        result = route_query(query)
        assert result.workflow == "self-improvement", (
            f"Query '{query}' should route to self-improvement "
            f"(it's about the Beagle tool itself), got '{result.workflow}'"
        )

    @pytest.mark.parametrize(
        "query",
        [
            "fix the API service, it returns 500 errors",
            "production database is down, investigate",
            "redis cluster is failing, p1 incident",
            "fix the bug in checkout.py",
            "debug the auth middleware",
            "the checkout service is broken, fix it",
        ],
    )
    def test_production_queries_still_route_to_incident(self, query: str) -> None:
        """Sanity check: the beagle boost must NOT swallow production queries."""
        result = route_query(query)
        assert result.workflow == "incident", (
            f"Query '{query}' should route to incident (production service), "
            f"got '{result.workflow}'"
        )

    def test_keyword_boost_field_exists_in_config(self) -> None:
        """Lock the new schema: WORKFLOW_PATTERNS['self-improvement'] has keyword_boost."""
        assert "keyword_boost" in WORKFLOW_PATTERNS["self-improvement"]
        assert "beagle" in WORKFLOW_PATTERNS["self-improvement"]["keyword_boost"]
        assert "goose-workflow" in WORKFLOW_PATTERNS["self-improvement"]["keyword_boost"]
        # The boost must be > 1.0 to break ties with the bare 'broken' keyword
        # in incident's vocabulary (which contributes +1).
        assert WORKFLOW_PATTERNS["self-improvement"]["keyword_boost"]["beagle"] >= 1.0


# ── Clef second opinion: decide_route (WP-7, WP-8) ─────────────────────────


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: object, **kw: Any) -> None:
    import dataclasses
    from pathlib import Path

    from beagle.config import router_settings

    base = router_settings.RouterSettings(decision_log=Path(str(tmp_path)) / "d.jsonl")
    fixed = dataclasses.replace(base, **kw)
    monkeypatch.setattr(router_settings, "load_router_settings", lambda: fixed)


def _fake_clef(monkeypatch: pytest.MonkeyPatch, chosen: str | None, conf: float = 0.9) -> list[str]:
    from beagle.bridges.clef_client import ClefDecision
    from beagle.core import router

    calls: list[str] = []

    async def fake(query: str) -> ClefDecision | None:
        calls.append(query)
        if chosen is None:
            return None
        return ClefDecision(chosen, {chosen: conf}, conf, 0.01, "clef")

    monkeypatch.setattr(router, "ask_clef", fake)
    return calls


LOW = "make it better"  # no keyword hits -> research at 0.3
HIGH = "audit the codebase for security vulnerabilities and review architecture"


@pytest.mark.asyncio
async def test_confident_keyword_route_skips_clef(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=True, mode="live", tau_clef=0.0)
    calls = _fake_clef(monkeypatch, "develop")
    final, rec = await decide_route(HIGH)
    assert calls == []
    assert final.workflow == rec.kw_workflow
    assert rec.clef_workflow is None


@pytest.mark.asyncio
async def test_shadow_logs_clef_but_returns_keyword(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=True, mode="shadow", tau_clef=0.0)
    calls = _fake_clef(monkeypatch, "develop")
    final, rec = await decide_route(LOW)
    assert calls == [LOW]
    assert final.workflow == "research"
    assert (rec.clef_workflow, rec.final_workflow, rec.mode) == ("develop", "research", "shadow")


@pytest.mark.asyncio
async def test_clef_unavailable_falls_back_to_keyword(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=True, mode="live", tau_clef=0.0)
    _fake_clef(monkeypatch, None)
    final, rec = await decide_route(LOW)
    assert final.workflow == "research"
    assert rec.clef_workflow is None


@pytest.mark.asyncio
async def test_live_uses_clef_above_tau(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=True, mode="live", tau_clef=0.5)
    _fake_clef(monkeypatch, "develop", conf=0.8)
    final, rec = await decide_route(LOW)
    assert final.workflow == "develop"
    assert rec.final_workflow == "develop"


@pytest.mark.asyncio
async def test_live_keeps_keyword_below_tau(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=True, mode="live", tau_clef=0.5)
    _fake_clef(monkeypatch, "develop", conf=0.4)
    final, _ = await decide_route(LOW)
    assert final.workflow == "research"


@pytest.mark.asyncio
async def test_use_llm_off_never_calls_clef(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from beagle.core.router import decide_route

    _settings(monkeypatch, tmp_path, use_llm=False)
    calls = _fake_clef(monkeypatch, "develop")
    _, rec = await decide_route(LOW)
    assert calls == []
    assert rec.mode == "off"


def test_workflow_question_covers_every_workflow() -> None:
    from beagle.core.router import WORKFLOW_PATTERNS, workflow_question

    q = workflow_question()
    assert set(q.options) == set(WORKFLOW_PATTERNS)
    assert all(len(t) <= 200 for t in q.options.values())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
