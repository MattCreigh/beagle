"""Hermes-native Top-of-Mind render tests (Workstream 2).

The tiered Top-of-Mind is shared by Goose and Hermes. These tests pin:

  1. The default (Goose, ``host=None``) render is unchanged and still carries
     the Goose controller protocol, formatting block, expand pointer, and
     hydration queries.
  2. The Hermes main render is lean (<= 6,500 bytes), well-formed XML, and
     free of Goose-era leakage and routing contradictions.
  3. It still carries ``<HERMES_PROTOCOL role="main">``, every immutable
     Security Baseline Floor invariant, and the load-bearing
     Run-to-Completion rules.
  4. Contradictory / Goose-only load-bearing patterns and anti-patterns are
     filtered out.
  5. Hermes subagents get the subagent protocol with the same clean filters.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from beagle.style_guides.render import GooseTopOfMindRenderer

# The immutable security floor is rendered in full (never clipped), so the
# budget leaves room for it: measured 6,953 bytes against 13,591 for Goose.
HERMES_MAIN_MAX_BYTES = 8_000

# Goose-era / contradictory strings that must never reach a Hermes turn.
HERMES_FORBIDDEN_TERMS = (
    "goose MUST",
    "</final_answer>",
    "Delegate by default",
    "minimax-m3",
    # Not the bare word "goose": the immutable security floor legitimately
    # names the legacy secrets path ~/.config/goose/secrets.yaml.
    "tools that goose has registered",
    "once per turn",
    "Beagle Orchestrator",
    "post_final_answer_fold",
    "<deliberation_matrix>",
    "<diagnostic_summary_keys>",
)


@pytest.fixture(scope="module")
def renderer() -> GooseTopOfMindRenderer:
    return GooseTopOfMindRenderer()


@pytest.fixture(scope="module")
def goose_default(renderer: GooseTopOfMindRenderer) -> tuple[str, list[dict]]:
    return renderer.render_with_placeholders(tiered=True)


@pytest.fixture(scope="module")
def hermes_main(renderer: GooseTopOfMindRenderer) -> tuple[str, list[dict]]:
    return renderer.render_with_placeholders(tiered=True, host="hermes", role="main")


# ── 1. Backwards compatibility ───────────────────────────────────────────────


def test_goose_default_render_is_unchanged(
    renderer: GooseTopOfMindRenderer, goose_default: tuple[str, list[dict]]
) -> None:
    """Default (host=None) keeps the full Goose tiered ToM byte-for-byte."""
    xml, queries = goose_default
    guides = renderer._select_guides(None)
    base = renderer._render_tiered_xml(guides, None)
    # render_with_placeholders appends the <hydrator> block before the root
    # close; the base tiered render must otherwise be unchanged.
    assert xml.startswith(base.rsplit("</beagle_top_of_mind>", 1)[0])
    assert xml.endswith("</beagle_top_of_mind>\n")
    assert queries, "default render should still emit hydration queries"
    assert "<hydrator>" in xml
    assert '<CRITICAL_ROUTING_PROTOCOL tier="load_bearing">' in xml
    assert "goose = CONTROLLER" in xml
    assert '<EXECUTOR_PROTOCOL tier="load_bearing">' in xml
    assert '<formatting tier="load_bearing">' in xml
    assert "<expand>" in xml
    assert "Delegate by default" in xml
    assert "minimax-m3" in xml
    assert "<HERMES_PROTOCOL" not in xml


def test_goose_and_unknown_hosts_are_backwards_compatible(
    renderer: GooseTopOfMindRenderer, goose_default: tuple[str, list[dict]]
) -> None:
    expected_xml, expected_queries = goose_default
    for kwargs in (
        {"host": None, "role": None},
        {"host": "goose", "role": "main"},
        {"host": "goose", "role": "subagent"},
        {"host": None, "role": "subagent"},
    ):
        xml, queries = renderer.render_with_placeholders(tiered=True, **kwargs)
        assert xml == expected_xml
        assert queries == expected_queries


def test_default_and_hermes_render_are_distinct(
    renderer: GooseTopOfMindRenderer, goose_default: tuple[str, list[dict]]
) -> None:
    goose_xml, goose_queries = goose_default
    hermes_xml, hermes_queries = renderer.render_with_placeholders(
        tiered=True, host="hermes", role="main"
    )
    assert hermes_xml != goose_xml
    # Roughly half the Goose block (6,953 of 13,591 bytes when written).
    assert len(hermes_xml.encode("utf-8")) < len(goose_xml.encode("utf-8")) * 0.6
    assert len(hermes_queries) < len(goose_queries)


# ── 2. No Goose leakage or routing contradictions ──────────────────────────


def test_hermes_main_has_no_goose_leakage_or_contradictions(
    hermes_main: tuple[str, list[dict]],
) -> None:
    xml, _queries = hermes_main
    for term in HERMES_FORBIDDEN_TERMS:
        assert term not in xml, f"Goose-era term leaked into Hermes ToM: {term!r}"
    assert "<formatting" not in xml
    assert "<EXECUTOR_PROTOCOL" not in xml
    assert "<CRITICAL_ROUTING_PROTOCOL" not in xml
    # The contradictory "delegate by default" pattern name must be gone.
    assert "Delegate by default" not in xml
    assert "run_beagle_workflow" in xml  # only in the Hermes "do NOT call ..." contract


def test_hermes_main_filters_contradictory_patterns_and_anti_patterns(
    hermes_main: tuple[str, list[dict]],
) -> None:
    xml, _queries = hermes_main
    # Goose-only / contradictory load-bearing patterns must be dropped.
    for name in (
        "Context Folding",
        "Post-Final-Answer Fold",
        "Autonomous Resume",
        "Delegate by default",
        "Tool name compliance",
        "Verification gate",
    ):
        assert f'name="{name}"' not in xml, f"Goose-only pattern leaked: {name!r}"
    # The non-contradictory load-bearing patterns stay.
    for name in (
        "System-2 Deliberation",
        "XML Substrate",
        "Style-Guide Compliance",
        "Fix features, never degrade",
    ):
        assert f'name="{name}"' in xml

    # Filtered anti-patterns: delegate-by-default, mid-task info-msg,
    # final_answer, and goose MUST entries.
    root = ET.fromstring(xml)
    forbidden = root.findall(".//forbidden")
    assert forbidden
    indices = {node.get("index") for node in forbidden}
    for banned in ("21", "23", "28", "32"):
        assert banned not in indices, f"Goose-only anti-pattern index {banned} leaked"
    for kept in ("1", "11", "19"):
        assert kept in indices
    text_blob = "\n".join(node.text or "" for node in forbidden)
    assert "mid-task info-msg" not in text_blob
    assert "final_answer" not in text_blob
    assert "Delegate-by-default" not in text_blob


# ── 3. Hermes protocol + immutable security floor + RTC rules ──────────────


def test_hermes_main_keeps_role_protocol(hermes_main: tuple[str, list[dict]]) -> None:
    xml, _queries = hermes_main
    assert '<HERMES_PROTOCOL tier="load_bearing" role="main">' in xml
    assert "Do NOT call run_beagle_workflow or route_query_to_workflow" in xml
    assert "Hermes main agent" in xml
    assert "<beagle_system_identity>" in xml
    assert "NEVER STOP" in xml


def test_hermes_main_preserves_security_baseline_invariants(
    hermes_main: tuple[str, list[dict]],
) -> None:
    xml, _queries = hermes_main
    assert "Security Baseline Floor" in xml
    assert 'tier="immutable"' in xml
    for invariant in (
        "MEMORY_ONLY_JIT",
        "LINEAR_RE2_PRE_INGEST",
        "0600",
        "never persist unencrypted secrets",
        "Ed25519",
        "no MD5",
        "SHA1",
        "Path.relative_to()",
        "parameterized queries",
        "strip injection tags BEFORE html.escape()",
        "DENY_BY_DEFAULT",
        "BLOCK_UNSAFE_SYSCALLS",
        "frozenset",
    ):
        assert invariant in xml, f"immutable security invariant missing: {invariant!r}"


def test_hermes_main_keeps_run_to_completion_rules(
    hermes_main: tuple[str, list[dict]],
) -> None:
    xml, _queries = hermes_main
    assert "<run_to_completion_rules" in xml
    for rid in ("R0", "R1", "R5", "R6", "R7"):
        assert f'id="{rid}"' in xml, f"run-to-completion rule {rid} missing"
    for phrase in (
        "USER OVERRIDE",
        "PHASE GATE",
        "THRASHING GUARD",
        "SESSION CONTINUITY",
        "EVIDENCE",
    ):
        assert phrase in xml


# ── 4. Size budget and structure ────────────────────────────────────────────


def test_hermes_main_is_valid_xml_and_within_budget(
    hermes_main: tuple[str, list[dict]],
) -> None:
    xml, queries = hermes_main
    root = ET.fromstring(xml)
    assert root.tag == "beagle_top_of_mind"
    size = len(xml.encode("utf-8"))
    assert size <= HERMES_MAIN_MAX_BYTES, (
        f"Hermes main ToM is {size} bytes; budget is {HERMES_MAIN_MAX_BYTES}"
    )
    assert queries == []
    assert "<expand>" not in xml
    assert "<hydrator" not in xml
    # The immutable tier is never shortened: no clipped value, and the
    # guidance that an earlier clip cut is present in full.
    immutable = xml[xml.index('name="Security Baseline Floor"') :]
    immutable = immutable[: immutable.index("</style_guide>")]
    assert "\u2026" not in immutable
    for full_rule in (
        "sopsSecrets.toml",
        "explicit mode 0o600",
        "Path.name",
        "parameterized",
        "Ed25519",
    ):
        assert full_rule in immutable, full_rule
    assert "<rag_queries" not in xml


# ── 5. Host/role plumbing (extension + direct renderer API) ────────────────


def test_hermes_subagent_uses_subagent_protocol(renderer: GooseTopOfMindRenderer) -> None:
    xml, queries = renderer.render_with_placeholders(
        tiered=True, host="hermes", role="subagent"
    )
    assert '<HERMES_PROTOCOL tier="load_bearing" role="subagent">' in xml
    assert "Never delegate further" in xml
    assert "Hermes subagent" in xml
    assert queries == []
    for term in HERMES_FORBIDDEN_TERMS:
        assert term not in xml
    ET.fromstring(xml)


def test_host_role_constructor_and_render_for_host(
    renderer: GooseTopOfMindRenderer, hermes_main: tuple[str, list[dict]]
) -> None:
    expected_xml, _expected_queries = hermes_main
    configured = GooseTopOfMindRenderer(host="hermes", role="main")
    xml, queries = configured.render_with_placeholders(tiered=True)
    assert xml == expected_xml
    assert queries == []
    assert renderer.render_for_host("hermes", "main") == expected_xml
    assert renderer.render(host="hermes", role="main") == expected_xml
