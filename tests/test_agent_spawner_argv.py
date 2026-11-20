"""The goose argv carries the resolved model and provider (H1).

<invariant>
BeagleDAGNode.execute resolves the model through model_resolver and must
pass that value to ``goose run --model``. Before this fix the flag was
read from the parent environment with a hardcoded ``minimax-m3:cloud``
default, so per-recipe and complexity routing never reached a sub-agent.
</invariant>
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beagle.core import agent_spawner
from beagle.core.agent_spawner import BeagleDAGNode
from beagle.core.orchestrator_types import AgentState


class _StopAfterArgv(BaseException):
    """Raised by the fake subprocess launcher to end execute() early.

    A BaseException, so tenacity's default Exception-only retry does not
    re-run the attempt.
    """


def _no_mutation(*_args: object) -> None:
    """State mutator that changes nothing."""


def _flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


@pytest.mark.asyncio
async def test_goose_argv_uses_resolved_model_and_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, Any] = {}

    async def fake_exec(*argv: str, **kwargs: Any) -> None:
        captured["argv"] = list(argv)
        captured["env"] = kwargs["env"]
        raise _StopAfterArgv

    class _Runtime:
        def resolved_binary(self) -> str:
            return "/usr/bin/true"

    monkeypatch.setenv("GOOSE_MODEL", "minimax-m3:cloud")
    monkeypatch.setenv("GOOSE_PROVIDER", "parent-provider")
    monkeypatch.setattr(agent_spawner, "resolve_model", lambda **_: "deepseek-v4-pro:0813-cloud")
    monkeypatch.setattr(agent_spawner, "resolve_provider", lambda: "ollama_cloud", raising=False)
    monkeypatch.setattr(agent_spawner, "GooseCliRuntime", _Runtime)
    monkeypatch.setattr("beagle.utils.env_manager.get_recipes_dir", lambda: tmp_path)
    (tmp_path / "test_skill.xml").write_text("<recipe/>", encoding="utf-8")
    monkeypatch.setattr(agent_spawner.asyncio, "create_subprocess_exec", fake_exec)

    node = BeagleDAGNode(name="n", skill_name="test_skill", state_mutator=_no_mutation)
    with pytest.raises(_StopAfterArgv):
        await node.execute(AgentState(query="q"))

    argv = captured["argv"]
    assert _flag(argv, "--model") == "deepseek-v4-pro:0813-cloud"
    assert _flag(argv, "--provider") == "ollama_cloud"
    assert captured["env"]["GOOSE_MODEL"] == "deepseek-v4-pro:0813-cloud"
    assert captured["env"]["GOOSE_PROVIDER"] == "ollama_cloud"
