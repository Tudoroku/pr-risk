import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import FrozenInstanceError
import sys
import time
from unittest.mock import Mock

import pytest

from pr_risk import llm_provider
from pr_risk.llm_provider import (
    DEFAULT_OPENAI_BASE_URL,
    LLMConfigurationError,
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
    MAX_RESPONSE_BYTES,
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


def test_provider_config_from_env_uses_openai_key_only_for_official_endpoint(monkeypatch):
    monkeypatch.delenv("PR_RISK_LLM_API_KEY", raising=False)
    monkeypatch.delenv("PR_RISK_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-openai-key-123456")
    monkeypatch.setenv("PR_RISK_LLM_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("PR_RISK_LLM_TIMEOUT", "15")
    monkeypatch.setenv("PR_RISK_LLM_MAX_TOKENS", "450")

    # Official OpenAI endpoint falls back to OPENAI_API_KEY
    official = ProviderConfig.from_env()
    assert official.base_url == DEFAULT_OPENAI_BASE_URL
    assert official.api_key == "sk-official-openai-key-123456"
    assert official.model == "gpt-4.1-mini"
    assert official.timeout_seconds == 15.0
    assert official.max_output_tokens == 450

    # Custom endpoint MUST NOT automatically receive OPENAI_API_KEY
    custom = ProviderConfig.from_env(base_url="https://proxy.example.com/v1")
    assert custom.api_key is None
    with pytest.raises(LLMConfigurationError, match="PR_RISK_LLM_API_KEY for custom endpoints"):
        OpenAICompatibleProvider(custom)

    # Loopback endpoint also refuses automatic OPENAI_API_KEY forwarding
    local = ProviderConfig.from_env(base_url="http://localhost:11434/v1")
    assert local.api_key is None

    # Explicit PR_RISK_LLM_API_KEY works for custom endpoints and beats OPENAI_API_KEY
    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-custom-key-987654")
    custom_with_key = ProviderConfig.from_env(base_url="https://proxy.example.com/v1")
    assert custom_with_key.api_key == "sk-custom-key-987654"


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


def test_openai_provider_enforces_configured_resource_limits():
    client = Mock()
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            api_key="sk-test-key-000000000000",
            timeout_seconds=5.0,
            max_output_tokens=100,
            max_input_chars=600,
        ),
        http_client=client,
    )

    with pytest.raises(LLMConfigurationError, match="timeout_seconds.*exceeds configured"):
        provider.complete(ProviderRequest("sys", "usr", timeout_seconds=10.0, max_output_tokens=50))

    with pytest.raises(LLMConfigurationError, match="max_output_tokens.*exceeds configured"):
        provider.complete(ProviderRequest("sys", "usr", timeout_seconds=5.0, max_output_tokens=200))

    with pytest.raises(LLMConfigurationError, match="max_input_chars"):
        provider.complete(ProviderRequest("sys", "x" * 601, timeout_seconds=5.0, max_output_tokens=50))

    client.post.assert_not_called()
    client.stream.assert_not_called()


def test_openai_provider_sends_zero_tool_json_request_and_inherits_config_limits():
    captured = {}

    class FakeResponse:
        status_code = 200
        headers = {}
        content = b'{"choices":[{"message":{"content":"{\\"executive_summary\\":\\"ok\\"}"}}]}'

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
            timeout_seconds=12.5,
            max_output_tokens=300,
        ),
        http_client=FakeHttpClient(),
    )
    response = provider.complete(ProviderRequest(system_prompt="sys", user_prompt="usr"))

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


def test_openai_provider_enforces_hard_wall_clock_deadline_on_slow_stream(monkeypatch):
    clock = iter([100.0, 102.0, 106.0])
    monkeypatch.setattr(llm_provider.time, "monotonic", lambda: next(clock))
    chunks_consumed = 0

    class SlowStreamResponse:
        status_code = 200
        headers = {}

        def iter_bytes(self):
            nonlocal chunks_consumed
            for part in (b'{"choices":', b'[{"message":', b'{"content":"late"}}]}'):
                chunks_consumed += 1
                yield part

    class SlowStreamClient:
        @contextmanager
        def stream(self, method, url, *, headers, json, timeout):
            yield SlowStreamResponse()

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000", timeout_seconds=5.0),
        http_client=SlowStreamClient(),
    )

    with pytest.raises(LLMTimeoutError, match="exceeded total deadline of 5s"):
        provider.complete(ProviderRequest("sys", "usr"))

    assert chunks_consumed == 2


def test_openai_provider_aborts_oversized_streaming_http_body_mid_stream():
    chunks_consumed = 0

    class HugeStreamResponse:
        status_code = 200
        headers = {}

        def iter_bytes(self):
            nonlocal chunks_consumed
            for _ in range(100):
                chunks_consumed += 1
                yield b"a" * 16_384

    class HugeStreamClient:
        @contextmanager
        def stream(self, method, url, *, headers, json, timeout):
            yield HugeStreamResponse()

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=HugeStreamClient(),
    )

    with pytest.raises(LLMResponseError, match=f"exceeds maximum size \\({MAX_RESPONSE_BYTES} bytes\\)"):
        provider.complete(ProviderRequest("sys", "usr"))

    # Stopped immediately after crossing 64 KiB (5 * 16 KiB = 80 KiB), never read all 100 chunks.
    assert chunks_consumed == 5


def test_openai_provider_rejects_oversized_content_length_before_reading():
    iter_called = False

    class OversizedHeaderResponse:
        status_code = 200
        headers = {"Content-Length": str(MAX_RESPONSE_BYTES + 1)}

        def iter_bytes(self):
            nonlocal iter_called
            iter_called = True
            yield b"{}"

    class HeaderClient:
        @contextmanager
        def stream(self, method, url, *, headers, json, timeout):
            yield OversizedHeaderResponse()

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=HeaderClient(),
    )

    with pytest.raises(LLMResponseError, match="exceeds maximum size"):
        provider.complete(ProviderRequest("sys", "usr"))

    assert not iter_called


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
            resp = Mock(status_code=200, headers={}, content=b'{"choices":[{"message":{"content":"   "}}]}')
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


def test_openai_provider_interrupts_blocking_async_stream_at_deadline():
    cancelled = False

    class BlockingAsyncResponse:
        status_code = 200
        headers = {}

        async def aiter_bytes(self):
            nonlocal cancelled
            yield b'{"choices":'
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled = True
                raise
            yield b"[]}"

    class BlockingAsyncClient:
        @asynccontextmanager
        async def astream(self, method, url, *, headers, json, timeout):
            yield BlockingAsyncResponse()

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000", timeout_seconds=0.05),
        http_client=BlockingAsyncClient(),
    )

    start = time.monotonic()
    with pytest.raises(LLMTimeoutError, match="exceeded total deadline"):
        provider.complete(ProviderRequest("sys", "usr"))
    elapsed = time.monotonic() - start

    assert cancelled is True
    assert elapsed < 1.0


def test_openai_provider_converts_json_recursion_error(monkeypatch):
    def _raise_recursion_error(_raw: str):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(llm_provider.json, "loads", _raise_recursion_error)

    class SimpleJsonClient:
        def post(self, *args, **kwargs):
            return Mock(status_code=200, headers={}, content=b'{"choices":[]}')

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=SimpleJsonClient(),
    )

    with pytest.raises(LLMResponseError, match="invalid JSON") as exc_info:
        provider.complete(ProviderRequest("sys", "usr"))
    assert isinstance(exc_info.value.__cause__, RecursionError)


def test_openai_provider_rejects_deeply_nested_json_array_payload():
    nested_body = b"[" * 5000 + b"]" * 5000

    class NestedJsonClient:
        def post(self, *args, **kwargs):
            return Mock(status_code=200, headers={}, content=nested_body)

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=NestedJsonClient(),
    )

    with pytest.raises(LLMResponseError):
        provider.complete(ProviderRequest("sys", "usr"))


def test_openai_provider_rejects_unpaired_unicode_surrogates():
    surrogate_body = b'{"choices":[{"message":{"content":"bad \\ud800 surrogate"}}]}'

    class SurrogateJsonClient:
        def post(self, *args, **kwargs):
            return Mock(status_code=200, headers={}, content=surrogate_body)

    provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000"),
        http_client=SurrogateJsonClient(),
    )

    with pytest.raises(LLMResponseError, match="invalid Unicode"):
        provider.complete(ProviderRequest("sys", "usr"))


def test_openai_provider_real_httpx_mock_transport_success_timeout_and_oversized_body(monkeypatch):
    httpx = pytest.importorskip("httpx")
    import json as json_lib

    real_async_client = httpx.AsyncClient
    captured_requests: list[tuple[str, dict[str, str], dict[str, object]]] = []

    def _patch_async_client(handler):
        transport = httpx.MockTransport(handler)

        def _client_factory(*args, **kwargs):
            kwargs["transport"] = transport
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", _client_factory)

    # 1. Successful zero-tool request over real httpx.AsyncClient + MockTransport
    async def ok_handler(request):
        body = json_lib.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), dict(request.headers), body))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"executive_summary":"ok"}'}}]},
        )

    _patch_async_client(ok_handler)
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            api_key="sk-test-key-000000000000",
            model="gpt-4o-mini",
            timeout_seconds=5.0,
            max_output_tokens=200,
            max_input_chars=2000,
        )
    )
    response = provider.complete(ProviderRequest("sys prompt", "usr prompt"))
    assert response.content == '{"executive_summary":"ok"}'
    assert response.provider == "openai"
    assert response.model == "gpt-4o-mini"
    assert len(captured_requests) == 1
    url, headers, payload = captured_requests[0]
    assert url == f"{DEFAULT_OPENAI_BASE_URL}/chat/completions"
    assert headers.get("authorization") == "Bearer sk-test-key-000000000000"
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 200
    assert "tools" not in payload
    assert "functions" not in payload

    # 2. Enclosing asyncio.wait_for deadline cancels slow real httpx stream
    cancelled = False

    class SlowByteStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal cancelled
            yield b'{"choices":'
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled = True
                raise
            yield b"[]}"

    async def slow_handler(request):
        return httpx.Response(200, stream=SlowByteStream())

    _patch_async_client(slow_handler)
    fast_timeout_provider = OpenAICompatibleProvider(
        ProviderConfig(api_key="sk-test-key-000000000000", timeout_seconds=0.05)
    )
    start = time.monotonic()
    with pytest.raises(LLMTimeoutError, match="exceeded total deadline"):
        fast_timeout_provider.complete(ProviderRequest("sys", "usr"))
    elapsed = time.monotonic() - start
    assert cancelled is True
    assert elapsed < 1.0

    # 3. Oversized streaming HTTP body aborts mid-stream over real httpx.AsyncClient
    chunks_yielded = 0

    class OversizedByteStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal chunks_yielded
            for _ in range(10):
                chunks_yielded += 1
                yield b"x" * 16_384

    async def oversized_handler(request):
        return httpx.Response(200, stream=OversizedByteStream())

    _patch_async_client(oversized_handler)
    with pytest.raises(LLMResponseError, match="exceeds maximum size"):
        provider.complete(ProviderRequest("sys", "usr"))
    assert chunks_yielded < 10
