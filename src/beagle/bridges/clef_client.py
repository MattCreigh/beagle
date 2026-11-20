"""ClefClient — Ollama Cloud decision-model client (``POST /v1/systemone``).

Clef scores a bounded list of options in one pass and returns per-option
probabilities. It writes no text, so it can pick from a list but can never
invent an option. Beagle uses it as a second opinion behind the keyword
router, as a tool shortlister, and as the complexity assessor.

Wire format (recorded live in tests/fixtures/clef/):

    request  {"model", "state", "questions": {name: {"type": "choice",
              "instructions", "criteria": {id: text}}}}
             {"type": "score", "instructions", "criteria": [level, ...]}
    response {"answers": {name: {"type": "choice", "choice", "confidence",
              "probabilities": {id: p}}}, "usage": {"input_tokens"}}
             {"type": "score", "score", "confidence",
              "legend": {"0": level}, "probabilities": {"0": p}}

<invariant>
Every failure returns None, never raises: a Clef outage must degrade to
the keyword router, not break routing. One retry only, on 429/502
(doctrine: retry once, then surface). Explicit 30 s timeout. The API key
is never logged.
</invariant>
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Any, Final

import httpx

logger = logging.getLogger("Beagle.bridges.clef_client")

_RETRY_STATUSES: Final = frozenset({429, 502})
# Timeouts, refused connections and protocol errors all degrade to None.
_TRANSPORT_ERRORS: Final = (httpx.HTTPError, OSError)
_MAX_CONCURRENCY: Final = 3
_ASYNC_SLOTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)
_SYNC_SLOTS = threading.BoundedSemaphore(_MAX_CONCURRENCY)
_JITTER = secrets.SystemRandom()


def _async_slots() -> asyncio.Semaphore:
    """Return this event loop's concurrency semaphore (one per loop)."""
    loop = asyncio.get_running_loop()
    sem = _ASYNC_SLOTS.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_MAX_CONCURRENCY)
        _ASYNC_SLOTS[loop] = sem
    return sem


@dataclass(frozen=True)
class ClefChoice:
    """A choice question: pick one option id.

    Attributes:
        name: Question key, e.g. "workflow".
        instructions: What the model must decide.
        options: Option id to one-line description (2 to 255 items on cloud).

    """

    name: str
    instructions: str
    options: dict[str, str]

    def wire(self) -> dict[str, Any]:
        """Return the request JSON for this question."""
        return {"type": "choice", "instructions": self.instructions, "criteria": self.options}


@dataclass(frozen=True)
class ClefScore:
    """A score question over ordered levels.

    Attributes:
        name: Question key, e.g. "complexity".
        instructions: What the model must judge.
        levels: Ordered level names, lowest first (2 to 10 items).

    """

    name: str
    instructions: str
    levels: list[str]

    def wire(self) -> dict[str, Any]:
        """Return the request JSON for this question."""
        return {"type": "score", "instructions": self.instructions, "criteria": list(self.levels)}


@dataclass(frozen=True)
class ClefDecision:
    """Clef's answer to one question.

    Attributes:
        chosen: The chosen option id, or the most probable level name.
        probabilities: Option id (or level name) to probability.
        confidence: Concentration of the probabilities. NOT the chance of
            being right; calibrate before using it as a threshold.
        latency_s: Request duration from time.monotonic().
        model: The model that answered.
        input_tokens: Billed input tokens, 0 when not reported.

    """

    chosen: str
    probabilities: dict[str, float]
    confidence: float
    latency_s: float
    model: str
    input_tokens: int = 0


def parse_answer(
    body: dict[str, Any], question: ClefChoice | ClefScore, latency_s: float
) -> ClefDecision | None:
    """Turn a /v1/systemone response body into a ClefDecision.

    Args:
        body: Parsed JSON response.
        question: The question that was asked.
        latency_s: Request duration.

    Returns:
        The decision, or None when a required field is missing or the
        answer names an option that was not offered.

    """
    try:
        ans = body["answers"][question.name]
        model = str(body.get("model", ""))
        tokens = int(body.get("usage", {}).get("input_tokens", 0))
        confidence = float(ans["confidence"])
        if isinstance(question, ClefChoice):
            chosen = str(ans["choice"])
            probs = {str(k): float(v) for k, v in ans["probabilities"].items()}
            if chosen not in question.options:
                logger.warning("clef chose %r, which was not offered", chosen)
                return None
        else:
            legend = {str(k): str(v) for k, v in ans["legend"].items()}
            probs = {legend[str(k)]: float(v) for k, v in ans["probabilities"].items()}
            chosen = max(probs, key=probs.__getitem__)
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning("clef response missing a field: %s", exc)
        return None
    return ClefDecision(chosen, probs, confidence, latency_s, model, tokens)


class ClefClient:
    """Client for Ollama Cloud's decision endpoint.

    Args:
        model: Model name; defaults to the fleet card's "router" role.

    """

    TIMEOUT_S: Final = 30.0
    MAX_CONCURRENCY: Final = _MAX_CONCURRENCY

    def __init__(self, model: str | None = None) -> None:
        from beagle.config import registry

        self.model = model or registry.resolve_model("router")
        self.host = registry.provider_host("ollama_cloud")

    def _request(self, state: str, question: ClefChoice | ClefScore) -> dict[str, Any]:
        return {"model": self.model, "state": state, "questions": {question.name: question.wire()}}

    def _headers(self) -> dict[str, str]:
        from beagle.secrets_loader import load_secret

        return {"Authorization": f"Bearer {load_secret('OLLAMA_CLOUD_API_KEY')}"}

    def _handle(
        self, status: int, body: Any, question: ClefChoice | ClefScore, latency_s: float
    ) -> ClefDecision | None:
        if status != 200:
            logger.warning("clef %s returned HTTP %d", self.model, status)
            return None
        decision = parse_answer(body, question, latency_s)
        if decision is not None:
            _record(decision)
        return decision

    async def decide(self, state: str, question: ClefChoice | ClefScore) -> ClefDecision | None:
        """Ask one question asynchronously.

        Args:
            state: The situation to decide about (e.g. the user query).
            question: The question.

        Returns:
            The decision, or None on any failure.

        """
        from beagle.core.transports import active

        payload = self._request(state, question)
        async with _async_slots():
            client = active().async_client(base_url=self.host, timeout=self.TIMEOUT_S)
            try:
                for attempt in (1, 2):
                    start = time.monotonic()
                    try:
                        resp = await client.post(
                            "/v1/systemone", json=payload, headers=self._headers()
                        )
                    except _TRANSPORT_ERRORS as exc:
                        logger.warning("clef %s request failed: %s", self.model, type(exc).__name__)
                        return None
                    if resp.status_code in _RETRY_STATUSES and attempt == 1:
                        await asyncio.sleep(_JITTER.uniform(1.0, 2.0))
                        continue
                    decision = self._handle(
                        resp.status_code, _json_or_none(resp), question, time.monotonic() - start
                    )
                    if decision is not None:
                        await _record_cost(decision)
                    return decision
                return None
            finally:
                await client.aclose()

    def decide_sync(self, state: str, question: ClefChoice | ClefScore) -> ClefDecision | None:
        """Ask one question synchronously. Same contract as :meth:`decide`.

        Args:
            state: The situation to decide about.
            question: The question.

        Returns:
            The decision, or None on any failure.

        """
        from beagle.core.transports import active

        payload = self._request(state, question)
        with (
            _SYNC_SLOTS,
            active().sync_client(base_url=self.host, timeout=self.TIMEOUT_S) as client,
        ):
            for attempt in (1, 2):
                start = time.monotonic()
                try:
                    resp = client.post("/v1/systemone", json=payload, headers=self._headers())
                except _TRANSPORT_ERRORS as exc:
                    logger.warning("clef %s request failed: %s", self.model, type(exc).__name__)
                    return None
                if resp.status_code in _RETRY_STATUSES and attempt == 1:
                    time.sleep(_JITTER.uniform(1.0, 2.0))
                    continue
                return self._handle(
                    resp.status_code, _json_or_none(resp), question, time.monotonic() - start
                )
        return None


def _json_or_none(resp: Any) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


async def _record_cost(decision: ClefDecision) -> None:
    """Record billed input tokens with the cost tracker. Never raises.

    Only the async path records cost: CostTracker.record_usage is async.
    """
    if not decision.input_tokens:
        return
    try:
        from beagle.cost_tracker import get_cost_tracker

        await get_cost_tracker().record_usage(
            input_tokens=decision.input_tokens, output_tokens=0, model=decision.model
        )
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.warning("clef cost not recorded", exc_info=True)


def _record(decision: ClefDecision) -> None:
    """Record latency and, when billed, token usage. Never raises."""
    try:
        from beagle.infrastructure.mcp_common import record_metric

        record_metric("clef_decide", decision.latency_s, success=True)
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("clef metric not recorded", exc_info=True)
