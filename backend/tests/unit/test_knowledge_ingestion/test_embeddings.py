"""Mocked unit tests for the asynchronous OpenAI embedding provider."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import openai
import pytest
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage
from pydantic import SecretStr

import app.services.embeddings as embeddings_mod
from app.services.embeddings import (
    EmbeddingProviderConfig,
    OpenAIEmbeddingProvider,
    PermanentEmbeddingError,
    TransientEmbeddingError,
)

pytestmark = pytest.mark.unit


def _make_vector(seed: float, dim: int = 1536) -> list[float]:
    return [seed + (i * 1e-6) for i in range(dim)]


def _make_sdk_response(
    items: list[tuple[int, list[float]]],
    *,
    model: str = "text-embedding-3-small",
) -> CreateEmbeddingResponse:
    return CreateEmbeddingResponse(
        data=[
            Embedding(embedding=vec, index=idx, object="embedding")
            for idx, vec in items
        ],
        model=model,
        object="list",
        usage=Usage(prompt_tokens=10, total_tokens=10),
    )


def _make_httpx_request() -> httpx.Request:
    return httpx.Request("POST", "https://api.openai.com/v1/embeddings")


def _make_httpx_response(status_code: int) -> httpx.Response:
    return httpx.Response(status_code=status_code, request=_make_httpx_request())


def _make_mock_client(create_fn) -> SimpleNamespace:
    return SimpleNamespace(
        embeddings=SimpleNamespace(create=AsyncMock(side_effect=create_fn)),
        close=AsyncMock(),
    )


class TestOpenAIEmbeddingProviderSuccess:
    @pytest.mark.asyncio
    async def test_single_input_embedding(self) -> None:
        vec = _make_vector(0.5)
        client = _make_mock_client(lambda **_kw: _make_sdk_response([(0, vec)]))
        provider = OpenAIEmbeddingProvider(
            config=EmbeddingProviderConfig(batch_size=64, timeout_seconds=15.0),
            client=client,  # type: ignore[arg-type]
        )

        result = await provider.embed_texts(["Refunds are processed in 5 days."])

        assert len(result) == 1
        assert result[0] == vec
        assert len(result[0]) == 1536
        client.embeddings.create.assert_awaited_once_with(
            model="text-embedding-3-small",
            input=["Refunds are processed in 5 days."],
            dimensions=1536,
            encoding_format="float",
            timeout=15.0,
        )

    @pytest.mark.asyncio
    async def test_multiple_inputs_reordered_by_response_index(self) -> None:
        vec0 = _make_vector(0.1)
        vec1 = _make_vector(0.2)
        vec2 = _make_vector(0.3)
        # Return out of order: index 2, 0, 1
        client = _make_mock_client(
            lambda **_kw: _make_sdk_response([(2, vec2), (0, vec0), (1, vec1)])
        )
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        result = await provider.embed_texts(["alpha", "beta", "gamma"])

        assert result == [vec0, vec1, vec2]

    @pytest.mark.asyncio
    async def test_multiple_batches_respect_configured_batch_size(self) -> None:
        submitted_batches: list[list[str]] = []

        def fake_create(**kwargs):
            batch = kwargs["input"]
            submitted_batches.append(list(batch))
            return _make_sdk_response(
                [
                    (i, _make_vector(float(len(submitted_batches) + i)))
                    for i in range(len(batch))
                ]
            )

        client = _make_mock_client(fake_create)
        provider = OpenAIEmbeddingProvider(
            config=EmbeddingProviderConfig(batch_size=2),
            client=client,  # type: ignore[arg-type]
        )

        result = await provider.embed_texts(["c1", "c2", "c3", "c4", "c5"])

        assert len(result) == 5
        assert submitted_batches == [["c1", "c2"], ["c3", "c4"], ["c5"]]
        assert client.embeddings.create.await_count == 3

    @pytest.mark.asyncio
    async def test_empty_input_returns_empty_without_api_call(self) -> None:
        client = _make_mock_client(lambda **_kw: _make_sdk_response([]))
        provider = OpenAIEmbeddingProvider(api_key=None, client=client)  # type: ignore[arg-type]

        assert await provider.embed_texts([]) == []
        client.embeddings.create.assert_not_awaited()


class TestOpenAIEmbeddingProviderValidation:
    @pytest.mark.asyncio
    async def test_missing_api_key_raises_permanent_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("app.services.embeddings.settings.OPENAI_API_KEY", None)
        provider = OpenAIEmbeddingProvider(api_key=None)
        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts(["Valid chunk"])
        assert exc_info.value.error_code == "MissingOpenAIApiKey"

    @pytest.mark.asyncio
    async def test_invalid_and_blank_inputs_raise_permanent_error(self) -> None:
        client = _make_mock_client(lambda **_kw: _make_sdk_response([]))
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts("not-a-sequence")  # type: ignore[arg-type]
        assert exc_info.value.error_code == "InvalidEmbeddingInput"

        with pytest.raises(PermanentEmbeddingError):
            await provider.embed_texts([123])  # type: ignore[list-item]

        with pytest.raises(PermanentEmbeddingError):
            await provider.embed_texts(["valid", "   \n\t  "])

        client.embeddings.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_wrong_response_count_rejected(self) -> None:
        client = _make_mock_client(
            lambda **_kw: _make_sdk_response([(0, _make_vector(0.1))])
        )
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts(["one", "two"])
        assert exc_info.value.error_code == "MalformedEmbeddingResponse"

    @pytest.mark.asyncio
    async def test_duplicate_or_missing_response_indexes_rejected(self) -> None:
        dup_client = _make_mock_client(
            lambda **_kw: _make_sdk_response(
                [(0, _make_vector(0.1)), (0, _make_vector(0.2))]
            )
        )
        dup_provider = OpenAIEmbeddingProvider(client=dup_client)  # type: ignore[arg-type]
        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await dup_provider.embed_texts(["one", "two"])
        assert exc_info.value.error_code == "MalformedEmbeddingResponse"

        oob_client = _make_mock_client(
            lambda **_kw: _make_sdk_response(
                [(0, _make_vector(0.1)), (5, _make_vector(0.2))]
            )
        )
        oob_provider = OpenAIEmbeddingProvider(client=oob_client)  # type: ignore[arg-type]
        with pytest.raises(PermanentEmbeddingError) as exc_info2:
            await oob_provider.embed_texts(["one", "two"])
        assert exc_info2.value.error_code == "MalformedEmbeddingResponse"

    @pytest.mark.asyncio
    async def test_wrong_dimensions_rejected(self) -> None:
        client = _make_mock_client(
            lambda **_kw: _make_sdk_response([(0, [0.1, 0.2, 0.3])])
        )
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts(["one"])
        assert exc_info.value.error_code == "InvalidEmbeddingDimensions"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_value",
        [float("nan"), float("inf"), float("-inf")],
    )
    async def test_nan_and_infinity_values_rejected(self, bad_value: float) -> None:
        vec = _make_vector(0.1)
        vec[10] = bad_value
        # Bypass Pydantic model validation to simulate raw malformed payload
        raw_resp = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=vec)])
        client = _make_mock_client(lambda **_kw: raw_resp)
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts(["one"])
        assert exc_info.value.error_code == "NonFiniteEmbeddingValue"


class TestOpenAIEmbeddingProviderErrorClassificationAndLifecycle:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("exc_factory", "expected_cls", "expected_code"),
        [
            (
                lambda: openai.APITimeoutError(request=_make_httpx_request()),
                TransientEmbeddingError,
                "OpenAIEmbeddingTimeout",
            ),
            (
                lambda: openai.APIConnectionError(request=_make_httpx_request()),
                TransientEmbeddingError,
                "OpenAIEmbeddingConnectionError",
            ),
            (
                lambda: openai.RateLimitError(
                    "rate limit",
                    response=_make_httpx_response(429),
                    body=None,
                ),
                TransientEmbeddingError,
                "OpenAIEmbeddingRateLimit",
            ),
            (
                lambda: openai.InternalServerError(
                    "server error",
                    response=_make_httpx_response(503),
                    body=None,
                ),
                TransientEmbeddingError,
                "OpenAIEmbeddingServerError",
            ),
            (
                lambda: openai.AuthenticationError(
                    "bad key",
                    response=_make_httpx_response(401),
                    body=None,
                ),
                PermanentEmbeddingError,
                "OpenAIAuthenticationError",
            ),
            (
                lambda: openai.BadRequestError(
                    "bad request",
                    response=_make_httpx_response(400),
                    body=None,
                ),
                PermanentEmbeddingError,
                "OpenAIInvalidRequest",
            ),
        ],
    )
    async def test_openai_exception_classification_and_cause_preservation(
        self,
        exc_factory,
        expected_cls,
        expected_code: str,
    ) -> None:
        orig_exc = exc_factory()

        def raise_exc(**_kwargs):
            raise orig_exc

        client = _make_mock_client(raise_exc)
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(expected_cls) as exc_info:
            await provider.embed_texts(["chunk"])
        assert exc_info.value.error_code == expected_code
        assert exc_info.value.__cause__ is orig_exc

    @pytest.mark.asyncio
    async def test_cancellation_propagates_without_wrapping(self) -> None:
        def raise_cancel(**_kwargs):
            raise asyncio.CancelledError

        client = _make_mock_client(raise_cancel)
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(asyncio.CancelledError):
            await provider.embed_texts(["chunk"])

    @pytest.mark.asyncio
    async def test_client_lifecycle_owned_vs_external_and_idempotent_close(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Owned client is closed on aclose() / context exit, and repeated close is safe.
        created_clients: list[SimpleNamespace] = []

        def fake_async_openai(**_kwargs):
            c = _make_mock_client(
                lambda **_kw: _make_sdk_response([(0, _make_vector(0.1))])
            )
            created_clients.append(c)
            return c

        monkeypatch.setattr(embeddings_mod, "AsyncOpenAI", fake_async_openai)

        async with OpenAIEmbeddingProvider(
            api_key=SecretStr("sk-test-owned-key")
        ) as owned_provider:
            res = await owned_provider.embed_texts(["hello"])
            assert len(res) == 1

        assert len(created_clients) == 1
        created_clients[0].close.assert_awaited_once()
        # Repeated close is safe
        await owned_provider.aclose()
        created_clients[0].close.assert_awaited_once()

        # External client is NOT closed by provider.aclose()
        external_client = _make_mock_client(
            lambda **_kw: _make_sdk_response([(0, _make_vector(0.1))])
        )
        ext_provider = OpenAIEmbeddingProvider(client=external_client)  # type: ignore[arg-type]
        await ext_provider.aclose()
        external_client.close.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_secret_or_document_content_leaked_in_logs_or_errors(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        secret_key = f"sk-secret-{uuid4().hex}"
        sensitive_doc = "CONFIDENTIAL_CUSTOMER_SSN_123456789"

        def fail_auth(**_kwargs):
            raise openai.AuthenticationError(
                f"Incorrect API key provided: {secret_key}",
                response=_make_httpx_response(401),
                body=None,
            )

        client = _make_mock_client(fail_auth)
        provider = OpenAIEmbeddingProvider(
            api_key=SecretStr(secret_key),
            client=client,  # type: ignore[arg-type]
        )

        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(PermanentEmbeddingError) as exc_info,
        ):
            await provider.embed_texts([sensitive_doc])

        assert secret_key not in str(exc_info.value)
        assert sensitive_doc not in str(exc_info.value)
        assert secret_key not in caplog.text
        assert sensitive_doc not in caplog.text

    @pytest.mark.asyncio
    async def test_owned_client_disables_sdk_retries(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        captured_kwargs: list[dict[str, object]] = []

        def fake_async_openai(**kwargs):
            captured_kwargs.append(kwargs)
            return _make_mock_client(
                lambda **_kw: _make_sdk_response([(0, _make_vector(0.1))])
            )

        monkeypatch.setattr(embeddings_mod, "AsyncOpenAI", fake_async_openai)

        async with OpenAIEmbeddingProvider(api_key=SecretStr("sk-test")) as provider:
            await provider.embed_texts(["hello"])

        assert len(captured_kwargs) == 1
        assert captured_kwargs[0]["max_retries"] == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status_code", [408, 409, 500, 502, 504])
    async def test_retryable_http_status_codes_classified_as_transient(
        self,
        status_code: int,
    ) -> None:
        orig_exc = openai.APIStatusError(
            f"HTTP {status_code}",
            response=_make_httpx_response(status_code),
            body=None,
        )

        def raise_exc(**_kwargs):
            raise orig_exc

        client = _make_mock_client(raise_exc)
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(TransientEmbeddingError) as exc_info:
            await provider.embed_texts(["chunk"])
        assert exc_info.value.__cause__ is orig_exc

    @pytest.mark.parametrize(
        ("field", "bad_value"),
        [
            ("dimensions", 1536.0),
            ("dimensions", True),
            ("dimensions", 512),
            ("batch_size", 1.5),
            ("batch_size", True),
            ("batch_size", "64"),
            ("batch_size", 0),
        ],
    )
    def test_config_rejects_invalid_integer_types_and_values(
        self,
        field: str,
        bad_value: object,
    ) -> None:
        with pytest.raises(ValueError):
            EmbeddingProviderConfig(**{field: bad_value})  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_overflow_integer_in_vector_raises_permanent_error(self) -> None:
        vec = _make_vector(0.1)
        vec[0] = 10**400  # Exceeds IEEE-754 float64 max (~1.8e308)
        raw_resp = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=vec)])
        client = _make_mock_client(lambda **_kw: raw_resp)
        provider = OpenAIEmbeddingProvider(client=client)  # type: ignore[arg-type]

        with pytest.raises(PermanentEmbeddingError) as exc_info:
            await provider.embed_texts(["one"])
        assert exc_info.value.error_code == "NonFiniteEmbeddingValue"
