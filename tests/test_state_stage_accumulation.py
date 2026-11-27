"""Regression coverage for workflow-wide stage ledgers.

LangGraph state updates must accumulate across nodes. The prior plain list
fields used last-write-wins semantics, so a workflow that executed planning,
execution, verification, and synthesis reported only ``synthesis-writer`` in
``completed_nodes``.
"""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.graph import END, StateGraph

from beagle.core.state import BeagleState, create_initial_state


@pytest.mark.asyncio
async def test_langgraph_accumulates_stage_ledgers() -> None:
    graph = StateGraph(BeagleState)

    def planning(_state: dict[str, Any]) -> dict[str, Any]:
        return {
            "completed_nodes": ["research-planner"],
            "errors": ["planning warning"],
        }

    def synthesis(_state: dict[str, Any]) -> dict[str, Any]:
        return {
            "completed_nodes": ["synthesis-writer"],
            "errors": ["synthesis warning"],
        }

    graph.add_node("planning", planning)
    graph.add_node("synthesis", synthesis)
    graph.set_entry_point("planning")
    graph.add_edge("planning", "synthesis")
    graph.add_edge("synthesis", END)

    result = await graph.compile().ainvoke(
        create_initial_state(query="accumulate stage ledgers")
    )

    assert result["completed_nodes"] == ["research-planner", "synthesis-writer"]
    assert result["errors"] == ["planning warning", "synthesis warning"]
