"""Unit tests for archive storage-key contract and legacy key handling."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest

from app.services.knowledge_document_upload_archive_batch import (
    ARCHIVE_STORAGE_NAMESPACE,
    build_archive_storage_key,
    validate_archive_storage_key,
)
from app.services.storage.exceptions import InvalidStorageKeyError
from app.services.storage.local import LocalStorage


def test_build_archive_storage_key_is_deterministic_and_two_segment() -> None:
    """Generated keys must use namespace/<32-lowercase-hex> deterministically."""
    batch_id = uuid4()

    first = build_archive_storage_key(batch_id)
    second = build_archive_storage_key(batch_id)

    assert first == second
    assert first == f"{ARCHIVE_STORAGE_NAMESPACE}/{batch_id.hex}"

    parts = first.split("/")
    assert len(parts) == 2
    assert parts[0] == ARCHIVE_STORAGE_NAMESPACE
    assert re.fullmatch(r"[a-f0-9]{32}", parts[1])


def test_local_storage_and_contract_accept_generated_archive_key() -> None:
    """Generated archive keys must pass LocalStorage._parse_key and contract check."""
    batch_id = uuid4()
    key = build_archive_storage_key(batch_id)

    assert LocalStorage._parse_key(key) == (ARCHIVE_STORAGE_NAMESPACE, batch_id.hex)
    assert validate_archive_storage_key(key) == (
        ARCHIVE_STORAGE_NAMESPACE,
        batch_id.hex,
    )


@pytest.mark.parametrize(
    "invalid_key",
    [
        f"knowledge-upload-archives/v1/{uuid4()}/records.jsonl",
        f"knowledge-upload-archives/v1/{uuid4().hex}/records.jsonl",
        f"knowledge-documents/{uuid4().hex}",
        f"knowledge-upload-archives/{uuid4()}",
        f"knowledge-upload-archives/{uuid4().hex.upper()}",
        "knowledge-upload-archives/../escape",
        "",
    ],
)
def test_legacy_and_invalid_archive_keys_fail_closed(invalid_key: str) -> None:
    """Legacy nested keys and invalid keys must be rejected without rewriting."""
    with pytest.raises(InvalidStorageKeyError):
        validate_archive_storage_key(invalid_key)
