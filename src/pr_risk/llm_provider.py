from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import importlib.util
import inspect
import json
import math
import os
import sys
import time
from typing import Any, Protocol
from urllib.parse import urlparse


SUPPORTED_PROVIDERS = ("openai",)
DEFAULT_PROVIDER = "openai"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_OUTPUT_TOKENS = 600
MAX_OUTPUT_TOKENS_LIMIT = 2000
DEFAULT_MAX_INPUT_CHARS = 12_000
MIN_INPUT_CHARS_LIMIT = 500
MAX_INPUT_CHARS_LIMIT = 50_000
MAX_RESPONSE_BYTES = 65_536
MAX_RESPONSE_CHARS = 16_000
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LLMError(Exception):
    """Base error for optional LLM evidence summaries."""


class LLMConfigurationError(LLMError):
    """Raised when LLM provider configuration or limits are invalid."""


class LLMProviderError(LLMError):
    """Raised when the LLM provider fails or is unavailable."""


class LLMTimeoutError(LLMProviderError):
    """Raised when an LLM provider request exceeds its total deadline."""


class LLMResponseError(LLMError):
    """Raised when an LLM provider returns malformed, oversized, or invalid structured output."""


@dataclass(frozen=True)
class ProviderConfig:
    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_OPENAI_MODEL
    api_key: str | None = field(default=None, repr=False)
    base_url: str = DEFAULT_OPENAI_BASE_URL
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS

    @classmethod
    def from_env(
        cls,
        *,
        provider: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        max_output_tokens: int | None = None,
        max_input_chars: int | None = None,
    ) -> ProviderConfig:
        env_provider = os.environ.get("PR_RISK_LLM_PROVIDER", DEFAULT_PROVIDER).strip() or DEFAULT_PROVIDER
        env_model = os.environ.get("PR_RISK_LLM_MODEL", DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL
        env_base_url = os.environ.get("PR_RISK_LLM_BASE_URL", DEFAULT_OPENAI_BASE_URL).strip() or DEFAULT_OPENAI_BASE_URL

        resolved_provider = (provider or env_provider).strip()
        resolved_base_url = validate_base_url((base_url or env_base_url).strip())

        # Only fall back to OPENAI_API_KEY for the official OpenAI endpoint so an
        # OpenAI credential is never forwarded automatically to a third-party URL.
        primary_key = (os.environ.get("PR_RISK_LLM_API_KEY") or "").strip()
        if primary_key:
            api_key: str | None = primary_key
        elif resolved_provider == "openai" and resolved_base_url == DEFAULT_OPENAI_BASE_URL:
            api_key = (os.environ.get("OPENAI_API_KEY") or "").strip() or None
        else:
            api_key = None

        resolved_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else _parse_env_float("PR_RISK_LLM_TIMEOUT", DEFAULT_TIMEOUT_SECONDS)
        )
        resolved_max_tokens = (
            max_output_tokens
            if max_output_tokens is not None
            else _parse_env_int("PR_RISK_LLM_MAX_TOKENS", DEFAULT_MAX_OUTPUT_TOKENS)
        )
        resolved_max_input = (
            max_input_chars
            if max_input_chars is not None
            else _parse_env_int("PR_RISK_LLM_MAX_INPUT_CHARS", DEFAULT_MAX_INPUT_CHARS)
        )

        config = cls(
            provider=resolved_provider,
            model=(model or env_model).strip(),
            api_key=api_key,
            base_url=resolved_base_url,
            timeout_seconds=resolved_timeout,
            max_output_tokens=resolved_max_tokens,
            max_input_chars=resolved_max_input,
        )
        return validate_provider_config(config)


@dataclass(frozen=True)
class ProviderRequest:
    system_prompt: str
    user_prompt: str
    timeout_seconds: float | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ProviderResponse:
    content: str
    provider: str
    model: str


class SummaryProvider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def complete(self, request: ProviderRequest) -> ProviderResponse: ...


def validate_timeout(timeout_seconds: float) -> float:
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
        raise LLMConfigurationError("timeout_seconds must be a positive number")
    value = float(timeout_seconds)
    if not math.isfinite(value) or value <= 0 or value > MAX_TIMEOUT_SECONDS:
        raise LLMConfigurationError(
            f"timeout_seconds must be between 0 and {MAX_TIMEOUT_SECONDS:g} seconds"
        )
    return value


def validate_max_output_tokens(max_output_tokens: int) -> int:
    if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int):
        raise LLMConfigurationError("max_output_tokens must be an integer")
    if max_output_tokens < 1 or max_output_tokens > MAX_OUTPUT_TOKENS_LIMIT:
        raise LLMConfigurationError(
            f"max_output_tokens must be between 1 and {MAX_OUTPUT_TOKENS_LIMIT}"
        )
    return max_output_tokens


def validate_max_input_chars(max_input_chars: int) -> int:
    if isinstance(max_input_chars, bool) or not isinstance(max_input_chars, int):
        raise LLMConfigurationError("max_input_chars must be an integer")
    if max_input_chars < MIN_INPUT_CHARS_LIMIT or max_input_chars > MAX_INPUT_CHARS_LIMIT:
        raise LLMConfigurationError(
            f"max_input_chars must be between {MIN_INPUT_CHARS_LIMIT} and {MAX_INPUT_CHARS_LIMIT}"
        )
    return max_input_chars


def validate_base_url(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    try:
        parsed = urlparse(cleaned)
        username = parsed.username
        password = parsed.password
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise LLMConfigurationError("base_url is not a valid URL") from exc
    if username is not None or password is not None:
        raise LLMConfigurationError("base_url must not contain embedded credentials")
    if parsed.scheme == "https" and parsed.netloc:
        return cleaned
    if parsed.scheme == "http" and hostname in _LOOPBACK_HOSTS:
        return cleaned
    raise LLMConfigurationError(
        "base_url must use https:// (or http:// only for localhost/loopback endpoints)"
    )


def validate_provider_config(config: ProviderConfig) -> ProviderConfig:
    if config.provider not in SUPPORTED_PROVIDERS:
        allowed = ", ".join(SUPPORTED_PROVIDERS)
        raise LLMConfigurationError(f"Unsupported LLM provider '{config.provider}' (supported: {allowed})")
    if not isinstance(config.model, str) or not config.model.strip():
        raise LLMConfigurationError("model must be a non-empty string")
    try:
        config.model.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise LLMConfigurationError("model contains invalid Unicode (unpaired surrogate)") from exc
    validate_base_url(config.base_url)
    validate_timeout(config.timeout_seconds)
    validate_max_output_tokens(config.max_output_tokens)
    validate_max_input_chars(config.max_input_chars)
    return config


class OpenAICompatibleProvider:
    """Minimal, zero-tool OpenAI-compatible Chat Completions provider."""

    def __init__(self, config: ProviderConfig, *, http_client: Any = None) -> None:
        validated = validate_provider_config(config)
        self._base_url = validate_base_url(validated.base_url)
        if not validated.api_key or not validated.api_key.strip():
            if self._base_url == DEFAULT_OPENAI_BASE_URL:
                raise LLMConfigurationError(
                    "Missing LLM API key (set PR_RISK_LLM_API_KEY or OPENAI_API_KEY)"
                )
            raise LLMConfigurationError(
                "Missing LLM API key (set PR_RISK_LLM_API_KEY for custom endpoints)"
            )
        self._config = validated
        self._http_client = http_client

    @property
    def name(self) -> str:
        return self._config.provider

    @property
    def model(self) -> str:
        return self._config.model

    @property
    def config(self) -> ProviderConfig:
        return self._config

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        timeout = self._resolve_request_timeout(request.timeout_seconds)
        max_tokens = self._resolve_request_max_tokens(request.max_output_tokens)
        if len(request.user_prompt) > self._config.max_input_chars:
            raise LLMConfigurationError(
                f"request user_prompt ({len(request.user_prompt)} chars) exceeds configured "
                f"provider max_input_chars ({self._config.max_input_chars})"
            )

        endpoint = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._config.api_key}",
            "Content-Type": "application/json",
        }
        # Explicitly zero tools/functions: the LLM cannot invoke any commands or tools.
        payload = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }

        body = self._post_json(endpoint=endpoint, headers=headers, payload=payload, timeout=timeout)
        content = _extract_chat_content(body)
        return ProviderResponse(content=content, provider=self.name, model=self.model)

    def _resolve_request_timeout(self, requested: float | None) -> float:
        if requested is None:
            return self._config.timeout_seconds
        validated = validate_timeout(requested)
        if validated > self._config.timeout_seconds:
            raise LLMConfigurationError(
                f"request timeout_seconds ({validated:g}) exceeds configured provider limit "
                f"({self._config.timeout_seconds:g})"
            )
        return validated

    def _resolve_request_max_tokens(self, requested: int | None) -> int:
        if requested is None:
            return self._config.max_output_tokens
        validated = validate_max_output_tokens(requested)
        if validated > self._config.max_output_tokens:
            raise LLMConfigurationError(
                f"request max_output_tokens ({validated}) exceeds configured provider limit "
                f"({self._config.max_output_tokens})"
            )
        return validated

    def _post_json(
        self,
        *,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
    ) -> dict[str, Any]:
        if self._http_client is None:
            try:
                import httpx
            except ImportError as exc:
                raise LLMProviderError(
                    "Optional dependency 'httpx' is required for LLM summaries. "
                    "Install with: pip install 'pr-risk[llm]'"
                ) from exc
            raw_bytes = self._run_async_with_deadline(
                self._read_httpx_async_stream(
                    httpx_module=httpx,
                    endpoint=endpoint,
                    headers=headers,
                    payload=payload,
                    timeout=timeout,
                ),
                timeout=timeout,
                timeout_exc_types=(TimeoutError, asyncio.TimeoutError, httpx.TimeoutException),
            )
            return _parse_json_body_bytes(raw_bytes)

        client = self._http_client
        if hasattr(client, "astream"):
            raw_bytes = self._run_async_with_deadline(
                self._read_injected_async_stream(
                    client=client,
                    endpoint=endpoint,
                    headers=headers,
                    payload=payload,
                    timeout=timeout,
                ),
                timeout=timeout,
                timeout_exc_types=(TimeoutError, asyncio.TimeoutError),
            )
            return _parse_json_body_bytes(raw_bytes)

        # Injected synchronous clients use cooperative deadline enforcement.
        deadline = time.monotonic() + timeout
        if hasattr(client, "stream"):
            raw_bytes = self._read_streaming_response(
                client=client,
                endpoint=endpoint,
                headers=headers,
                payload=payload,
                timeout=timeout,
                deadline=deadline,
                timeout_exc_types=(TimeoutError,),
            )
            return _parse_json_body_bytes(raw_bytes)

        return self._read_non_streaming_response(
            client=client,
            endpoint=endpoint,
            headers=headers,
            payload=payload,
            timeout=timeout,
            deadline=deadline,
            timeout_exc_types=(TimeoutError,),
        )

    def _run_async_with_deadline(
        self,
        coro: Any,
        *,
        timeout: float,
        timeout_exc_types: tuple[type[BaseException], ...],
    ) -> bytes:
        async def _bounded() -> bytes:
            return await asyncio.wait_for(coro, timeout=timeout)

        try:
            return asyncio.run(_bounded())
        except LLMError:
            raise
        except timeout_exc_types as exc:
            raise LLMTimeoutError(
                f"LLM provider request exceeded total deadline of {timeout:g}s"
            ) from exc
        except Exception as exc:
            raise LLMProviderError(f"LLM provider request failed: {type(exc).__name__}") from exc

    async def _read_httpx_async_stream(
        self,
        *,
        httpx_module: Any,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
    ) -> bytes:
        async with httpx_module.AsyncClient(timeout=httpx_module.Timeout(timeout)) as client:
            async with client.stream("POST", endpoint, headers=headers, json=payload) as response:
                return await _consume_async_stream_response(response)

    async def _read_injected_async_stream(
        self,
        *,
        client: Any,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
    ) -> bytes:
        stream_cm = client.astream("POST", endpoint, headers=headers, json=payload, timeout=timeout)
        if inspect.isawaitable(stream_cm):
            stream_cm = await stream_cm
        async with stream_cm as response:
            return await _consume_async_stream_response(response)

    def _read_streaming_response(
        self,
        *,
        client: Any,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
        deadline: float,
        timeout_exc_types: tuple[type[BaseException], ...],
    ) -> bytes:
        try:
            with client.stream("POST", endpoint, headers=headers, json=payload, timeout=timeout) as response:
                _check_status_code(response)
                _check_content_length_header(response)

                chunks = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise LLMTimeoutError(
                            f"LLM provider request exceeded total deadline of {timeout:g}s"
                        )
                    if not isinstance(chunk, (bytes, bytearray)):
                        raise LLMResponseError("LLM provider stream yielded non-bytes chunk")
                    chunks.extend(chunk)
                    if len(chunks) > MAX_RESPONSE_BYTES:
                        raise LLMResponseError(
                            f"LLM provider HTTP body exceeds maximum size ({MAX_RESPONSE_BYTES} bytes)"
                        )
                if time.monotonic() > deadline:
                    raise LLMTimeoutError(
                        f"LLM provider request exceeded total deadline of {timeout:g}s"
                    )
                return bytes(chunks)
        except (LLMError,):
            raise
        except timeout_exc_types as exc:
            raise LLMTimeoutError(f"LLM provider request timed out after {timeout:g}s") from exc
        except Exception as exc:
            raise LLMProviderError(f"LLM provider request failed: {type(exc).__name__}") from exc

    def _read_non_streaming_response(
        self,
        *,
        client: Any,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
        deadline: float,
        timeout_exc_types: tuple[type[BaseException], ...],
    ) -> dict[str, Any]:
        try:
            response = client.post(endpoint, headers=headers, json=payload, timeout=timeout)
        except timeout_exc_types as exc:
            raise LLMTimeoutError(f"LLM provider request timed out after {timeout:g}s") from exc
        except Exception as exc:
            raise LLMProviderError(f"LLM provider request failed: {type(exc).__name__}") from exc

        if time.monotonic() > deadline:
            raise LLMTimeoutError(f"LLM provider request exceeded total deadline of {timeout:g}s")

        _check_status_code(response)
        _check_content_length_header(response)

        raw_content = getattr(response, "content", None)
        if isinstance(raw_content, (bytes, bytearray)):
            if len(raw_content) > MAX_RESPONSE_BYTES:
                raise LLMResponseError(
                    f"LLM provider HTTP body exceeds maximum size ({MAX_RESPONSE_BYTES} bytes)"
                )
            return _parse_json_body_bytes(bytes(raw_content))

        try:
            data = response.json()
        except Exception as exc:
            raise LLMResponseError("LLM provider returned non-JSON HTTP response") from exc

        if not isinstance(data, dict):
            raise LLMResponseError("LLM provider JSON response must be an object")
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(encoded) > MAX_RESPONSE_BYTES:
            raise LLMResponseError(
                f"LLM provider HTTP body exceeds maximum size ({MAX_RESPONSE_BYTES} bytes)"
            )
        return data


def create_provider(config: ProviderConfig, *, http_client: Any = None) -> SummaryProvider:
    validated = validate_provider_config(config)
    if validated.provider == "openai":
        return OpenAICompatibleProvider(validated, http_client=http_client)
    raise LLMConfigurationError(f"Unsupported LLM provider '{validated.provider}'")


@dataclass(frozen=True)
class ProviderReadiness:
    """Secret-free snapshot of optional LLM dependency and environment readiness."""

    httpx_installed: bool
    config_valid: bool
    api_key_configured: bool
    api_key_source: str | None = None
    provider: str | None = None
    model: str | None = None
    uses_default_endpoint: bool = True
    error: str | None = None


def check_provider_readiness() -> ProviderReadiness:
    """Inspect optional LLM dependency and environment config without network calls or secrets."""
    httpx_installed = _is_httpx_installed()
    try:
        config = ProviderConfig.from_env()
    except LLMConfigurationError as exc:
        return ProviderReadiness(
            httpx_installed=httpx_installed,
            config_valid=False,
            api_key_configured=False,
            error=str(exc),
        )

    uses_default = config.base_url == DEFAULT_OPENAI_BASE_URL
    has_primary = bool((os.environ.get("PR_RISK_LLM_API_KEY") or "").strip())
    has_openai_fallback = bool((os.environ.get("OPENAI_API_KEY") or "").strip())

    if has_primary:
        api_key_configured = True
        api_key_source: str | None = "PR_RISK_LLM_API_KEY"
    elif config.provider == "openai" and uses_default and has_openai_fallback:
        api_key_configured = True
        api_key_source = "OPENAI_API_KEY"
    else:
        api_key_configured = False
        api_key_source = None

    return ProviderReadiness(
        httpx_installed=httpx_installed,
        config_valid=True,
        api_key_configured=api_key_configured,
        api_key_source=api_key_source,
        provider=config.provider,
        model=config.model,
        uses_default_endpoint=uses_default,
        error=None,
    )


def _is_httpx_installed() -> bool:
    try:
        return importlib.util.find_spec("httpx") is not None
    except ValueError:
        return sys.modules.get("httpx") is not None
    except ImportError:
        return False


def _check_status_code(response: Any) -> None:
    status_code = getattr(response, "status_code", None)
    if not isinstance(status_code, int) or status_code < 200 or status_code >= 300:
        raise LLMProviderError(f"LLM provider returned HTTP {status_code}")


def _check_content_length_header(response: Any) -> None:
    headers_obj = getattr(response, "headers", None)
    if not isinstance(headers_obj, dict) and not hasattr(headers_obj, "get"):
        return
    raw_len = headers_obj.get("content-length") or headers_obj.get("Content-Length")
    if raw_len is None:
        return
    try:
        declared_size = int(raw_len)
    except (TypeError, ValueError):
        return
    if declared_size > MAX_RESPONSE_BYTES:
        raise LLMResponseError(
            f"LLM provider HTTP body exceeds maximum size ({MAX_RESPONSE_BYTES} bytes)"
        )


async def _consume_async_stream_response(response: Any) -> bytes:
    _check_status_code(response)
    _check_content_length_header(response)

    chunks = bytearray()
    async for chunk in response.aiter_bytes():
        if not isinstance(chunk, (bytes, bytearray)):
            raise LLMResponseError("LLM provider stream yielded non-bytes chunk")
        chunks.extend(chunk)
        if len(chunks) > MAX_RESPONSE_BYTES:
            raise LLMResponseError(
                f"LLM provider HTTP body exceeds maximum size ({MAX_RESPONSE_BYTES} bytes)"
            )
    return bytes(chunks)


def _parse_json_body_bytes(raw_bytes: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise LLMResponseError("LLM provider returned invalid JSON HTTP response") from exc
    if not isinstance(data, dict):
        raise LLMResponseError("LLM provider JSON response must be an object")
    return data


def _extract_chat_content(body: dict[str, Any]) -> str:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMResponseError("LLM provider response missing choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise LLMResponseError("LLM provider response choice must be an object")
    message = first.get("message")
    if not isinstance(message, dict):
        raise LLMResponseError("LLM provider response missing message")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise LLMResponseError("LLM provider response message content is empty")
    if len(content) > MAX_RESPONSE_CHARS:
        raise LLMResponseError(
            f"LLM provider response content exceeds maximum size ({MAX_RESPONSE_CHARS} chars)"
        )
    _reject_invalid_unicode(content, "LLM provider response content")
    return content


def _reject_invalid_unicode(text: str, context: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise LLMResponseError(f"{context} contains invalid Unicode (unpaired surrogate)") from exc


def _parse_env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise LLMConfigurationError(f"Environment variable {name} must be a number") from exc


def _parse_env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise LLMConfigurationError(f"Environment variable {name} must be an integer") from exc
