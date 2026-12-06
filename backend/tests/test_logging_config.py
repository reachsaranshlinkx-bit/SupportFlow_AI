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
    assert kwargs["force"] is True
    assert len(kwargs["handlers"]) == 1
    handler = kwargs["handlers"][0]
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stdout
    assert isinstance(handler.formatter, StructuredJsonFormatter)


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
            return "opaque-representation"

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
    record.password = "super-secret-password"
    record.api_key = "sk-live-secret"
    record.nested = {
        "access_token": "tok-123",
        "safe_code": "ArchiveObjectConflict",
    }

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert parsed["opaque"] == "opaque-representation"
    assert parsed["non_finite"] == "nan"
    assert parsed["password"] == "[REDACTED]"
    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["nested"]["access_token"] == "[REDACTED]"
    assert parsed["nested"]["safe_code"] == "ArchiveObjectConflict"
    assert "super-secret-password" not in rendered
    assert "sk-live-secret" not in rendered
    assert "tok-123" not in rendered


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
