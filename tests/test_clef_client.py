"""ClefClient contract tests against recorded /v1/systemone fixtures (WP-6)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from beagle.bridges import clef_client
from beagle.bridges.clef_client import ClefChoice, ClefClient, ClefScore

FIXTURES = Path(__file__).parent / "fixtures" / "clef"
CHOICE = json.loads((FIXTURES / "systemone_choice.json").read_text(encoding="utf-8"))
SCORE = json.loads((FIXTURES / "systemone_score.json").read_text(encoding="utf-8"))

Q_CHOICE = ClefChoice(
    "workflow",
    "Which workflow should handle this request?",
    dict(CHOICE["request"]["questions"]["workflow"]["criteria"]),
)
Q_SCORE = ClefScore(
    "complexity", "How complex is this software task?", ["trivial", "simple", "normal", "complex"]
)


class _Resp:
    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> Any:
        return self._body


class _FakeTransport:
    """Replays a scripted list of responses (or exceptions) and records requests."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []

    def _next(self, url: str, json: Any, headers: dict[str, str]) -> _Resp:
        self.requests.append({"url": url, "json": json, "headers": headers})
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def async_client(self, **_: Any) -> Any:
        outer = self

        class _A:
            async def post(self, url: str, json: Any, headers: dict[str, str]) -> _Resp:
                return outer._next(url, json, headers)

            async def aclose(self) -> None:
                return None

        return _A()

    def sync_client(self, **_: Any) -> Any:
        outer = self

        class _S:
            def __enter__(self) -> _S:
                return self

            def __exit__(self, *_: object) -> None:
                return None

            def post(self, url: str, json: Any, headers: dict[str, str]) -> _Resp:
                return outer._next(url, json, headers)

        return _S()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(script: list[Any]) -> _FakeTransport:
        t = _FakeTransport(script)
        monkeypatch.setattr("beagle.core.transports.active", lambda: t)
        monkeypatch.setattr("beagle.secrets_loader.load_secret", lambda _k: "test-key")
        monkeypatch.setattr(clef_client._JITTER, "uniform", lambda _a, _b: 0.0)
        return t

    return install


def _client() -> ClefClient:
    return ClefClient(model="clef")


@pytest.mark.asyncio
async def test_choice_200_parses_fixture(fake: Any) -> None:
    fake([_Resp(200, CHOICE["response"])])
    d = await _client().decide("q", Q_CHOICE)
    assert d is not None
    ans = CHOICE["response"]["answers"]["workflow"]
    assert d.chosen == ans["choice"]
    assert d.confidence == ans["confidence"]
    assert d.input_tokens == CHOICE["response"]["usage"]["input_tokens"]


@pytest.mark.asyncio
async def test_score_maps_legend_to_level(fake: Any) -> None:
    fake([_Resp(200, SCORE["response"])])
    d = await _client().decide("q", Q_SCORE)
    assert d is not None
    assert d.chosen == "simple"
    assert set(d.probabilities) == {"trivial", "simple", "normal", "complex"}


@pytest.mark.asyncio
async def test_429_then_200_retries_once(fake: Any) -> None:
    t = fake([_Resp(429, {}), _Resp(200, CHOICE["response"])])
    assert await _client().decide("q", Q_CHOICE) is not None
    assert len(t.requests) == 2


@pytest.mark.asyncio
async def test_429_twice_gives_none(fake: Any) -> None:
    t = fake([_Resp(429, {}), _Resp(429, {})])
    assert await _client().decide("q", Q_CHOICE) is None
    assert len(t.requests) == 2


@pytest.mark.asyncio
async def test_500_gives_none_without_retry(fake: Any) -> None:
    t = fake([_Resp(500, {"error": "boom"})])
    assert await _client().decide("q", Q_CHOICE) is None
    assert len(t.requests) == 1


@pytest.mark.asyncio
async def test_timeout_gives_none(fake: Any) -> None:
    fake([httpx.ReadTimeout("slow")])
    assert await _client().decide("q", Q_CHOICE) is None


@pytest.mark.asyncio
async def test_option_not_offered_gives_none(fake: Any) -> None:
    body = json.loads(json.dumps(CHOICE["response"]))
    body["answers"]["workflow"]["choice"] = "made_up"
    fake([_Resp(200, body)])
    assert await _client().decide("q", Q_CHOICE) is None


@pytest.mark.asyncio
async def test_request_body_has_model_and_no_key(fake: Any) -> None:
    t = fake([_Resp(200, CHOICE["response"])])
    await _client().decide("q", Q_CHOICE)
    req = t.requests[0]
    assert req["url"] == "/v1/systemone"
    assert req["json"]["model"] == "clef"
    assert "test-key" not in json.dumps(req["json"])
    assert req["headers"]["Authorization"] == "Bearer test-key"


@pytest.mark.asyncio
async def test_sync_and_async_agree(fake: Any) -> None:
    fake([_Resp(200, CHOICE["response"]), _Resp(200, CHOICE["response"])])
    a = await _client().decide("q", Q_CHOICE)
    s = _client().decide_sync("q", Q_CHOICE)
    assert a is not None and s is not None
    assert (a.chosen, a.probabilities) == (s.chosen, s.probabilities)


def test_default_model_is_router_role() -> None:
    from beagle.config import registry

    registry.reload_registry()
    assert ClefClient().model == registry.resolve_model("router") == "clef"
