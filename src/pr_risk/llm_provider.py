from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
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
MAX_RESPONSE_CHARS = 16_000
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LLMError(Exception):
    """Base error for optional LLM evidence summaries."""


class LLMConfigurationError(LLMError):
    """Raised when LLM provider configuration or limits are invalid."""


class LLMProviderError(LLMError):
    """Raised when the LLM provider fails or is unavailable."""


class LLMTimeoutError(LLMProviderError):
    """Raised when an LLM provider request exceeds its timeout."""


class LLMResponseError(LLMError):
    """Raised when an LLM provider returns malformed or invalid structured output."""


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
        api_key = (
            os.environ.get("PR_RISK_LLM_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        ).strip() or None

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
            provider=(provider or env_provider).strip(),
            model=(model or env_model).strip(),
            api_key=api_key,
            base_url=(base_url or env_base_url).strip(),
            timeout_seconds=resolved_timeout,
            max_output_tokens=resolved_max_tokens,
            max_input_chars=resolved_max_input,
        )
        return validate_provider_config(config)


@dataclass(frozen=True)
class ProviderRequest:
    system_prompt: str
    user_prompt: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS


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
    parsed = urlparse(cleaned)
    if parsed.username is not None or parsed.password is not None:
        raise LLMConfigurationError("base_url must not contain embedded credentials")
    if parsed.scheme == "https" and parsed.netloc:
        return cleaned
    if parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS:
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
    validate_base_url(config.base_url)
    validate_timeout(config.timeout_seconds)
    validate_max_output_tokens(config.max_output_tokens)
    validate_max_input_chars(config.max_input_chars)
    return config


class OpenAICompatibleProvider:
    """Minimal, zero-tool OpenAI-compatible Chat Completions provider."""

    def __init__(self, config: ProviderConfig, *, http_client: Any = None) -> None:
        validated = validate_provider_config(config)
        if not validated.api_key or not validated.api_key.strip():
            raise LLMConfigurationError(
                "Missing LLM API key (set PR_RISK_LLM_API_KEY or OPENAI_API_KEY)"
            )
        self._config = validated
        self._base_url = validate_base_url(validated.base_url)
        self._http_client = http_client

    @property
    def name(self) -> str:
        return self._config.provider

    @property
    def model(self) -> str:
        return self._config.model

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        timeout = validate_timeout(request.timeout_seconds)
        max_tokens = validate_max_output_tokens(request.max_output_tokens)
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

    def _post_json(
        self,
        *,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout: float,
    ) -> dict[str, Any]:
        if self._http_client is not None:
            client = self._http_client
            timeout_exc_types: tuple[type[BaseException], ...] = (TimeoutError,)
        else:
            try:
                import httpx
            except ImportError as exc:
                raise LLMProviderError(
                    "Optional dependency 'httpx' is required for LLM summaries. "
                    "Install with: pip install 'pr-risk[llm]'"
                ) from exc
            client = httpx
            timeout_exc_types = (TimeoutError, httpx.TimeoutException)

        try:
            response = client.post(endpoint, headers=headers, json=payload, timeout=timeout)
        except timeout_exc_types as exc:
            raise LLMTimeoutError(f"LLM provider request timed out after {timeout:g}s") from exc
        except Exception as exc:
            raise LLMProviderError(f"LLM provider request failed: {type(exc).__name__}") from exc

        status_code = getattr(response, "status_code", None)
        if not isinstance(status_code, int) or status_code < 200 or status_code >= 300:
            raise LLMProviderError(f"LLM provider returned HTTP {status_code}")

        try:
            data = response.json()
        except Exception as exc:
            raise LLMResponseError("LLM provider returned non-JSON HTTP response") from exc

        if not isinstance(data, dict):
            raise LLMResponseError("LLM provider JSON response must be an object")
        return data


def create_provider(config: ProviderConfig, *, http_client: Any = None) -> SummaryProvider:
    validated = validate_provider_config(config)
    if validated.provider == "openai":
        return OpenAICompatibleProvider(validated, http_client=http_client)
    raise LLMConfigurationError(f"Unsupported LLM provider '{validated.provider}'")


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
    return content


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
