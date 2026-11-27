"""Regression coverage for workflow-name resolution.

``str.rstrip(".yaml")`` removes a character set, not a suffix. It turned the
valid workflow name ``verify`` into ``verif``, causing a silent fallback to the
research graph.
"""

from __future__ import annotations

from beagle.core.graph import _resolve_workflow_name


def test_verify_name_is_preserved() -> None:
    assert _resolve_workflow_name("verify") == "verify"


def test_yaml_extension_is_removed() -> None:
    assert _resolve_workflow_name("verify.yaml") == "verify"


def test_hyphens_become_underscores() -> None:
    assert _resolve_workflow_name("deep-planning") == "deep_planning"
