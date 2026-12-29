"""SupportFlow Knowledge Base Pydantic Schemas.

Defines request and response schemas for the Knowledge Base document upload,
read, and semantic search APIs.

Conventions followed from existing schemas (auth.py, ticket.py, workspace.py):
- Pydantic v2 ``BaseModel`` with ``model_config = ConfigDict(...)`` class attr.
- ``from_attributes=True`` on every response schema that maps from an ORM obj.
- ``extra="forbid"`` on every *request* schema to prevent unexpected fields.
- Standalone helper functions (``_validate_*``) for reusable field validators.
- Length constants mirrored from ``app.models.knowledge`` to stay in sync.
- ``__all__`` listing all public names at the bottom of the file.

Security notes:
- ``storage_key`` and ``source_file_sha256`` are intentionally absent from all
  response schemas — private storage paths and checksums must not leak to
  API consumers.
- ``original_filename`` is included in the version response as an audit field;
  it is the sanitised, server-truncated copy of the client-supplied filename and
  carries no security risk on its own.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.core.config import settings
from app.models.knowledge import (
    MAX_DOC_CATEGORY_LENGTH,
    MAX_DOC_SLUG_LENGTH,
    MAX_DOC_TAG_LENGTH,
    MAX_DOC_TITLE_LENGTH,
    MAX_ORIGINAL_FILENAME_LENGTH,
    MAX_VERSION_LABEL_LENGTH,
    KnowledgeDocumentStatus,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)

# ---------------------------------------------------------------------------
# Schema-level constants
# ---------------------------------------------------------------------------

# Slug format must match the DB CHECK constraint on knowledge_documents.slug
# and the model @validates("slug") pattern: ^[a-z0-9]+(-[a-z0-9]+)*$
_SLUG_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Maximum number of tags accepted in a single upload request.
# The model stores tags as a PostgreSQL ARRAY(String(64)); no DB-level count
# constraint exists, but we guard against trivially oversized payloads.
MAX_TAGS_PER_DOCUMENT = 50

# MIME types accepted for document upload.
# filetype / server-side sniffing must confirm one of these before the file
# reaches storage.  This set is intentionally narrow — only formats for which
# the downstream text-extraction pipeline will be built.
ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "text/plain",
        "text/markdown",
        "application/msword",  # legacy .doc
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",  # .docx
    }
)


# ---------------------------------------------------------------------------
# Field validators (reusable standalone functions)
# ---------------------------------------------------------------------------


def _validate_non_empty_str(v: Any, field_name: str, max_len: int) -> str:
    """Normalize and validate a required non-empty string field."""
    if not isinstance(v, str):
        raise ValueError(f"{field_name} must be a string.")  # noqa: TRY004
    trimmed = v.strip()
    if not trimmed:
        raise ValueError(f"{field_name} cannot be empty or whitespace.")
    if len(trimmed) > max_len:
        raise ValueError(
            f"{field_name} cannot exceed {max_len} characters: {len(trimmed)}"
        )
    return trimmed


def _validate_slug(v: Any) -> str:
    """Normalize and validate a document slug against project slug format rules."""
    if not isinstance(v, str):
        raise ValueError("slug must be a string.")  # noqa: TRY004
    normalized = v.strip().lower()
    if not normalized:
        raise ValueError("slug cannot be empty.")
    if len(normalized) > MAX_DOC_SLUG_LENGTH:
        raise ValueError(
            f"slug cannot exceed {MAX_DOC_SLUG_LENGTH} characters: {len(normalized)}"
        )
    if not _SLUG_REGEX.match(normalized):
        raise ValueError(
            f"Invalid slug format: '{normalized}'. "
            "Slug must consist of lowercase alphanumeric characters separated by "
            "single hyphens, with no spaces, uppercase letters, or leading/trailing/"
            "consecutive hyphens."
        )
    return normalized


def _validate_tags_string(v: Any) -> list[str]:
    """Parse a comma-separated tags string into a deduplicated list of tag tokens.

    - Each token is stripped and lowercased.
    - Empty tokens (e.g. trailing commas) are silently skipped.
    - Tokens exceeding MAX_DOC_TAG_LENGTH are rejected with a 422.
    - Duplicate tokens are removed (first occurrence wins).
    - Total tag count is capped at MAX_TAGS_PER_DOCUMENT.
    """
    if v is None:
        return []
    if not isinstance(v, str):
        raise ValueError("tags must be a comma-separated string or omitted.")  # noqa: TRY004
    seen: list[str] = []
    for raw in v.split(","):
        token = raw.strip().lower()
        if not token:
            continue
        if len(token) > MAX_DOC_TAG_LENGTH:
            raise ValueError(
                f"Tag token exceeds {MAX_DOC_TAG_LENGTH} characters: '{token}'"
            )
        if token not in seen:
            seen.append(token)
    if len(seen) > MAX_TAGS_PER_DOCUMENT:
        raise ValueError(
            f"Too many tags: {len(seen)} provided, maximum is {MAX_TAGS_PER_DOCUMENT}."
        )
    return seen


# ---------------------------------------------------------------------------
# Upload form schema
# ---------------------------------------------------------------------------


class KnowledgeDocumentUploadForm(BaseModel):
    """Validated metadata fields submitted alongside the uploaded file.

    This schema covers only the *form fields* of the multipart/form-data
    request — the binary ``file`` field is handled directly by FastAPI's
    ``UploadFile`` parameter and is not included here.

    All string fields are trimmed.  Slug is lowercased and format-validated.
    Tags are parsed from a comma-separated string into a list.

    ``display_id`` is intentionally **absent** — it is auto-generated
    server-side as ``DOC-{uuid4().hex[:8].upper()}`` to guarantee uniqueness
    and to avoid requiring the client to know the generation strategy.

    ``extra="forbid"`` prevents any undeclared fields from reaching the
    service layer.
    """

    title: str = Field(
        ...,
        max_length=MAX_DOC_TITLE_LENGTH,
        description="Document title (1–255 characters, trimmed).",
    )
    slug: str = Field(
        ...,
        max_length=MAX_DOC_SLUG_LENGTH,
        description=(
            "URL-safe document slug.  Must match ^[a-z0-9]+(-[a-z0-9]+)*$.  "
            "Automatically lowercased and trimmed."
        ),
    )
    category: str = Field(
        ...,
        max_length=MAX_DOC_CATEGORY_LENGTH,
        description="Category label for grouping documents (1–64 characters).",
    )
    version_label: str = Field(
        ...,
        max_length=MAX_VERSION_LABEL_LENGTH,
        description='Version label for this revision, e.g. "v1.0" (1–32 characters).',
    )
    summary: str | None = Field(
        default=None,
        description="Optional short description of the document.",
    )
    tags: list[str] = Field(
        default_factory=list,
        description=(
            "Parsed tag list.  On input, supply a comma-separated string, e.g. "
            "'faq,returns,shipping'.  "
            f"Each tag must be ≤{MAX_DOC_TAG_LENGTH} chars; max {MAX_TAGS_PER_DOCUMENT} tags.  "
            "Tags are lowercased, stripped, and deduplicated automatically."
        ),
    )
    change_summary: str | None = Field(
        default=None,
        description="Optional human-readable note describing changes in this version.",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("title", mode="before")
    @classmethod
    def validate_title(cls, v: Any) -> str:
        return _validate_non_empty_str(v, "title", MAX_DOC_TITLE_LENGTH)

    @field_validator("slug", mode="before")
    @classmethod
    def validate_slug(cls, v: Any) -> str:
        return _validate_slug(v)

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, v: Any) -> str:
        return _validate_non_empty_str(v, "category", MAX_DOC_CATEGORY_LENGTH)

    @field_validator("version_label", mode="before")
    @classmethod
    def validate_version_label(cls, v: Any) -> str:
        return _validate_non_empty_str(v, "version_label", MAX_VERSION_LABEL_LENGTH)

    @field_validator("summary", mode="before")
    @classmethod
    def validate_summary(cls, v: Any) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("summary must be a string.")  # noqa: TRY004
        trimmed = v.strip()
        return trimmed if trimmed else None

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, v: Any) -> list[str]:
        """Parse comma-separated tags string into a deduplicated list; always returns a list."""
        return _validate_tags_string(v)

    @field_validator("change_summary", mode="before")
    @classmethod
    def validate_change_summary(cls, v: Any) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("change_summary must be a string.")  # noqa: TRY004
        trimmed = v.strip()
        return trimmed if trimmed else None


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class KnowledgeDocumentVersionResponse(BaseModel):
    """Public metadata for a single document version.

    Returned as the nested ``version`` field inside
    ``KnowledgeDocumentUploadResponse``.

    **Intentionally omitted fields (must not reach API consumers):**
    - ``storage_key`` — private filesystem/object-storage path.
    - ``source_file_sha256`` — internal integrity checksum.
    - ``extracted_text`` — raw text extraction result (not yet populated).
    - ``extracted_text_sha256`` — not yet populated.
    - ``processing_error`` — internal diagnostic field.

    **Included audit fields:**
    - ``original_filename`` — sanitized copy of the client-supplied filename;
      safe to expose as it is stored verbatim with no path traversal risk.
    - ``mime_type`` — server-detected MIME, useful for display/download logic.
    - ``size_bytes`` — file size in bytes.
    """

    id: uuid.UUID = Field(..., description="Version unique identifier.")
    document_id: uuid.UUID = Field(..., description="Parent document identifier.")
    workspace_id: uuid.UUID = Field(..., description="Owning workspace identifier.")
    version_number: int = Field(
        ..., ge=1, description="Monotonically increasing version counter (starts at 1)."
    )
    version_label: str = Field(
        ..., description='Human-readable version label, e.g. "v1.0".'
    )
    source_type: KnowledgeSourceType = Field(
        ...,
        description='Origin of this version.  Always "upload" for file uploads.',
    )
    processing_status: KnowledgeProcessingStatus = Field(
        ...,
        description='Text-extraction pipeline state.  Always "pending" immediately after upload.',
    )
    mime_type: str | None = Field(
        default=None,
        description="Server-detected MIME type of the uploaded file.",
    )
    size_bytes: int | None = Field(
        default=None,
        ge=1,
        description="Stored file size in bytes (always ≥ 1 for uploads).",
    )
    original_filename: str | None = Field(
        default=None,
        max_length=MAX_ORIGINAL_FILENAME_LENGTH,
        description="Sanitized original filename as supplied by the client.",
    )
    created_at: datetime = Field(..., description="Version creation timestamp (UTC).")

    model_config = ConfigDict(from_attributes=True)


class KnowledgeDocumentUploadResponse(BaseModel):
    """201 Created response for a successful document upload.

    Returned immediately after the document record and its first version have
    been atomically committed to the database and the file has been persisted
    to private storage.

    The nested ``version`` field contains the full ``KnowledgeDocumentVersionResponse``
    for the newly created version (always version 1 for first uploads).

    **Intentionally omitted fields:**
    - ``storage_key`` — private storage path.
    - ``source_file_sha256`` — internal checksum.
    - ``current_version_id`` — redundant; use ``version.id``.
    - ``created_by_user_id`` — not in public response (use audit logs).
    """

    document_id: uuid.UUID = Field(
        ..., description="Newly created document identifier."
    )
    knowledge_base_id: uuid.UUID = Field(
        ..., description="Knowledge base that owns this document."
    )
    workspace_id: uuid.UUID = Field(..., description="Owning workspace identifier.")
    display_id: str = Field(
        ...,
        description='Server-generated workspace-unique display ID, e.g. "DOC-A1B2C3D4".',
    )
    title: str = Field(..., description="Document title.")
    slug: str = Field(..., description="URL-safe document slug (lowercased).")
    category: str = Field(..., description="Document category label.")
    status: KnowledgeDocumentStatus = Field(
        ...,
        description='Lifecycle status.  Always "draft" immediately after upload.',
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Normalized, deduplicated tag list.",
    )
    summary: str | None = Field(default=None, description="Optional document summary.")
    created_at: datetime = Field(..., description="Document creation timestamp (UTC).")
    version: KnowledgeDocumentVersionResponse = Field(
        ...,
        description="Metadata for the first (current) document version.",
    )

    model_config = ConfigDict(from_attributes=True)


class KnowledgeBaseResponse(BaseModel):
    """Public Knowledge Base summary."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    is_default: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class KnowledgeBaseListResponse(BaseModel):
    """List of Knowledge Bases in a workspace."""

    items: list[KnowledgeBaseResponse]


class KnowledgeDocumentSummaryResponse(BaseModel):
    """Public Knowledge Document summary with current version processing status."""

    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    workspace_id: uuid.UUID
    display_id: str
    title: str
    slug: str
    category: str
    status: KnowledgeDocumentStatus
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None
    current_version_id: uuid.UUID | None = None
    processing_status: KnowledgeProcessingStatus | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class KnowledgeDocumentListResponse(BaseModel):
    """Paginated list of Knowledge Documents in a Knowledge Base."""

    items: list[KnowledgeDocumentSummaryResponse]
    total: int


class KnowledgeDocumentDetailResponse(BaseModel):
    """Detailed Knowledge Document metadata and current version status."""

    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    workspace_id: uuid.UUID
    display_id: str
    title: str
    slug: str
    category: str
    status: KnowledgeDocumentStatus
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None
    created_at: datetime
    updated_at: datetime
    revision: int = Field(..., ge=1)
    published_version_id: uuid.UUID | None = None
    published_at: datetime | None = None
    published_by_user_id: uuid.UUID | None = None
    current_version: KnowledgeDocumentVersionResponse | None = None

    model_config = ConfigDict(from_attributes=True)


class KnowledgeSearchRequest(BaseModel):
    """Request payload for semantic Knowledge Base search."""

    query: str = Field(..., min_length=1, max_length=2000)
    top_k: StrictInt | None = Field(
        default=None, ge=1, le=settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("query")
    @classmethod
    def validate_query_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Search query cannot be empty or whitespace.")
        return trimmed


class KnowledgeSearchCitationResponse(BaseModel):
    """Structured source citation from semantic retrieval."""

    document_id: uuid.UUID
    document_title: str
    version_id: uuid.UUID
    chunk_id: uuid.UUID
    chunk_index: int
    heading: str | None = None
    section_number: str | None = None
    similarity_score: float
    excerpt: str


class KnowledgeSearchResponse(BaseModel):
    """Semantic search response containing ranked source citations."""

    knowledge_base_id: uuid.UUID
    query: str
    citations: list[KnowledgeSearchCitationResponse]


class KnowledgeAskRequest(BaseModel):
    """Request payload for grounded RAG question answering."""

    query: str = Field(..., min_length=1, max_length=2000)
    top_k: StrictInt | None = Field(
        default=None, ge=1, le=settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("query")
    @classmethod
    def validate_query_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Question query cannot be empty or whitespace.")
        return trimmed


class KnowledgeAskClaimResponse(BaseModel):
    """Single factual claim with validated per-request citation IDs."""

    text: str
    citation_ids: list[str]


class KnowledgeAskCitationResponse(BaseModel):
    """Database-backed source citation paired with its per-request citation ID."""

    citation_id: str
    document_id: uuid.UUID
    document_title: str
    version_id: uuid.UUID
    chunk_id: uuid.UUID
    chunk_index: int
    heading: str | None = None
    section_number: str | None = None
    similarity_score: float
    excerpt: str


class KnowledgeAskResponse(BaseModel):
    """Grounded RAG answer response with claim-level citations."""

    knowledge_base_id: uuid.UUID
    query: str
    claims: list[KnowledgeAskClaimResponse]
    citations: list[KnowledgeAskCitationResponse]
    insufficient_evidence: bool
    model: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class KnowledgeDocumentPublishRequest(BaseModel):
    """Request payload for publishing a Knowledge Document pinned to a version."""

    expected_version_id: uuid.UUID
    expected_revision: StrictInt = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")


class KnowledgeDocumentTransitionRequest(BaseModel):
    """Request payload for unpublish, archive, and return-to-draft transitions."""

    expected_revision: StrictInt = Field(..., ge=1)

    model_config = ConfigDict(extra="forbid")


class KnowledgeDocumentTransitionResponse(BaseModel):
    """Sanitized response for Knowledge Document publishing state transitions."""

    document_id: uuid.UUID
    workspace_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    status: str
    current_version_id: uuid.UUID | None = None
    published_version_id: uuid.UUID | None = None
    revision: int
    idempotent: bool


# ---------------------------------------------------------------------------
# Public API surface
# ---------------------------------------------------------------------------

__all__ = [
    # Constants
    "ALLOWED_MIME_TYPES",
    "MAX_TAGS_PER_DOCUMENT",
    # Schemas
    "KnowledgeAskCitationResponse",
    "KnowledgeAskClaimResponse",
    "KnowledgeAskRequest",
    "KnowledgeAskResponse",
    "KnowledgeBaseListResponse",
    "KnowledgeBaseResponse",
    "KnowledgeDocumentDetailResponse",
    "KnowledgeDocumentListResponse",
    "KnowledgeDocumentPublishRequest",
    "KnowledgeDocumentSummaryResponse",
    "KnowledgeDocumentTransitionRequest",
    "KnowledgeDocumentTransitionResponse",
    "KnowledgeDocumentUploadForm",
    "KnowledgeDocumentUploadResponse",
    "KnowledgeDocumentVersionResponse",
    "KnowledgeSearchCitationResponse",
    "KnowledgeSearchRequest",
    "KnowledgeSearchResponse",
    # Validators (exposed for use in the endpoint layer)
    "_validate_tags_string",
]
