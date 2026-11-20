"""Provider host resolution for the direct LLM client (H2).

<invariant>
DirectLLMClient with no explicit host must talk to the ollama_cloud
provider's base_url from providers.toml. Before this fix the host was "",
so every request had no scheme and failed.
</invariant>
"""

from __future__ import annotations

import pytest

from beagle.bridges.llm_direct import DirectLLMClient
from beagle.config import registry
from beagle.config.registry import provider_host


@pytest.fixture(autouse=True)
def _fresh_registry() -> None:
    registry.reload_registry()


def test_provider_host_reads_providers_toml() -> None:
    assert provider_host("ollama_cloud") == "https://ollama.com"


def test_direct_client_defaults_to_provider_host() -> None:
    client = DirectLLMClient(model="m")
    assert client.host == "https://ollama.com"


def test_explicit_host_wins() -> None:
    client = DirectLLMClient(model="m", host="http://127.0.0.1:11434")
    assert client.host == "http://127.0.0.1:11434"


def test_unknown_provider_raises() -> None:
    with pytest.raises(KeyError):
        provider_host("nope")
