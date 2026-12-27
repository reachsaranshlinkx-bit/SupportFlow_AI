"""Asynchronous OpenAI embedding provider with strict validation and lifecycle safety."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, Self, runtime_checkable

import openai
from openai import AsyncOpenAI
from pydantic import SecretStr

from app.core.config import Settings, settings
from app.services.knowledge_ingestion_worker import (
    PermanentIngestionError,
    RetryableIngestionError,
)

logger = logging.getLogger("supportflow.embeddings")


class EmbeddingError(Exception):
    """Base error for embedding provider operations."""


class PermanentEmbeddingError(PermanentIngestionError, EmbeddingError):
    """Non-retryable embedding failure (config, auth, invalid input, malformed response)."""


class TransientEmbeddingError(RetryableIngestionError, EmbeddingError):
    """Retryable embedding failure (timeout, connection, rate limit, 5xx)."""


@dataclass(frozen=True, slots=True)
class EmbeddingProviderConfig:
    """Validated configuration for the OpenAI embedding provider."""

    model: str = settings.OPENAI_EMBEDDING_MODEL
    dimensions: int = settings.OPENAI_EMBEDDING_DIMENSIONS
    timeout_seconds: float = settings.OPENAI_EMBEDDING_TIMEOUT_SECONDS
    batch_size: int = settings.OPENAI_EMBEDDING_BATCH_SIZE

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model must be a non-empty string.")
        if (
            isinstance(self.dimensions, bool)
            or not isinstance(self.dimensions, int)
            or self.dimensions != 1536
        ):
            raise ValueError("dimensions must be the integer 1536.")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a positive finite number.")
        if (
            isinstance(self.batch_size, bool)
            or not isinstance(self.batch_size, int)
            or self.batch_size < 1
        ):
            raise ValueError("batch_size must be a positive integer.")

    @classmethod
    def from_settings(cls, settings_obj: Settings) -> EmbeddingProviderConfig:
        """Build an embedding provider config from application settings."""
        return cls(
            model=settings_obj.OPENAI_EMBEDDING_MODEL,
            dimensions=settings_obj.OPENAI_EMBEDDING_DIMENSIONS,
            timeout_seconds=settings_obj.OPENAI_EMBEDDING_TIMEOUT_SECONDS,
            batch_size=settings_obj.OPENAI_EMBEDDING_BATCH_SIZE,
        )


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Contract for asynchronous text-embedding providers."""

    @property
    def model(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def aclose(self) -> None: ...


def _extract_raw_api_key(api_key: SecretStr | str | None) -> str | None:
    if api_key is None:
        return None
    raw = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    return stripped or None


def _validate_inputs(texts: Sequence[str]) -> list[str]:
    if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
        raise PermanentEmbeddingError(
            "Embedding input must be a sequence of non-empty strings.",
            error_code="InvalidEmbeddingInput",
        )

    validated: list[str] = []
    for item in texts:
        if not isinstance(item, str) or not item.strip():
            raise PermanentEmbeddingError(
                "Each embedding input must be a non-blank string.",
                error_code="InvalidEmbeddingInput",
            )
        validated.append(item)
    return validated


def _validate_and_order_batch_response(
    response: Any,
    *,
    expected_count: int,
    expected_dimensions: int,
) -> list[list[float]]:
    data = getattr(response, "data", None)
    if not isinstance(data, list) or len(data) != expected_count:
        raise PermanentEmbeddingError(
            "Embedding response count does not match submitted batch size.",
            error_code="MalformedEmbeddingResponse",
        )

    ordered: list[list[float] | None] = [None] * expected_count
    for entry in data:
        idx = getattr(entry, "index", None)
        if (
            isinstance(idx, bool)
            or not isinstance(idx, int)
            or not (0 <= idx < expected_count)
        ):
            raise PermanentEmbeddingError(
                "Embedding response contains an invalid or out-of-range index.",
                error_code="MalformedEmbeddingResponse",
            )
        if ordered[idx] is not None:
            raise PermanentEmbeddingError(
                "Embedding response contains duplicate index entries.",
                error_code="MalformedEmbeddingResponse",
            )

        raw_vector = getattr(entry, "embedding", None)
        if not isinstance(raw_vector, list) or len(raw_vector) != expected_dimensions:
            raise PermanentEmbeddingError(
                f"Embedding vector must have exactly {expected_dimensions} dimensions.",
                error_code="InvalidEmbeddingDimensions",
            )

        validated_vector: list[float] = []
        for value in raw_vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise PermanentEmbeddingError(
                    "Embedding vector contains a non-numeric value.",
                    error_code="NonFiniteEmbeddingValue",
                )
            try:
                float_val = float(value)
            except OverflowError as exc:
                raise PermanentEmbeddingError(
                    "Embedding vector contains an out-of-range integer value.",
                    error_code="NonFiniteEmbeddingValue",
                ) from exc
            if not math.isfinite(float_val):
                raise PermanentEmbeddingError(
                    "Embedding vector contains a non-finite value.",
                    error_code="NonFiniteEmbeddingValue",
                )
            validated_vector.append(float_val)

        ordered[idx] = validated_vector

    if any(vec is None for vec in ordered):
        raise PermanentEmbeddingError(
            "Embedding response is missing one or more expected index entries.",
            error_code="MalformedEmbeddingResponse",
        )

    return [vec for vec in ordered if vec is not None]


def _classify_openai_exception(exc: Exception) -> EmbeddingError:
    if isinstance(exc, openai.APITimeoutError):
        return TransientEmbeddingError(
            "OpenAI embedding request timed out.",
            error_code="OpenAIEmbeddingTimeout",
        )
    if isinstance(exc, openai.APIConnectionError):
        return TransientEmbeddingError(
            "OpenAI embedding connection failed.",
            error_code="OpenAIEmbeddingConnectionError",
        )
    if isinstance(exc, openai.RateLimitError):
        return TransientEmbeddingError(
            "OpenAI embedding rate limit exceeded.",
            error_code="OpenAIEmbeddingRateLimit",
        )
    if isinstance(exc, openai.InternalServerError):
        return TransientEmbeddingError(
            "OpenAI embedding service encountered a temporary server error.",
            error_code="OpenAIEmbeddingServerError",
        )
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return PermanentEmbeddingError(
            "OpenAI embedding authentication or authorization failed.",
            error_code="OpenAIAuthenticationError",
        )
    if isinstance(
        exc,
        (
            openai.BadRequestError,
            openai.NotFoundError,
            openai.UnprocessableEntityError,
        ),
    ):
        return PermanentEmbeddingError(
            "OpenAI embedding request was rejected as invalid.",
            error_code="OpenAIInvalidRequest",
        )
    if isinstance(exc, openai.APIStatusError):
        status_code = getattr(exc, "status_code", None)
        if isinstance(status_code, int) and (
            status_code in (408, 409, 429) or status_code >= 500
        ):
            return TransientEmbeddingError(
                "OpenAI embedding request failed with a retryable status.",
                error_code="OpenAIEmbeddingServerError",
            )
        return PermanentEmbeddingError(
            "OpenAI embedding request failed with a non-retryable status.",
            error_code="OpenAIInvalidRequest",
        )
    return PermanentEmbeddingError(
        "Unexpected OpenAI embedding error.",
        error_code="OpenAIUnexpectedError",
    )


class OpenAIEmbeddingProvider:
    """Asynchronous OpenAI embedding provider with strict validation and batching.

    Provider-owned ``AsyncOpenAI`` clients are configured with ``max_retries=0``
    so the knowledge-ingestion worker owns retry/backoff scheduling. Externally
    injected clients should be configured consistently with this retry policy.
    """

    def __init__(
        self,
        *,
        config: EmbeddingProviderConfig | None = None,
        api_key: SecretStr | str | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._config = config or EmbeddingProviderConfig()
        self._api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self._client: AsyncOpenAI | None = client
        self._owns_client = client is None
        self._closed = False

    @classmethod
    def from_settings(
        cls,
        settings_obj: Settings,
        *,
        client: AsyncOpenAI | None = None,
    ) -> OpenAIEmbeddingProvider:
        """Create an OpenAIEmbeddingProvider configured from application settings."""
        return cls(
            config=EmbeddingProviderConfig.from_settings(settings_obj),
            api_key=settings_obj.OPENAI_API_KEY,
            client=client,
        )

    @property
    def model(self) -> str:
        return self._config.model

    @property
    def dimensions(self) -> int:
        return self._config.dimensions

    def _get_client(self) -> AsyncOpenAI:
        if self._closed:
            raise PermanentEmbeddingError(
                "Embedding provider has already been closed.",
                error_code="EmbeddingProviderClosed",
            )
        if self._client is None:
            raw_key = _extract_raw_api_key(self._api_key)
            if raw_key is None:
                raise PermanentEmbeddingError(
                    "OPENAI_API_KEY is required for live OpenAI embedding requests.",
                    error_code="MissingOpenAIApiKey",
                )
            self._client = AsyncOpenAI(
                api_key=raw_key,
                timeout=self._config.timeout_seconds,
                max_retries=0,
            )
        return self._client

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Generate validated embeddings for a sequence of non-blank texts."""
        validated_texts = _validate_inputs(texts)
        if not validated_texts:
            return []

        client = self._get_client()
        results: list[list[float]] = []
        batch_size = self._config.batch_size

        for start in range(0, len(validated_texts), batch_size):
            batch = validated_texts[start : start + batch_size]
            try:
                response = await client.embeddings.create(
                    model=self._config.model,
                    input=batch,
                    dimensions=self._config.dimensions,
                    encoding_format="float",
                    timeout=self._config.timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except EmbeddingError:
                raise
            except openai.OpenAIError as exc:
                classified = _classify_openai_exception(exc)
                logger.warning(
                    "OpenAI embedding batch request failed.",
                    extra={
                        "model": self._config.model,
                        "dimensions": self._config.dimensions,
                        "batch_size": len(batch),
                        "error_code": classified.error_code,
                    },
                )
                raise classified from exc
            except Exception as exc:
                logger.warning(
                    "Unexpected error during OpenAI embedding batch request.",
                    extra={
                        "model": self._config.model,
                        "dimensions": self._config.dimensions,
                        "batch_size": len(batch),
                        "error_code": "OpenAIUnexpectedError",
                    },
                )
                raise PermanentEmbeddingError(
                    "Unexpected error during embedding generation.",
                    error_code="OpenAIUnexpectedError",
                ) from exc

            batch_vectors = _validate_and_order_batch_response(
                response,
                expected_count=len(batch),
                expected_dimensions=self._config.dimensions,
            )
            results.extend(batch_vectors)

        return results

    async def aclose(self) -> None:
        """Close the owned AsyncOpenAI client; no-op for externally supplied clients."""
        self._closed = True
        if self._owns_client and self._client is not None:
            client = self._client
            self._client = None
            await client.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()
