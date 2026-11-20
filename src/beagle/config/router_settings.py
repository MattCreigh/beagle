"""Typed view of the config.toml ``[router]`` table.

<invariant>
config.toml ``[router]`` is the single source of truth for routing
behaviour. Code reads it only through :func:`load_router_settings`; no
module re-declares a default path, threshold or mode.
</invariant>
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

RouterMode = Literal["shadow", "live"]

_DEFAULT_LOG = "~/.local/state/beagle/routing/decisions.jsonl"


@dataclass(frozen=True)
class RouterSettings:
    """Routing settings from config.toml ``[router]``.

    Attributes:
        use_llm: Call Clef on low-confidence keyword routes.
        mode: "shadow" logs Clef's answer only; "live" may act on it.
        tau_clef: Minimum calibrated Clef confidence to accept its route.
        decision_log: JSONL file that receives one line per routing decision.
        pinned_tools: Tools that suggest_tools always returns.

    """

    use_llm: bool = False
    mode: RouterMode = "shadow"
    tau_clef: float = 1.0
    decision_log: Path = field(default_factory=lambda: Path(_DEFAULT_LOG).expanduser())
    pinned_tools: tuple[str, ...] = ()


def load_router_settings() -> RouterSettings:
    """Read ``[router]`` from the canonical config.toml.

    Returns:
        The parsed settings. Missing keys take the dataclass defaults.

    Raises:
        ValueError: if ``mode`` is not "shadow" or "live".

    """
    from .model_routing import _load_raw_config

    raw = _load_raw_config().get("router", {})
    mode = str(raw.get("mode", "shadow"))
    if mode not in ("shadow", "live"):
        raise ValueError(f"[router] mode must be 'shadow' or 'live', got {mode!r}")
    shortlist = raw.get("tool_shortlist", {})
    return RouterSettings(
        use_llm=bool(raw.get("use_llm", False)),
        mode=cast("RouterMode", mode),
        tau_clef=float(raw.get("tau_clef", 1.0)),
        decision_log=Path(str(raw.get("decision_log", _DEFAULT_LOG))).expanduser(),
        pinned_tools=tuple(str(t) for t in shortlist.get("pinned", [])),
    )
