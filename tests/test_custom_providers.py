"""Named custom endpoints are OpenAI-compatible vendors with their own keys."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall.config import Config, ConfigError, is_custom_vendor
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError, next_step
from freefall.safety.egress import is_local

MSGS = [Message("system", "sys"), Message("user", "do it")]


def sse(events) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http, "client", lambda base_url="": client)
        return seen

    return install


def collect(provider):
    async def go():
        return [chunk async for chunk in provider.stream(MSGS, max_tokens=50)]

    return asyncio.run(go())


def configured(monkeypatch, vendor: str = "custom-test-a1b2c3") -> Config:
    monkeypatch.setenv(f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL", "https://gateway.example.com/v1")
    monkeypatch.setenv("MY_CUSTOM_KEY", "secret-key")
    cfg = Config()
    cfg.set_key_env(vendor, "MY_CUSTOM_KEY")
    return cfg


def test_custom_vendor_routes_through_openai_compatible(mock, monkeypatch):
    seen = mock(lambda request: sse([{"choices": [{"delta": {"content": "hello\n"}}]}]))
    cfg = configured(monkeypatch)
    assert is_custom_vendor("custom-test-a1b2c3")
    assert not is_custom_vendor("someco")
    provider = get_provider("custom-test-a1b2c3:my-model", cfg)
    assert provider.vendor == "custom-test-a1b2c3"
    assert provider.name == "custom-test-a1b2c3:my-model"
    assert collect(provider) == ["hello\n"]
    request = seen[0]
    assert str(request.url) == "https://gateway.example.com/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer secret-key"
    body = json.loads(request.content)
    assert body["model"] == "my-model" and body["stream"] is True


def test_custom_vendor_never_falls_back_to_generic_compatible_key(mock, monkeypatch):
    seen = mock(lambda request: sse([{"choices": [{"delta": {"content": "should not happen"}}]}]))
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "generic-key")
    monkeypatch.setenv("FREEFALL_CUSTOM_TEST_A1B2C3_BASE_URL", "https://gateway.example.com/v1")
    cfg = Config()
    provider = get_provider("custom-test-a1b2c3:my-model", cfg)
    with pytest.raises(ProviderError, match="API key"):
        collect(provider)
    assert seen == []


def test_custom_missing_key_names_the_configured_env_var(monkeypatch):
    monkeypatch.setenv("FREEFALL_CUSTOM_TEST_A1B2C3_BASE_URL", "https://gateway.example.com/v1")
    monkeypatch.delenv("MY_CUSTOM_KEY", raising=False)
    cfg = Config()
    cfg.set_key_env("custom-test-a1b2c3", "MY_CUSTOM_KEY")
    provider = get_provider("custom-test-a1b2c3:my-model", cfg)
    with pytest.raises(ProviderError, match="MY_CUSTOM_KEY"):
        collect(provider)


def test_custom_base_url_uses_existing_cleartext_rule(monkeypatch):
    monkeypatch.setenv("FREEFALL_CUSTOM_TEST_A1B2C3_BASE_URL", "http://gateway.example.com/v1")
    monkeypatch.setenv("MY_CUSTOM_KEY", "secret-key")
    cfg = Config()
    cfg.set_key_env("custom-test-a1b2c3", "MY_CUSTOM_KEY")
    with pytest.raises(ValueError, match="cleartext"):
        get_provider("custom-test-a1b2c3:my-model", cfg)


def test_unknown_vendor_is_still_refused():
    with pytest.raises(ConfigError, match="unknown provider vendor"):
        get_provider("someco:model", Config())


def test_model_not_supported_gets_a_next_step():
    exc = ProviderError("HTTP 400 from gateway: model not found", status=400)
    assert next_step(exc) == "Pick a model this endpoint supports in Settings > Models, or check the Model ID."
    assert next_step(ProviderError("HTTP 400 from gateway", status=400)) is None


def test_custom_endpoint_egress_is_local_only_loopback(monkeypatch):
    vendor = "custom-test-a1b2c3"
    base = f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL"
    cfg = Config()
    monkeypatch.setenv(base, "http://127.0.0.1:9000/v1")
    assert is_local("provider", f"{vendor}:model", cfg) is True
    monkeypatch.setenv(base, "https://gateway.example.com/v1")
    assert is_local("provider", f"{vendor}:model", cfg) is False


def test_serve_accepts_custom_key_env(tmp_path, monkeypatch):
    from freefall.cli import _config_from_args, build_parser

    config = tmp_path / "freefall.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    args = build_parser().parse_args(
        [
            "serve",
            "--config",
            str(config),
            "--provider",
            "custom-test-a1b2c3:my-model",
            "--key-env",
            "custom-test-a1b2c3=MY_CUSTOM_KEY",
            "--decider",
            "local",
            "--port",
            "0",
        ]
    )
    cfg = _config_from_args(args)
    assert cfg.provider == "custom-test-a1b2c3:my-model"
    assert cfg.key_envs["custom-test-a1b2c3"] == ["MY_CUSTOM_KEY"]
