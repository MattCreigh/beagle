"""Hermes oneshot sub-agent runtime for Beagle (``hermes_cli``).

Runs each agent message through ``hermes -z`` (one-shot mode) so workflow
nodes execute as Hermes agents with Hermes tools/providers. This is a spike
implementation behind the ``AgentRuntime`` protocol; transport is the Hermes
CLI, not the API server, so it is stateless per message and keeps goose_cli
the default everywhere else until configured via ``[runtime].plugin``.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import AsyncIterator

from beagle.runtime.base import AgentHandle, AgentRuntime, AgentSpec, RuntimeHealth

_DEFAULT_TOOLSETS = (
    "terminal,file,code_execution,web,quality,skills,memory,todo,session_search,clarify"
)


def _resolve_hermes_bin() -> str:
    override = os.environ.get("HERMES_BIN", "").strip()
    if override:
        return override
    return shutil.which("hermes") or str(os.path.expanduser("~/.local/bin/hermes"))


class HermesCliRuntime(AgentRuntime):
    """AgentRuntime that invokes Hermes one-shot mode (``hermes -z``)."""

    name: str = "hermes_cli"

    def __init__(self, binary_path: str | None = None) -> None:
        self._binary_path = binary_path or _resolve_hermes_bin()

    @property
    def binary_path(self) -> str:
        return self._binary_path

    def resolved_binary(self) -> str:
        if not self._binary_path:
            raise RuntimeError("hermes binary not configured; set HERMES_BIN or PATH")
        if not os.path.isfile(self._binary_path) or not os.access(self._binary_path, os.X_OK):
            raise RuntimeError(f"Hermes binary not found or not executable at: {self._binary_path}")
        return self._binary_path

    async def spawn(self, _spec: AgentSpec) -> AgentHandle:
        self.resolved_binary()
        return AgentHandle(
            agent_id=_spec.name,
            runtime_name=self.name,
            process={"spec": _spec},
        )

    def _build_cmd(self, _handle: AgentHandle, message: str) -> tuple[list[str], dict[str, str]]:
        binary = self.resolved_binary()
        payload = _handle.process or {}
        spec = payload.get("spec") if isinstance(payload, dict) else None
        if not isinstance(spec, AgentSpec):
            raise RuntimeError("agent handle has no spec")
        prompt = f"{spec.system_prompt}\n\n{message}" if spec.system_prompt else message
        cmd = [binary, "-z", prompt]
        toolsets = spec.environment.get("HERMES_TOOLSETS", _DEFAULT_TOOLSETS)
        if toolsets:
            cmd += ["-t", toolsets]
        env = {**os.environ, **{k: str(v) for k, v in spec.environment.items() if v is not None}}
        return cmd, env

    async def send_message(self, _handle: AgentHandle, _message: str) -> str:
        chunks = [chunk async for chunk in self.stream(_handle, _message)]
        return "".join(chunks)

    async def stream(self, _handle: AgentHandle, _message: str) -> AsyncIterator[str]:
        cmd, env = self._build_cmd(_handle, _message)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            decoded = line.decode(errors="replace")
            if decoded:
                yield decoded
        stderr = b""
        if proc.stderr is not None:
            stderr = await proc.stderr.read()
        rc = await proc.wait()
        if rc != 0:
            raise RuntimeError(
                f"hermes -z failed (rc={rc}): {stderr.decode(errors='replace')[:500]}"
            )

    async def terminate(self, _handle: AgentHandle) -> None:
        return None

    async def health_check(self) -> RuntimeHealth:
        try:
            binary = self.resolved_binary()
        except RuntimeError as exc:
            return RuntimeHealth(healthy=False, detail=str(exc))
        return RuntimeHealth(healthy=True, detail="hermes CLI present", binary_path=binary)


def hermes_cli_factory() -> HermesCliRuntime:
    """Entry-point factory for the ``hermes_cli`` runtime plugin."""
    return HermesCliRuntime()
