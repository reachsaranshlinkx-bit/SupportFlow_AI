"""Asynchronous OpenAI chat completion provider with strict validation and lifecycle safety."""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from typing import Any, Protocol, Self, runtime_checkable

import openai
from openai import AsyncOpenAI
from pydantic import SecretStr

from app.core.config import Settings, settings

logger = logging.getLogger("supportflow.llm_chat")

DEFAULT_MAX_COMPLETION_TOKENS = 1024


class LLMChatError(Exception):
    """Base error for LLM chat provider operations."""

    def __init__(self, message: str, *, error_code: str = "LLMChatError") -> None:
        super().__init__(message)
        self.error_code = error_code


class PermanentLLMError(LLMChatError):
    """Non-retryable LLM failure (config, auth, invalid request, malformed response)."""


class TransientLLMError(LLMChatError):
    """Retryable LLM failure (timeout, connection, rate limit, 408/409/429/5xx)."""


class InvalidLLMResponseError(LLMChatError):
    """Malformed or unusable model/provider response payload."""


@dataclass(frozen=True, slots=True)
class LLMChatConfig:
    """Validated configuration for the OpenAI chat completion provider."""

    model: str = settings.OPENAI_CHAT_MODEL
    timeout_seconds: float = settings.OPENAI_CHAT_TIMEOUT_SECONDS
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model must be a non-empty string.")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a positive finite number.")
        if (
            isinstance(self.max_completion_tokens, bool)
            or not isinstance(self.max_completion_tokens, int)
            or self.max_completion_tokens < 1
        ):
            raise ValueError("max_completion_tokens must be a positive integer.")

    @classmethod
    def from_settings(
        cls,
        settings_obj: Settings,
        *,
        max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
    ) -> LLMChatConfig:
        """Build an LLMChatConfig from application settings."""
        return cls(
            model=settings_obj.OPENAI_CHAT_MODEL,
            timeout_seconds=settings_obj.OPENAI_CHAT_TIMEOUT_SECONDS,
            max_completion_tokens=max_completion_tokens,
        )


@dataclass(frozen=True, slots=True)
class LLMChatResult:
    """Structured result from an LLM chat completion call."""

    content: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


@runtime_checkable
class LLMChatProvider(Protocol):
    """Protocol for asynchronous LLM chat completion providers."""

    @property
    def model(self) -> str: ...

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMChatResult: ...

    async def aclose(self) -> None: ...


def _extract_raw_api_key(api_key: SecretStr | str | None) -> str | None:
    if api_key is None:
        return None
    raw = api_key.get_secret_value() if isinstance(api_key, SecretStr) else str(api_key)
    stripped = raw.strip()
    return stripped or None


def _classify_openai_chat_exception(exc: Exception) -> LLMChatError:
    if isinstance(exc, (openai.APITimeoutError, TimeoutError)):
        return TransientLLMError(
            "OpenAI chat request timed out.",
            error_code="OpenAIChatTimeout",
        )
    if isinstance(exc, openai.APIConnectionError):
        return TransientLLMError(
            "OpenAI chat connection failed.",
            error_code="OpenAIChatConnectionError",
        )
    if isinstance(exc, openai.RateLimitError):
        return TransientLLMError(
            "OpenAI chat rate limit exceeded.",
            error_code="OpenAIChatRateLimited",
        )
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return PermanentLLMError(
            "OpenAI chat authentication or permission failed.",
            error_code="OpenAIChatAuthError",
        )
    if isinstance(exc, openai.BadRequestError):
        return PermanentLLMError(
            "OpenAI chat request was rejected as invalid.",
            error_code="OpenAIChatBadRequest",
        )
    if isinstance(exc, openai.APIStatusError):
        status_code = getattr(exc, "status_code", None)
        if isinstance(status_code, int) and (
            status_code in (408, 409, 429) or status_code >= 500
        ):
            return TransientLLMError(
                "OpenAI chat request failed with a retryable status.",
                error_code="OpenAIChatServerError",
            )
        return PermanentLLMError(
            "OpenAI chat request failed with a non-retryable status.",
            error_code="OpenAIChatInvalidRequest",
        )
    return PermanentLLMError(
        "Unexpected OpenAI chat error.",
        error_code="OpenAIChatUnexpectedError",
    )


class OpenAIChatProvider:
    """Asynchronous OpenAI chat completion provider.

    Provider-owned ``AsyncOpenAI`` clients are configured with ``max_retries=0``
    so application-level orchestration owns retry/backoff scheduling.
    """

    def __init__(
        self,
        *,
        config: LLMChatConfig | None = None,
        api_key: SecretStr | str | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._config = config or LLMChatConfig()
        self._api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self._client: AsyncOpenAI | None = client
        self._owns_client = client is None
        self._closed = False

    @classmethod
    def from_settings(
        cls,
        settings_obj: Settings,
        *,
        max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
        client: AsyncOpenAI | None = None,
    ) -> OpenAIChatProvider:
        """Create an OpenAIChatProvider configured from application settings."""
        return cls(
            config=LLMChatConfig.from_settings(
                settings_obj,
                max_completion_tokens=max_completion_tokens,
            ),
            api_key=settings_obj.OPENAI_API_KEY,
            client=client,
        )

    @property
    def model(self) -> str:
        return self._config.model

    def _get_client(self) -> AsyncOpenAI:
        if self._closed:
            raise PermanentLLMError(
                "LLM chat provider has already been closed.",
                error_code="LLMChatProviderClosed",
            )
        if self._client is None:
            raw_key = _extract_raw_api_key(self._api_key)
            if raw_key is None:
                raise PermanentLLMError(
                    "OPENAI_API_KEY is required for live OpenAI chat requests.",
                    error_code="MissingOpenAIApiKey",
                )
            self._client = AsyncOpenAI(
                api_key=raw_key,
                timeout=self._config.timeout_seconds,
                max_retries=0,
            )
        return self._client

    async def aclose(self) -> None:
        """Close the provider-owned AsyncOpenAI client if applicable."""
        if self._closed:
            return
        self._closed = True
        if self._owns_client and self._client is not None:
            await self._client.close()
        self._client = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMChatResult:
        """Generate a chat completion without tools or function calling."""
        if not isinstance(system_prompt, str) or not system_prompt.strip():
            raise PermanentLLMError(
                "system_prompt must be a non-empty string.",
                error_code="InvalidSystemPrompt",
            )
        if not isinstance(user_prompt, str) or not user_prompt.strip():
            raise PermanentLLMError(
                "user_prompt must be a non-empty string.",
                error_code="InvalidUserPrompt",
            )

        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_completion_tokens": self._config.max_completion_tokens,
            "timeout": self._config.timeout_seconds,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            response = await client.chat.completions.create(**kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            classified = _classify_openai_chat_exception(exc)
            logger.warning(
                "OpenAI chat completion failed",
                extra={
                    "error_code": classified.error_code,
                    "model": self._config.model,
                },
            )
            raise classified from exc

        choices = getattr(response, "choices", None)
        if not choices or not isinstance(choices, list):
            raise InvalidLLMResponseError(
                "OpenAI chat response contained no choices.",
                error_code="MalformedLLMResponse",
            )

        first_choice = choices[0]
        message = getattr(first_choice, "message", None)
        if message is None:
            raise InvalidLLMResponseError(
                "OpenAI chat response choice contained no message.",
                error_code="MalformedLLMResponse",
            )
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise InvalidLLMResponseError(
                "OpenAI chat response contained empty or non-string content.",
                error_code="MalformedLLMResponse",
            )

        def _parse_usage_int(value: Any) -> int | None:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return None
            return value

        usage = getattr(response, "usage", None)
        prompt_tokens = (
            _parse_usage_int(getattr(usage, "prompt_tokens", None)) if usage else None
        )
        completion_tokens = (
            _parse_usage_int(getattr(usage, "completion_tokens", None))
            if usage
            else None
        )
        total_tokens = (
            _parse_usage_int(getattr(usage, "total_tokens", None)) if usage else None
        )

        logger.info(
            "OpenAI chat completion succeeded",
            extra={
                "model": self._config.model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            },
        )

        return LLMChatResult(
            content=content,
            model=getattr(response, "model", None) or self._config.model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
