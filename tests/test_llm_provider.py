from dataclasses import FrozenInstanceError
import sys
from unittest.mock import Mock

import pytest

from pr_risk.llm_provider import (
    LLMConfigurationError,
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderRequest,
    create_provider,
    validate_provider_config,
)


def test_provider_config_hides_api_key_in_repr_and_is_immutable():
    config = ProviderConfig(api_key="sk-super-secret-token-123456")

    assert "sk-super-secret-token-123456" not in repr(config)
    with pytest.raises(FrozenInstanceError):
        config.model = "other"  # type: ignore[misc]


def test_provider_config_from_env_reads_pr_risk_and_openai_fallbacks(monkeypatch):
    monkeypatch.delenv("PR_RISK_LLM_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fallback-key-123456")
    monkeypatch.setenv("PR_RISK_LLM_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("PR_RISK_LLM_TIMEOUT", "15")
    monkeypatch.setenv("PR_RISK_LLM_MAX_TOKENS", "450")

    config = ProviderConfig.from_env()
    assert config.api_key == "sk-fallback-key-123456"
    assert config.model == "gpt-4.1-mini"
    assert config.timeout_seconds == 15.0
    assert config.max_output_tokens == 450

    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-primary-key-987654")
    assert ProviderConfig.from_env().api_key == "sk-primary-key-987654"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"provider": "unknown"},
        {"model": "   "},
        {"timeout_seconds": 0},
        {"timeout_seconds": -5},
        {"timeout_seconds": 121},
        {"timeout_seconds": True},
        {"timeout_seconds": float("nan")},
        {"max_output_tokens": 0},
        {"max_output_tokens": 2001},
        {"max_output_tokens": False},
        {"max_input_chars": 100},
        {"max_input_chars": 50_001},
        {"base_url": "http://api.openai.com/v1"},
        {"base_url": "https://user:pass@api.openai.com/v1"},
        {"base_url": "ftp://example.com"},
    ],
)
def test_validate_provider_config_rejects_invalid_settings(kwargs):
    with pytest.raises(LLMConfigurationError):
        validate_provider_config(ProviderConfig(**kwargs))


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.openai.com/v1",
        "http://localhost:11434/v1",
        "http://127.0.0.1:8000/v1",
        "http://[::1]:8000/v1",
    ],
)
def test_validate_provider_config_accepts_https_and_loopback_http(base_url):
    config = validate_provider_config(ProviderConfig(base_url=base_url))
    assert config.base_url == base_url


def test_openai_provider_requires_api_key():
    with pytest.raises(LLMConfigurationError, match="Missing LLM API key"):
        OpenAICompatibleProvider(ProviderConfig(api_key=None))


def test_openai_provider_sends_zero_tool_json_request_and_extracts_content():
    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": '{"executive_summary":"ok"}',
                        }
                    }
                ]
            }

    class FakeHttpClient:
        def post(self, url, *, headers, json, timeout):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            captured["timeout"] = timeout
            return FakeResponse()

    provider = create_provider(
        ProviderConfig(
            provider="openai",
            model="gpt-4o-mini",
            api_key="sk-test-key-000000000000",
            base_url="https://api.openai.com/v1/",
        ),
        http_client=FakeHttpClient(),
    )
    response = provider.complete(
        ProviderRequest(
            system_prompt="sys",
            user_prompt="usr",
            timeout_seconds=12.5,
            max_output_tokens=300,
        )
    )

    assert response.content == '{"executive_summary":"ok"}'
    assert response.provider == "openai"
    assert response.model == "gpt-4o-mini"
    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["timeout"] == 12.5
    assert captured["json"]["max_tokens"] == 300
    assert captured["json"]["temperature"] == 0
    assert captured["json"]["response_format"] == {"type": "json_object"}
    assert "tools" not in captured["json"]
    assert "functions" not in captured["json"]


def test_openai_provider_maps_timeout_and_http_errors_without_leaking_api_key():
    secret_key = "sk-secret-value-never-echo-999999"

    class TimeoutClient:
        def post(self, *args, **kwargs):
            raise TimeoutError("timed out")

    provider = OpenAICompatibleProvider(ProviderConfig(api_key=secret_key), http_client=TimeoutClient())
    with pytest.raises(LLMTimeoutError, match="timed out after 5s") as exc_info:
        provider.complete(ProviderRequest("sys", "usr", timeout_seconds=5, max_output_tokens=100))
    assert secret_key not in str(exc_info.value)

    class ErrorStatusClient:
        def post(self, *args, **kwargs):
            return Mock(status_code=401)

    provider2 = OpenAICompatibleProvider(ProviderConfig(api_key=secret_key), http_client=ErrorStatusClient())
    with pytest.raises(LLMProviderError, match="HTTP 401") as exc_info2:
        provider2.complete(ProviderRequest("sys", "usr", timeout_seconds=5, max_output_tokens=100))
    assert secret_key not in str(exc_info2.value)


def test_openai_provider_rejects_malformed_provider_payload():
    class BadPayloadClient:
        def post(self, *args, **kwargs):
            resp = Mock(status_code=200)
            resp.json.return_value = {"choices": [{"message": {"content": "   "}}]}
            return resp

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=BadPayloadClient(),
    )
    with pytest.raises(LLMResponseError, match="content is empty"):
        provider.complete(ProviderRequest("sys", "usr"))


def test_openai_provider_reports_missing_optional_httpx_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "httpx", None)
    provider = OpenAICompatibleProvider(ProviderConfig(api_key="sk-test-key-000000000000"))

    with pytest.raises(LLMProviderError, match=r"pr-risk\[llm\]"):
        provider.complete(ProviderRequest("sys", "usr"))
