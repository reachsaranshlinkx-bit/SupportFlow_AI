"""Unit tests for app/schemas/knowledge.py — Phase 6.3.3.2.2.

Covers:
- KnowledgeDocumentUploadForm field validation (required fields, slug format,
  tag parsing, length bounds, trimming).
- KnowledgeDocumentVersionResponse construction from attribute dict.
- KnowledgeDocumentUploadResponse construction from attribute dict.
- Security: storage_key and source_file_sha256 must NOT appear in response schema.
- ALLOWED_MIME_TYPES constant contents.

No DB connections, no storage, no HTTP client.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas.knowledge import (
    ALLOWED_MIME_TYPES,
    MAX_TAGS_PER_DOCUMENT,
    KnowledgeDocumentUploadForm,
    KnowledgeDocumentUploadResponse,
    KnowledgeDocumentVersionResponse,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_NOW = datetime(2026, 11, 30, 18, 0, 0, tzinfo=UTC)
_UUID_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
_UUID_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
_UUID_C = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")


def _valid_form(**overrides: object) -> dict:
    """Return a minimal valid KnowledgeDocumentUploadForm payload."""
    base: dict = {
        "title": "Getting Started Guide",
        "slug": "getting-started",
        "category": "onboarding",
        "version_label": "v1.0",
    }
    base.update(overrides)
    return base


def _valid_version_attrs(**overrides: object) -> dict:
    """Return a minimal valid KnowledgeDocumentVersionResponse attribute dict."""
    base: dict = {
        "id": _UUID_A,
        "document_id": _UUID_B,
        "workspace_id": _UUID_C,
        "version_number": 1,
        "version_label": "v1.0",
        "source_type": "upload",
        "processing_status": "pending",
        "mime_type": "application/pdf",
        "size_bytes": 1024,
        "original_filename": "guide.pdf",
        "created_at": _NOW,
    }
    base.update(overrides)
    return base


def _valid_response_attrs(**overrides: object) -> dict:
    """Return a minimal valid KnowledgeDocumentUploadResponse attribute dict."""
    base: dict = {
        "document_id": _UUID_A,
        "knowledge_base_id": _UUID_B,
        "workspace_id": _UUID_C,
        "display_id": "DOC-A1B2C3D4",
        "title": "Getting Started Guide",
        "slug": "getting-started",
        "category": "onboarding",
        "status": "draft",
        "tags": ["faq", "onboarding"],
        "summary": None,
        "created_at": _NOW,
        "version": _valid_version_attrs(),
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — required fields
# ---------------------------------------------------------------------------


class TestUploadFormRequiredFields:
    def test_valid_minimal_form(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form())
        assert form.title == "Getting Started Guide"
        assert form.slug == "getting-started"
        assert form.category == "onboarding"
        assert form.version_label == "v1.0"
        assert form.tags == []
        assert form.summary is None
        assert form.change_summary is None

    def test_missing_title_raises(self) -> None:
        with pytest.raises(ValidationError, match="title"):
            KnowledgeDocumentUploadForm(**_valid_form(title=None))  # type: ignore[arg-type]

    def test_missing_slug_raises(self) -> None:
        with pytest.raises(ValidationError, match="slug"):
            KnowledgeDocumentUploadForm(**_valid_form(slug=None))  # type: ignore[arg-type]

    def test_missing_category_raises(self) -> None:
        with pytest.raises(ValidationError, match="category"):
            KnowledgeDocumentUploadForm(**_valid_form(category=None))  # type: ignore[arg-type]

    def test_missing_version_label_raises(self) -> None:
        with pytest.raises(ValidationError, match="version_label"):
            KnowledgeDocumentUploadForm(**_valid_form(version_label=None))  # type: ignore[arg-type]

    def test_extra_field_forbidden(self) -> None:
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            KnowledgeDocumentUploadForm(**_valid_form(unknown_field="x"))

    def test_display_id_not_accepted(self) -> None:
        """display_id must not be a form field — server generates it."""
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            KnowledgeDocumentUploadForm(**_valid_form(display_id="DOC-XXXX"))


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — title validation
# ---------------------------------------------------------------------------


class TestUploadFormTitleValidation:
    def test_title_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(title="  Trimmed Title  "))
        assert form.title == "Trimmed Title"

    def test_title_empty_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot be empty"):
            KnowledgeDocumentUploadForm(**_valid_form(title="   "))

    def test_title_max_length_accepted(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(title="a" * 255))
        assert len(form.title) == 255

    def test_title_exceeds_max_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed 255"):
            KnowledgeDocumentUploadForm(**_valid_form(title="a" * 256))


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — slug validation
# ---------------------------------------------------------------------------


class TestUploadFormSlugValidation:
    @pytest.mark.parametrize(
        "slug",
        [
            "simple",
            "with-hyphens",
            "abc123",
            "a1b2-c3d4",
        ],
    )
    def test_valid_slugs(self, slug: str) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(slug=slug))
        assert form.slug == slug

    def test_slug_uppercased_input_lowercased(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(slug="  Getting-Started  "))
        assert form.slug == "getting-started"

    @pytest.mark.parametrize(
        "bad_slug",
        [
            # NOTE: uppercase-only input ("UPPERCASE") is NOT rejected — the validator
            # auto-lowercases it.  See test_slug_uppercased_input_lowercased above.
            "has space",
            "-leading-hyphen",
            "trailing-hyphen-",
            "double--hyphen",
            "has_underscore",
            "",
            "   ",
        ],
    )
    def test_invalid_slugs_raise(self, bad_slug: str) -> None:
        with pytest.raises(ValidationError):
            KnowledgeDocumentUploadForm(**_valid_form(slug=bad_slug))

    def test_slug_max_length_accepted(self) -> None:
        # 128-char slug: "a" repeated, valid format
        slug = "a" * 128
        form = KnowledgeDocumentUploadForm(**_valid_form(slug=slug))
        assert len(form.slug) == 128

    def test_slug_exceeds_max_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed 128"):
            KnowledgeDocumentUploadForm(**_valid_form(slug="a" * 129))


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — category validation
# ---------------------------------------------------------------------------


class TestUploadFormCategoryValidation:
    def test_category_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(category="  billing  "))
        assert form.category == "billing"

    def test_category_empty_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot be empty"):
            KnowledgeDocumentUploadForm(**_valid_form(category="   "))

    def test_category_max_length_accepted(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(category="a" * 64))
        assert len(form.category) == 64

    def test_category_exceeds_max_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed 64"):
            KnowledgeDocumentUploadForm(**_valid_form(category="a" * 65))


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — version_label validation
# ---------------------------------------------------------------------------


class TestUploadFormVersionLabelValidation:
    def test_version_label_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(version_label="  v1.0  "))
        assert form.version_label == "v1.0"

    def test_version_label_empty_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot be empty"):
            KnowledgeDocumentUploadForm(**_valid_form(version_label="   "))

    def test_version_label_max_length_accepted(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(version_label="v" * 32))
        assert len(form.version_label) == 32

    def test_version_label_exceeds_max_raises(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed 32"):
            KnowledgeDocumentUploadForm(**_valid_form(version_label="v" * 33))


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — tags parsing
# ---------------------------------------------------------------------------


class TestUploadFormTagsParsing:
    def test_tags_none_returns_empty_list(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags=None))
        assert form.tags == []

    def test_tags_omitted_returns_empty_list(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form())
        assert form.tags == []

    def test_tags_single(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags="faq"))
        assert form.tags == ["faq"]

    def test_tags_multiple(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags="faq,returns,shipping"))
        assert form.tags == ["faq", "returns", "shipping"]

    def test_tags_uppercased_lowercased(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags="FAQ,Returns"))
        assert form.tags == ["faq", "returns"]

    def test_tags_whitespace_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags=" faq , returns "))
        assert form.tags == ["faq", "returns"]

    def test_tags_duplicates_deduplicated(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags="faq,FAQ,faq"))
        assert form.tags == ["faq"]

    def test_tags_empty_tokens_skipped(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(tags="faq,,returns,"))
        assert form.tags == ["faq", "returns"]

    def test_tags_too_many_raises(self) -> None:
        too_many = ",".join(f"tag{i}" for i in range(MAX_TAGS_PER_DOCUMENT + 1))
        with pytest.raises(ValidationError, match="Too many tags"):
            KnowledgeDocumentUploadForm(**_valid_form(tags=too_many))

    def test_tag_token_too_long_raises(self) -> None:
        long_tag = "a" * 65  # MAX_DOC_TAG_LENGTH = 64
        with pytest.raises(ValidationError, match="exceeds 64 characters"):
            KnowledgeDocumentUploadForm(**_valid_form(tags=long_tag))

    def test_tag_exactly_max_length_accepted(self) -> None:
        max_tag = "a" * 64
        form = KnowledgeDocumentUploadForm(**_valid_form(tags=max_tag))
        assert form.tags == [max_tag]


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadForm — optional fields
# ---------------------------------------------------------------------------


class TestUploadFormOptionalFields:
    def test_summary_trimmed_to_none_when_blank(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(summary="   "))
        assert form.summary is None

    def test_summary_stored_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(summary="  A summary.  "))
        assert form.summary == "A summary."

    def test_change_summary_trimmed_to_none_when_blank(self) -> None:
        form = KnowledgeDocumentUploadForm(**_valid_form(change_summary="   "))
        assert form.change_summary is None

    def test_change_summary_stored_trimmed(self) -> None:
        form = KnowledgeDocumentUploadForm(
            **_valid_form(change_summary="  Initial upload.  ")
        )
        assert form.change_summary == "Initial upload."


# ---------------------------------------------------------------------------
# KnowledgeDocumentVersionResponse — construction and security
# ---------------------------------------------------------------------------


class TestVersionResponse:
    def test_valid_construction_from_dict(self) -> None:
        resp = KnowledgeDocumentVersionResponse(**_valid_version_attrs())
        assert resp.version_number == 1
        assert resp.source_type.value == "upload"
        assert resp.processing_status.value == "pending"
        assert resp.mime_type == "application/pdf"
        assert resp.size_bytes == 1024
        assert resp.original_filename == "guide.pdf"

    def test_storage_key_field_absent(self) -> None:
        """storage_key must not be a field on the version response schema."""
        resp = KnowledgeDocumentVersionResponse(**_valid_version_attrs())
        assert not hasattr(resp, "storage_key"), (
            "storage_key must not be exposed in KnowledgeDocumentVersionResponse"
        )

    def test_sha256_field_absent(self) -> None:
        """source_file_sha256 must not be a field on the version response schema."""
        resp = KnowledgeDocumentVersionResponse(**_valid_version_attrs())
        assert not hasattr(resp, "source_file_sha256"), (
            "source_file_sha256 must not be exposed in KnowledgeDocumentVersionResponse"
        )

    def test_version_number_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            KnowledgeDocumentVersionResponse(**_valid_version_attrs(version_number=0))

    def test_size_bytes_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            KnowledgeDocumentVersionResponse(**_valid_version_attrs(size_bytes=0))

    def test_nullable_optional_fields(self) -> None:
        resp = KnowledgeDocumentVersionResponse(
            **_valid_version_attrs(
                mime_type=None, size_bytes=None, original_filename=None
            )
        )
        assert resp.mime_type is None
        assert resp.size_bytes is None
        assert resp.original_filename is None

    def test_serialization_excludes_internal_fields(self) -> None:
        resp = KnowledgeDocumentVersionResponse(**_valid_version_attrs())
        dumped = resp.model_dump()
        assert "storage_key" not in dumped
        assert "source_file_sha256" not in dumped
        assert "extracted_text" not in dumped
        assert "processing_error" not in dumped


# ---------------------------------------------------------------------------
# KnowledgeDocumentUploadResponse — construction and security
# ---------------------------------------------------------------------------


class TestUploadResponse:
    def test_valid_construction_from_dict(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        assert resp.display_id == "DOC-A1B2C3D4"
        assert resp.status.value == "draft"
        assert resp.tags == ["faq", "onboarding"]
        assert isinstance(resp.version, KnowledgeDocumentVersionResponse)

    def test_storage_key_field_absent(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        assert not hasattr(resp, "storage_key"), (
            "storage_key must not be exposed in KnowledgeDocumentUploadResponse"
        )

    def test_created_by_user_id_field_absent(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        assert not hasattr(resp, "created_by_user_id"), (
            "created_by_user_id must not be exposed in KnowledgeDocumentUploadResponse"
        )

    def test_current_version_id_field_absent(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        assert not hasattr(resp, "current_version_id"), (
            "current_version_id must not be exposed (use version.id)"
        )

    def test_nested_version_id_accessible(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        assert resp.version.id == _UUID_A

    def test_tags_defaults_to_empty_list(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs(tags=[]))
        assert resp.tags == []

    def test_summary_nullable(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs(summary=None))
        assert resp.summary is None

    def test_serialization_includes_required_fields(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        dumped = resp.model_dump()
        for field in (
            "document_id",
            "knowledge_base_id",
            "workspace_id",
            "display_id",
            "title",
            "slug",
            "category",
            "status",
            "tags",
            "created_at",
            "version",
        ):
            assert field in dumped, f"Expected field '{field}' in response"

    def test_serialization_excludes_private_fields(self) -> None:
        resp = KnowledgeDocumentUploadResponse(**_valid_response_attrs())
        dumped = resp.model_dump()
        assert "storage_key" not in dumped
        assert "current_version_id" not in dumped
        assert "created_by_user_id" not in dumped
        # Nested version must also exclude private fields
        assert "storage_key" not in dumped["version"]
        assert "source_file_sha256" not in dumped["version"]


# ---------------------------------------------------------------------------
# ALLOWED_MIME_TYPES constant
# ---------------------------------------------------------------------------


class TestAllowedMimeTypes:
    def test_is_frozenset(self) -> None:
        assert isinstance(ALLOWED_MIME_TYPES, frozenset)

    @pytest.mark.parametrize(
        "mime",
        [
            "application/pdf",
            "text/plain",
            "text/markdown",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ],
    )
    def test_accepted_types_present(self, mime: str) -> None:
        assert mime in ALLOWED_MIME_TYPES

    @pytest.mark.parametrize(
        "bad_mime",
        [
            "application/octet-stream",
            "image/png",
            "image/jpeg",
            "application/zip",
            "text/html",
            "application/javascript",
            "text/csv",
        ],
    )
    def test_dangerous_types_absent(self, bad_mime: str) -> None:
        assert bad_mime not in ALLOWED_MIME_TYPES

    def test_allowlist_has_exactly_five_types(self) -> None:
        """Explicit count guard — any addition requires a deliberate test update."""
        assert len(ALLOWED_MIME_TYPES) == 5
