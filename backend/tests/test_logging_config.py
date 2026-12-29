"""Tests for shared structured JSON application logging configuration."""

from __future__ import annotations

import io
import json
import logging
import sys
from datetime import datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.core.logging_config import StructuredJsonFormatter, configure_logging

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("debug", "expected_level"),
    [
        (False, logging.INFO),
        (True, logging.DEBUG),
    ],
)
def test_configure_logging_sets_expected_level_and_stdout_json_handler(
    monkeypatch: pytest.MonkeyPatch,
    debug: bool,
    expected_level: int,
) -> None:
    basic_config_mock = Mock()
    monkeypatch.setattr(logging, "basicConfig", basic_config_mock)

    configure_logging(debug=debug)

    basic_config_mock.assert_called_once()
    kwargs = basic_config_mock.call_args.kwargs
    assert kwargs["level"] == expected_level
    assert "force" not in kwargs
    assert len(kwargs["handlers"]) == 1
    handler = kwargs["handlers"][0]
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stdout
    assert isinstance(handler.formatter, StructuredJsonFormatter)


def test_configure_logging_installs_json_handler_when_no_root_handlers_exist() -> None:
    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    root.handlers = []

    try:
        configure_logging(debug=False)
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0], logging.StreamHandler)
        assert isinstance(root.handlers[0].formatter, StructuredJsonFormatter)
    finally:
        root.handlers = previous_handlers
        root.setLevel(previous_level)


def test_configure_logging_preserves_existing_root_handlers_without_duplication() -> (
    None
):
    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    existing_handler = logging.StreamHandler(io.StringIO())
    root.handlers = [existing_handler]

    try:
        configure_logging(debug=True)
        assert root.handlers == [existing_handler]
    finally:
        root.handlers = previous_handlers
        root.setLevel(previous_level)


def test_structured_json_formatter_preserves_standard_and_extra_fields() -> None:
    formatter = StructuredJsonFormatter()
    batch_id = uuid4()
    record = logging.LogRecord(
        name="supportflow.knowledge_upload_archive_worker",
        level=logging.WARNING,
        pathname=__file__,
        lineno=42,
        msg="Cycle completed with recovery",
        args=(),
        exc_info=None,
    )
    record.writer_recovered_count = 2
    record.verifier_recovered_count = 1
    record.total_recovered_count = 3
    record.writer_error_code = "StorageOperationError"
    record.archive_batch_id = batch_id

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert parsed["level"] == "WARNING"
    assert parsed["logger"] == "supportflow.knowledge_upload_archive_worker"
    assert parsed["message"] == "Cycle completed with recovery"
    assert parsed["timestamp"].endswith("Z")
    datetime.fromisoformat(parsed["timestamp"])

    assert parsed["writer_recovered_count"] == 2
    assert parsed["verifier_recovered_count"] == 1
    assert parsed["total_recovered_count"] == 3
    assert parsed["writer_error_code"] == "StorageOperationError"
    assert parsed["archive_batch_id"] == str(batch_id)


def test_structured_json_formatter_handles_non_serializable_and_redacts_secrets() -> (
    None
):
    class _OpaqueObject:
        def __str__(self) -> str:
            return "opaque-representation password=SENTINEL_OPAQUE_PASS"

    formatter = StructuredJsonFormatter()
    record = logging.LogRecord(
        name="supportflow.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Testing safety",
        args=(),
        exc_info=None,
    )
    record.opaque = _OpaqueObject()
    record.non_finite = float("nan")
    record.password = "SENTINEL_KEY_PASS"
    record.api_key = "SENTINEL_API_KEY"
    setattr(record, "x-api-key", "SENTINEL_HYPHEN_XAPI")
    setattr(record, "api-key", "SENTINEL_HYPHEN_API")
    record.nested = {
        "access_token": "SENTINEL_NESTED_TOKEN",
        "safe_code": "ArchiveObjectConflict",
        "details": ["note with Bearer SENTINEL_SEQ_BEARER"],
    }

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert parsed["opaque"] == "opaque-representation password=[REDACTED]"
    assert parsed["non_finite"] == "nan"
    assert parsed["password"] == "[REDACTED]"
    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["x-api-key"] == "[REDACTED]"
    assert parsed["api-key"] == "[REDACTED]"
    assert parsed["nested"]["access_token"] == "[REDACTED]"
    assert parsed["nested"]["safe_code"] == "ArchiveObjectConflict"
    assert parsed["nested"]["details"] == ["note with Bearer [REDACTED]"]
    for sentinel in (
        "SENTINEL_OPAQUE_PASS",
        "SENTINEL_KEY_PASS",
        "SENTINEL_API_KEY",
        "SENTINEL_HYPHEN_XAPI",
        "SENTINEL_HYPHEN_API",
        "SENTINEL_NESTED_TOKEN",
        "SENTINEL_SEQ_BEARER",
    ):
        assert sentinel not in rendered


def test_structured_json_formatter_redacts_headers_json_credentials_urls_and_stack() -> (
    None
):
    formatter = StructuredJsonFormatter()

    try:
        raise RuntimeError(
            "Connection failed for postgresql+asyncpg://svc:SENTINEL_DB_PASS@db:5433/app "
            'with api_key="SENTINEL_QUOTED_KEY" '
            "and 'refresh_token': 'SENTINEL_REFRESH' "
            'and "password": "SENTINEL_JSON_PASS"'
        )
    except RuntimeError:
        exc_info = sys.exc_info()

    batch_id = uuid4()
    record = logging.LogRecord(
        name="supportflow.archive",
        level=logging.ERROR,
        pathname=__file__,
        lineno=99,
        msg=(
            "Authorization: Token SENTINEL_TOKEN_SCHEME "
            "Proxy-Authorization: Basic SENTINEL_PROXY_AUTH "
            "Cookie: session=SENTINEL_COOKIE_1; csrf=SENTINEL_COOKIE_2 "
            "Set-Cookie: sid=SENTINEL_SET_COOKIE; HttpOnly; Path=/ "
            "X-Api-Key: SENTINEL_HEADER_XAPI "
            "password: SENTINEL_COLON_PASS"
        ),
        args=(),
        exc_info=exc_info,
        sinfo="Stack frame with Bearer SENTINEL_STACK_BEARER",
    )
    record.archive_batch_id = batch_id
    record.error_code = "StorageOperationError"

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert str(batch_id) == parsed["archive_batch_id"]
    assert parsed["error_code"] == "StorageOperationError"
    assert "RuntimeError" in parsed["exception"]
    assert "postgresql+asyncpg://svc:[REDACTED]@db:5433/app" in parsed["exception"]
    assert "Authorization: [REDACTED]" in parsed["message"]
    assert "Proxy-Authorization: [REDACTED]" in parsed["message"]
    assert "Cookie: [REDACTED]" in parsed["message"]
    assert "Set-Cookie: [REDACTED]" in parsed["message"]
    assert "X-Api-Key: [REDACTED]" in parsed["message"]
    assert "password: [REDACTED]" in parsed["message"]
    assert "Bearer [REDACTED]" in parsed["stack_info"]

    for sentinel in (
        "SENTINEL_DB_PASS",
        "SENTINEL_QUOTED_KEY",
        "SENTINEL_REFRESH",
        "SENTINEL_JSON_PASS",
        "SENTINEL_TOKEN_SCHEME",
        "SENTINEL_PROXY_AUTH",
        "SENTINEL_COOKIE_1",
        "SENTINEL_COOKIE_2",
        "SENTINEL_SET_COOKIE",
        "SENTINEL_HEADER_XAPI",
        "SENTINEL_COLON_PASS",
        "SENTINEL_STACK_BEARER",
    ):
        assert sentinel not in rendered


def test_structured_json_formatter_streams_valid_json_lines() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())

    test_logger = logging.getLogger("supportflow.test.json_stream")
    test_logger.handlers = [handler]
    test_logger.propagate = False
    test_logger.setLevel(logging.INFO)

    test_logger.info(
        "Archive event",
        extra={"writer_recovered_count": 1, "verifier_recovered_count": 0},
    )

    line = stream.getvalue().strip()
    parsed = json.loads(line)
    assert parsed["writer_recovered_count"] == 1
    assert parsed["verifier_recovered_count"] == 0


def test_cookie_header_with_sensitive_cookie_names_redacts_entire_header() -> None:
    formatter = StructuredJsonFormatter()
    batch_id = uuid4()
    record = logging.LogRecord(
        name="supportflow.archive",
        level=logging.WARNING,
        pathname=__file__,
        lineno=120,
        msg=(
            "Cookie: session=SENTINEL_SESSION; password=SENTINEL_COOKIE_PASS; "
            "csrf=SENTINEL_CSRF\n"
            "Cookie: access_token=SENTINEL_COOKIE_TOK; theme=light\n"
            "Set-Cookie: sid=SENTINEL_SET_SID; Path=/; HttpOnly; SameSite=Strict\n"
            "Authorization=Token SENTINEL_AUTH_VALUE "
            "error_code=StorageOperationError"
        ),
        args=(),
        exc_info=None,
    )
    record.archive_batch_id = batch_id
    record.error_code = "StorageOperationError"

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert parsed["archive_batch_id"] == str(batch_id)
    assert parsed["error_code"] == "StorageOperationError"
    lines = parsed["message"].splitlines()
    assert lines[0] == "Cookie: [REDACTED]"
    assert lines[1] == "Cookie: [REDACTED]"
    assert lines[2] == "Set-Cookie: [REDACTED]"
    assert lines[3] == "Authorization=[REDACTED] error_code=StorageOperationError"

    for sentinel in (
        "SENTINEL_SESSION",
        "SENTINEL_COOKIE_PASS",
        "SENTINEL_CSRF",
        "SENTINEL_COOKIE_TOK",
        "SENTINEL_SET_SID",
        "SENTINEL_AUTH_VALUE",
        "theme=light",
    ):
        assert sentinel not in rendered
