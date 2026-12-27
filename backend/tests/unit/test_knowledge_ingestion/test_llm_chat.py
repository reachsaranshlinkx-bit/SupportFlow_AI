"""Unit tests for the OpenAI LLM chat provider."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import openai
import pytest

from app.services.llm_chat import (
    InvalidLLMResponseError,
    LLMChatConfig,
    LLMChatResult,
    OpenAIChatProvider,
    PermanentLLMError,
    TransientLLMError,
)


def _make_response(
    *,
    content: str | None = '{"claims": [], "insufficient_evidence": true}',
    model: str = "gpt-6-luna",
    prompt_tokens: int = 120,
    completion_tokens: int = 45,
    total_tokens: int = 165,
) -> SimpleNamespace:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        ),
    )


def _make_status_error(
    cls: type[openai.APIStatusError],
    status_code: int,
) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(status_code=status_code, request=request)
    return cls(message="error", response=response, body=None)


@pytest.mark.parametrize("bad_timeout", [0, -1, float("nan"), float("inf"), True, "10"])
def test_llm_chat_config_rejects_invalid_timeout(bad_timeout: Any) -> None:
    with pytest.raises(ValueError, match="timeout_seconds"):
        LLMChatConfig(timeout_seconds=bad_timeout)


@pytest.mark.parametrize("bad_tokens", [0, -5, True, False, 1.5, "100"])
def test_llm_chat_config_rejects_invalid_max_completion_tokens(
    bad_tokens: Any,
) -> None:
    with pytest.raises(ValueError, match="max_completion_tokens"):
        LLMChatConfig(max_completion_tokens=bad_tokens)


def test_llm_chat_config_rejects_empty_model() -> None:
    with pytest.raises(ValueError, match="model"):
        LLMChatConfig(model="   ")


@pytest.mark.asyncio
async def test_owned_client_uses_max_retries_zero_and_closes() -> None:
    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(return_value=_make_response())
    mock_client.close = AsyncMock()

    with patch("app.services.llm_chat.AsyncOpenAI", return_value=mock_client) as ctor:
        async with OpenAIChatProvider(
            config=LLMChatConfig(model="gpt-6-luna", timeout_seconds=15.0),
            api_key="sk-secret-key",
        ) as provider:
            result = await provider.generate(
                system_prompt="You are helpful.",
                user_prompt="Hello",
                json_mode=True,
            )

    ctor.assert_called_once_with(
        api_key="sk-secret-key",
        timeout=15.0,
        max_retries=0,
    )
    mock_client.close.assert_awaited_once()
    assert result == LLMChatResult(
        content='{"claims": [], "insufficient_evidence": true}',
        model="gpt-6-luna",
        prompt_tokens=120,
        completion_tokens=45,
        total_tokens=165,
    )


@pytest.mark.asyncio
async def test_injected_client_is_not_closed_by_provider() -> None:
    injected = MagicMock()
    injected.chat.completions.create = AsyncMock(
        return_value=_make_response(content="Answer text")
    )
    injected.close = AsyncMock()

    async with OpenAIChatProvider(client=injected) as provider:
        res = await provider.generate(system_prompt="Sys", user_prompt="Usr")

    assert res.content == "Answer text"
    injected.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_malformed_or_empty_provider_response_raises_invalid_response_error() -> (
    None
):
    for bad_resp in (
        SimpleNamespace(choices=None),
        SimpleNamespace(choices=[]),
        SimpleNamespace(choices=[SimpleNamespace(message=None)]),
        _make_response(content=None),
        _make_response(content=123),  # type: ignore[arg-type]
        _make_response(content="   "),
    ):
        client = MagicMock()
        client.chat.completions.create = AsyncMock(return_value=bad_resp)
        provider = OpenAIChatProvider(client=client)

        with pytest.raises(InvalidLLMResponseError):
            await provider.generate(system_prompt="Sys", user_prompt="Usr")


@pytest.mark.asyncio
async def test_request_payload_json_and_non_json_modes() -> None:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(
        return_value=_make_response(content="ok")
    )
    provider = OpenAIChatProvider(
        config=LLMChatConfig(
            model="gpt-6-luna",
            timeout_seconds=25.0,
            max_completion_tokens=512,
        ),
        client=client,
    )

    await provider.generate(
        system_prompt="System rules",
        user_prompt="User question",
        json_mode=True,
    )
    json_kwargs = client.chat.completions.create.await_args.kwargs
    assert json_kwargs["model"] == "gpt-6-luna"
    assert json_kwargs["messages"] == [
        {"role": "system", "content": "System rules"},
        {"role": "user", "content": "User question"},
    ]
    assert json_kwargs["max_completion_tokens"] == 512
    assert json_kwargs["timeout"] == 25.0
    assert json_kwargs["response_format"] == {"type": "json_object"}
    assert "tools" not in json_kwargs
    assert "functions" not in json_kwargs

    await provider.generate(
        system_prompt="System rules",
        user_prompt="User question",
        json_mode=False,
    )
    plain_kwargs = client.chat.completions.create.await_args.kwargs
    assert "response_format" not in plain_kwargs
    assert "tools" not in plain_kwargs
    assert "functions" not in plain_kwargs


@pytest.mark.asyncio
async def test_invalid_usage_values_are_ignored_as_none() -> None:
    resp = _make_response(
        content="ok",
        prompt_tokens=True,  # type: ignore[arg-type]
        completion_tokens=-5,
        total_tokens=10,
    )
    client = MagicMock()
    client.chat.completions.create = AsyncMock(return_value=resp)
    provider = OpenAIChatProvider(client=client)

    result = await provider.generate(system_prompt="Sys", user_prompt="Usr")
    assert result.prompt_tokens is None
    assert result.completion_tokens is None
    assert result.total_tokens == 10


@pytest.mark.asyncio
async def test_missing_api_key_and_closed_provider_raise_permanent_error() -> None:
    provider_no_key = OpenAIChatProvider(api_key=None)
    provider_no_key._api_key = None
    with pytest.raises(PermanentLLMError):
        await provider_no_key.generate(system_prompt="Sys", user_prompt="Usr")

    client = MagicMock()
    client.chat.completions.create = AsyncMock(
        return_value=_make_response(content="ok")
    )
    provider_closed = OpenAIChatProvider(client=client)
    await provider_closed.aclose()
    with pytest.raises(PermanentLLMError):
        await provider_closed.generate(system_prompt="Sys", user_prompt="Usr")


@pytest.mark.asyncio
async def test_transient_errors_classified_correctly() -> None:
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    transient_errors: list[Exception] = [
        openai.APITimeoutError(request=req),
        openai.APIConnectionError(request=req),
        _make_status_error(openai.RateLimitError, 429),
        _make_status_error(openai.APIStatusError, 408),
        _make_status_error(openai.APIStatusError, 409),
        _make_status_error(openai.InternalServerError, 500),
        _make_status_error(openai.APIStatusError, 503),
    ]

    for err in transient_errors:
        client = MagicMock()
        client.chat.completions.create = AsyncMock(side_effect=err)
        provider = OpenAIChatProvider(client=client)
        with pytest.raises(TransientLLMError):
            await provider.generate(system_prompt="Sys", user_prompt="Usr")


@pytest.mark.asyncio
async def test_permanent_errors_classified_correctly() -> None:
    permanent_errors: list[Exception] = [
        _make_status_error(openai.BadRequestError, 400),
        _make_status_error(openai.AuthenticationError, 401),
        _make_status_error(openai.PermissionDeniedError, 403),
    ]

    for err in permanent_errors:
        client = MagicMock()
        client.chat.completions.create = AsyncMock(side_effect=err)
        provider = OpenAIChatProvider(client=client)
        with pytest.raises(PermanentLLMError):
            await provider.generate(system_prompt="Sys", user_prompt="Usr")


@pytest.mark.asyncio
async def test_cancellation_propagates() -> None:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=asyncio.CancelledError())
    provider = OpenAIChatProvider(client=client)

    with pytest.raises(asyncio.CancelledError):
        await provider.generate(system_prompt="Sys", user_prompt="Usr")


@pytest.mark.asyncio
async def test_logs_do_not_contain_api_key_or_prompt_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="supportflow.llm_chat")
    client = MagicMock()
    client.chat.completions.create = AsyncMock(
        return_value=_make_response(content="Safe output")
    )
    provider = OpenAIChatProvider(api_key="sk-super-secret-123", client=client)

    await provider.generate(
        system_prompt="SECRET_SYSTEM_PROMPT",
        user_prompt="SENSITIVE_USER_QUERY",
    )

    log_text = caplog.text
    assert "sk-super-secret-123" not in log_text
    assert "SECRET_SYSTEM_PROMPT" not in log_text
    assert "SENSITIVE_USER_QUERY" not in log_text
