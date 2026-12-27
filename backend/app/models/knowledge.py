"""SupportFlow Knowledge Base Domain Models.

This module defines the SQLAlchemy 2.0 domain models for the Knowledge Base and RAG
subsystem, enforcing tenant workspace isolation, composite foreign key integrity,
and immutability patterns:

1. KnowledgeBase: Root container for categorized documentation within a workspace.
2. KnowledgeDocument: Multi-tenant document metadata with version pointer.
3. KnowledgeDocumentVersion: Immutable document revision storing source metadata and text.
4. DocumentChunk: Text slices partitioned by workspace, document, and version.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import expression

from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.workspace import Workspace

# Field length bounds
MAX_KB_NAME_LENGTH = 255
MAX_KB_SLUG_LENGTH = 63
MAX_DOC_DISPLAY_ID_LENGTH = 32
MAX_DOC_TITLE_LENGTH = 255
MAX_DOC_SLUG_LENGTH = 128
MAX_DOC_CATEGORY_LENGTH = 64
MAX_DOC_STATUS_LENGTH = 32
MAX_DOC_TAG_LENGTH = 64
MAX_VERSION_LABEL_LENGTH = 32
MAX_SOURCE_TYPE_LENGTH = 32
MAX_STORAGE_KEY_LENGTH = 512
MAX_ORIGINAL_FILENAME_LENGTH = 255
MAX_MIME_TYPE_LENGTH = 128
MAX_SHA256_LENGTH = 64
MAX_PROCESSING_STATUS_LENGTH = 32
MAX_CHUNK_SECTION_LENGTH = 64
MAX_CHUNK_HEADING_LENGTH = 255
MAX_EMBEDDING_MODEL_LENGTH = 128
EMBEDDING_DIMENSIONS = 1536

# Validation regular expressions
SLUG_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA256_REGEX = re.compile(r"^[a-f0-9]{64}$")


class KnowledgeDocumentStatus(StrEnum):
    """Allowed lifecycle statuses for knowledge documents."""

    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class KnowledgeSourceType(StrEnum):
    """Origin source of a document version."""

    EDITOR = "editor"
    UPLOAD = "upload"
    API = "api"


class KnowledgeProcessingStatus(StrEnum):
    """Text extraction, chunking, and embedding processing states."""

    PENDING = "pending"
    EXTRACTING = "extracting"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXED = "indexed"
    FAILED = "failed"


class KnowledgeBase(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Knowledge Base model grouping related documentation within a workspace.

    Enforces workspace isolation, unique slug per workspace (active records),
    and at most one default knowledge base per tenant workspace.
    """

    __tablename__ = "knowledge_bases"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(MAX_KB_NAME_LENGTH),
        nullable=False,
    )
    slug: Mapped[str] = mapped_column(
        String(MAX_KB_SLUG_LENGTH),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=expression.false(),
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_knowledge_bases_workspace_id_id",
        ),
        Index("ix_knowledge_bases_workspace_id", "workspace_id"),
        Index(
            "uq_knowledge_bases_workspace_id_lower_slug",
            "workspace_id",
            func.lower(slug),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_knowledge_bases_single_default",
            "workspace_id",
            unique=True,
            postgresql_where=text("is_default = TRUE AND deleted_at IS NULL"),
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="name_not_empty",
        ),
        CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="slug_format",
        ),
    )

    # Relationships
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        foreign_keys=[workspace_id],
        lazy="raise",
    )
    documents: Mapped[list[KnowledgeDocument]] = relationship(
        "KnowledgeDocument",
        back_populates="knowledge_base",
        foreign_keys="[KnowledgeDocument.workspace_id, KnowledgeDocument.knowledge_base_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("is_default", False)
        super().__init__(*args, **kwargs)

    @validates("name")
    def validate_name(self, key: str, value: str) -> str:
        """Validate knowledge base name is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Knowledge base name must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Knowledge base name cannot be empty or whitespace-only")
        if len(normalized) > MAX_KB_NAME_LENGTH:
            raise ValueError(
                f"Knowledge base name exceeds {MAX_KB_NAME_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("slug")
    def validate_slug(self, key: str, value: str) -> str:
        """Normalize and validate knowledge base slug."""
        if not isinstance(value, str):
            raise TypeError("Knowledge base slug must be a string")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Knowledge base slug cannot be empty")
        if len(normalized) > MAX_KB_SLUG_LENGTH:
            raise ValueError(
                f"Knowledge base slug exceeds {MAX_KB_SLUG_LENGTH} characters: {len(normalized)}"
            )
        if not SLUG_REGEX.match(normalized):
            raise ValueError(
                f"Invalid knowledge base slug format: '{normalized}'. Slug must consist of lowercase "
                "alphanumeric characters separated by single hyphens."
            )
        return normalized

    def __repr__(self) -> str:
        return f"<KnowledgeBase id={self.id} workspace_id={self.workspace_id} slug={self.slug!r}>"


class KnowledgeDocument(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Knowledge Document metadata entity.

    Tracks a single knowledge article, document, or guide within a knowledge base.
    Maintains a composite foreign key to its current version and cascades deletions
    to all owned versions.
    """

    __tablename__ = "knowledge_documents"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        default=None,
    )
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        default=None,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    display_id: Mapped[str] = mapped_column(
        String(MAX_DOC_DISPLAY_ID_LENGTH),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        String(MAX_DOC_TITLE_LENGTH),
        nullable=False,
    )
    slug: Mapped[str] = mapped_column(
        String(MAX_DOC_SLUG_LENGTH),
        nullable=False,
    )
    category: Mapped[str] = mapped_column(
        String(MAX_DOC_CATEGORY_LENGTH),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(MAX_DOC_STATUS_LENGTH),
        nullable=False,
        default=KnowledgeDocumentStatus.DRAFT,
        server_default=text("'draft'"),
    )
    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(MAX_DOC_TAG_LENGTH)),
        nullable=False,
        default=list,
        server_default=text("'{}'"),
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_knowledge_documents_workspace_id_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "display_id",
            name="uq_knowledge_documents_workspace_id_display_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "knowledge_base_id"],
            ["knowledge_bases.workspace_id", "knowledge_bases.id"],
            name="fk_kdocs_workspace_kb",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "id", "current_version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_knowledge_documents_current_version",
            ondelete="NO ACTION",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["workspace_id", "id", "published_version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_knowledge_documents_published_version",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(status = 'published' AND published_version_id IS NOT NULL) "
            "OR (status != 'published' AND published_version_id IS NULL)",
            name="published_version_consistency",
        ),
        CheckConstraint(
            "revision >= 1",
            name="revision_positive",
        ),
        Index("ix_knowledge_documents_workspace_id", "workspace_id"),
        Index("ix_knowledge_documents_knowledge_base_id", "knowledge_base_id"),
        Index(
            "uq_knowledge_documents_workspace_id_lower_slug",
            "workspace_id",
            func.lower(slug),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_knowledge_documents_workspace_id_status", "workspace_id", "status"),
        Index(
            "ix_knowledge_documents_workspace_id_category", "workspace_id", "category"
        ),
        Index("ix_knowledge_documents_created_by_user_id", "created_by_user_id"),
        CheckConstraint(
            "status IN ('draft', 'under_review', 'published', 'archived')",
            name="status_valid",
        ),
        CheckConstraint(
            "length(trim(title)) > 0",
            name="title_not_empty",
        ),
        CheckConstraint(
            "length(trim(display_id)) > 0",
            name="display_id_not_empty",
        ),
        CheckConstraint(
            "length(trim(category)) > 0",
            name="category_not_empty",
        ),
        CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="slug_format",
        ),
    )

    # Relationships
    knowledge_base: Mapped[KnowledgeBase] = relationship(
        "KnowledgeBase",
        back_populates="documents",
        foreign_keys=[workspace_id, knowledge_base_id],
        lazy="raise",
    )
    versions: Mapped[list[KnowledgeDocumentVersion]] = relationship(
        "KnowledgeDocumentVersion",
        back_populates="document",
        foreign_keys="[KnowledgeDocumentVersion.workspace_id, KnowledgeDocumentVersion.document_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    current_version: Mapped[KnowledgeDocumentVersion | None] = relationship(
        "KnowledgeDocumentVersion",
        foreign_keys="[KnowledgeDocument.workspace_id, KnowledgeDocument.id, KnowledgeDocument.current_version_id]",
        post_update=True,
        overlaps="documents,knowledge_base",
        lazy="raise",
    )
    published_version: Mapped[KnowledgeDocumentVersion | None] = relationship(
        "KnowledgeDocumentVersion",
        foreign_keys="[KnowledgeDocument.workspace_id, KnowledgeDocument.id, KnowledgeDocument.published_version_id]",
        post_update=True,
        overlaps="documents,knowledge_base,current_version",
        lazy="raise",
    )
    created_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[created_by_user_id],
        lazy="raise",
    )

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("status", KnowledgeDocumentStatus.DRAFT)
        kwargs.setdefault("tags", [])
        kwargs.setdefault("revision", 1)
        super().__init__(*args, **kwargs)

    @validates("display_id")
    def validate_display_id(self, key: str, value: str) -> str:
        """Validate display_id is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Display ID must be a string")
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Display ID cannot be empty or whitespace-only")
        if len(normalized) > MAX_DOC_DISPLAY_ID_LENGTH:
            raise ValueError(
                f"Display ID exceeds {MAX_DOC_DISPLAY_ID_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("title")
    def validate_title(self, key: str, value: str) -> str:
        """Validate title is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Title must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Title cannot be empty or whitespace-only")
        if len(normalized) > MAX_DOC_TITLE_LENGTH:
            raise ValueError(
                f"Title exceeds {MAX_DOC_TITLE_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("slug")
    def validate_slug(self, key: str, value: str) -> str:
        """Normalize and validate document slug."""
        if not isinstance(value, str):
            raise TypeError("Slug must be a string")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Slug cannot be empty")
        if len(normalized) > MAX_DOC_SLUG_LENGTH:
            raise ValueError(
                f"Slug exceeds {MAX_DOC_SLUG_LENGTH} characters: {len(normalized)}"
            )
        if not SLUG_REGEX.match(normalized):
            raise ValueError(
                f"Invalid slug format: '{normalized}'. Slug must consist of lowercase "
                "alphanumeric characters separated by single hyphens."
            )
        return normalized

    @validates("category")
    def validate_category(self, key: str, value: str) -> str:
        """Validate category is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Category must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Category cannot be empty or whitespace-only")
        if len(normalized) > MAX_DOC_CATEGORY_LENGTH:
            raise ValueError(
                f"Category exceeds {MAX_DOC_CATEGORY_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("status")
    def validate_status(self, key: str, value: str) -> str:
        """Validate document status against allowed enum values."""
        if isinstance(value, KnowledgeDocumentStatus):
            return str(value.value)
        if not isinstance(value, str):
            raise TypeError("Status must be a string or KnowledgeDocumentStatus enum")
        valid_statuses = {s.value for s in KnowledgeDocumentStatus}
        if value not in valid_statuses:
            raise ValueError(
                f"Invalid document status: '{value}'. Allowed: {sorted(valid_statuses)}"
            )
        return value

    @validates("tags")
    def validate_tags(self, key: str, value: list[str]) -> list[str]:
        """Validate and normalize document tags list."""
        if not isinstance(value, (list, tuple, set)):
            raise TypeError("Tags must be a sequence of strings")
        normalized_tags: list[str] = []
        for tag in value:
            if not isinstance(tag, str):
                raise TypeError("Each tag must be a string")
            stripped = tag.strip().lower()
            if not stripped:
                continue
            if len(stripped) > MAX_DOC_TAG_LENGTH:
                raise ValueError(
                    f"Tag exceeds {MAX_DOC_TAG_LENGTH} characters: {stripped}"
                )
            if stripped not in normalized_tags:
                normalized_tags.append(stripped)
        return normalized_tags

    def __repr__(self) -> str:
        return (
            f"<KnowledgeDocument id={self.id} workspace_id={self.workspace_id} "
            f"display_id={self.display_id!r} status={self.status!r}>"
        )


class KnowledgeDocumentVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable document version audit record.

    Stores content, extraction results, checksums, and chunking counters.
    Maintains composite foreign key integrity with the parent document.
    Versions are append-only and not soft-deletable.
    """

    __tablename__ = "knowledge_document_versions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    version_label: Mapped[str] = mapped_column(
        String(MAX_VERSION_LABEL_LENGTH),
        nullable=False,
    )
    source_type: Mapped[str] = mapped_column(
        String(MAX_SOURCE_TYPE_LENGTH),
        nullable=False,
        default=KnowledgeSourceType.EDITOR,
        server_default=text("'editor'"),
    )
    storage_key: Mapped[str | None] = mapped_column(
        String(MAX_STORAGE_KEY_LENGTH),
        nullable=True,
        default=None,
    )
    original_filename: Mapped[str | None] = mapped_column(
        String(MAX_ORIGINAL_FILENAME_LENGTH),
        nullable=True,
        default=None,
    )
    mime_type: Mapped[str | None] = mapped_column(
        String(MAX_MIME_TYPE_LENGTH),
        nullable=True,
        default=None,
    )
    size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        default=None,
    )
    source_file_sha256: Mapped[str | None] = mapped_column(
        String(MAX_SHA256_LENGTH),
        nullable=True,
        default=None,
    )
    extracted_text: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    extracted_text_sha256: Mapped[str | None] = mapped_column(
        String(MAX_SHA256_LENGTH),
        nullable=True,
        default=None,
    )
    processing_status: Mapped[str] = mapped_column(
        String(MAX_PROCESSING_STATUS_LENGTH),
        nullable=False,
        default=KnowledgeProcessingStatus.PENDING,
        server_default=text("'pending'"),
    )
    processing_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    chunk_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    token_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    change_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_knowledge_document_versions_workspace_id_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "document_id",
            "id",
            name="uq_kdoc_versions_ws_doc_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "document_id",
            "version_number",
            name="uq_kdoc_versions_doc_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["knowledge_documents.workspace_id", "knowledge_documents.id"],
            name="fk_kdoc_versions_ws_doc",
            ondelete="CASCADE",
        ),
        Index("ix_knowledge_document_versions_workspace_id", "workspace_id"),
        Index("ix_knowledge_document_versions_document_id", "document_id"),
        Index(
            "ix_knowledge_document_versions_workspace_id_status",
            "workspace_id",
            "processing_status",
        ),
        Index("ix_knowledge_document_versions_author_user_id", "author_user_id"),
        Index(
            "ix_kdoc_versions_storage_key",
            "storage_key",
            postgresql_where=text("storage_key IS NOT NULL"),
        ),
        CheckConstraint(
            "processing_status IN ('pending', 'extracting', 'chunking', 'embedding', 'indexed', 'failed')",
            name="processing_status_valid",
        ),
        CheckConstraint(
            "source_type IN ('editor', 'upload', 'api')",
            name="source_type_valid",
        ),
        CheckConstraint(
            "version_number >= 1",
            name="version_number_positive",
        ),
        CheckConstraint(
            "chunk_count >= 0",
            name="chunk_count_non_negative",
        ),
        CheckConstraint(
            "token_count >= 0",
            name="token_count_non_negative",
        ),
        CheckConstraint(
            "(source_type != 'upload') OR ("
            "storage_key IS NOT NULL AND original_filename IS NOT NULL AND "
            "mime_type IS NOT NULL AND size_bytes IS NOT NULL AND "
            "size_bytes > 0 AND source_file_sha256 IS NOT NULL)",
            name="upload_source_fields_required",
        ),
        CheckConstraint(
            "(source_type NOT IN ('editor', 'api')) OR ("
            "extracted_text IS NOT NULL AND extracted_text_sha256 IS NOT NULL)",
            name="text_source_fields_required",
        ),
        CheckConstraint(
            "(processing_status != 'indexed') OR ("
            "extracted_text IS NOT NULL AND extracted_text_sha256 IS NOT NULL)",
            name="indexed_status_requires_text",
        ),
        CheckConstraint(
            "source_file_sha256 IS NULL OR source_file_sha256 ~ '^[a-f0-9]{64}$'",
            name="source_file_sha256_format",
        ),
        CheckConstraint(
            "extracted_text_sha256 IS NULL OR extracted_text_sha256 ~ '^[a-f0-9]{64}$'",
            name="extracted_text_sha256_format",
        ),
        CheckConstraint(
            "length(trim(version_label)) > 0",
            name="version_label_not_empty",
        ),
    )

    # Relationships
    document: Mapped[KnowledgeDocument] = relationship(
        "KnowledgeDocument",
        back_populates="versions",
        foreign_keys=[workspace_id, document_id],
        lazy="raise",
    )
    chunks: Mapped[list[DocumentChunk]] = relationship(
        "DocumentChunk",
        back_populates="version",
        foreign_keys="[DocumentChunk.workspace_id, DocumentChunk.document_id, DocumentChunk.version_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    author_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[author_user_id],
        lazy="raise",
    )

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("source_type", KnowledgeSourceType.EDITOR)
        kwargs.setdefault("processing_status", KnowledgeProcessingStatus.PENDING)
        kwargs.setdefault("chunk_count", 0)
        kwargs.setdefault("token_count", 0)
        super().__init__(*args, **kwargs)

    @validates("version_number")
    def validate_version_number(self, key: str, value: int) -> int:
        """Validate version number is positive integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Version number must be an integer")
        if value < 1:
            raise ValueError(f"Version number must be >= 1: {value}")
        return value

    @validates("version_label")
    def validate_version_label(self, key: str, value: str) -> str:
        """Validate version label is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Version label must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Version label cannot be empty or whitespace-only")
        if len(normalized) > MAX_VERSION_LABEL_LENGTH:
            raise ValueError(
                f"Version label exceeds {MAX_VERSION_LABEL_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("source_type")
    def validate_source_type(self, key: str, value: str) -> str:
        """Validate source type matches enum."""
        if isinstance(value, KnowledgeSourceType):
            return str(value.value)
        if not isinstance(value, str):
            raise TypeError("Source type must be a string or KnowledgeSourceType enum")
        valid_sources = {s.value for s in KnowledgeSourceType}
        if value not in valid_sources:
            raise ValueError(
                f"Invalid source type: '{value}'. Allowed: {sorted(valid_sources)}"
            )
        return value

    @validates("processing_status")
    def validate_processing_status(self, key: str, value: str) -> str:
        """Validate processing status matches enum."""
        if isinstance(value, KnowledgeProcessingStatus):
            return str(value.value)
        if not isinstance(value, str):
            raise TypeError(
                "Processing status must be a string or KnowledgeProcessingStatus enum"
            )
        valid_statuses = {s.value for s in KnowledgeProcessingStatus}
        if value not in valid_statuses:
            raise ValueError(
                f"Invalid processing status: '{value}'. Allowed: {sorted(valid_statuses)}"
            )
        return value

    @validates("chunk_count")
    def validate_chunk_count(self, key: str, value: int) -> int:
        """Validate chunk count is non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Chunk count must be an integer")
        if value < 0:
            raise ValueError(f"Chunk count must be >= 0: {value}")
        return value

    @validates("token_count")
    def validate_token_count(self, key: str, value: int) -> int:
        """Validate token count is non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Token count must be an integer")
        if value < 0:
            raise ValueError(f"Token count must be >= 0: {value}")
        return value

    @validates("size_bytes")
    def validate_size_bytes(self, key: str, value: int | None) -> int | None:
        """Validate size_bytes is positive integer if provided."""
        if value is None:
            return None
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Size bytes must be an integer")
        if value <= 0:
            raise ValueError(f"Size bytes must be positive: {value}")
        return value

    @validates("source_file_sha256", "extracted_text_sha256")
    def validate_sha256(self, key: str, value: str | None) -> str | None:
        """Validate SHA-256 checksum format if provided."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError(f"{key} must be a string")
        normalized = value.strip().lower()
        if not SHA256_REGEX.match(normalized):
            raise ValueError(
                f"Invalid SHA-256 format for {key}: '{value}'. Must be 64-char lowercase hex."
            )
        return normalized

    def __repr__(self) -> str:
        return (
            f"<KnowledgeDocumentVersion id={self.id} document_id={self.document_id} "
            f"version={self.version_number} status={self.processing_status!r}>"
        )


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Text chunk entity derived from a specific document version.

    Represents an atomic passage extracted from a document for search and RAG.
    Maintains composite foreign key integrity back to the exact version.
    Chunks are append-only and not soft-deletable.
    """

    __tablename__ = "document_chunks"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    section_number: Mapped[str | None] = mapped_column(
        String(MAX_CHUNK_SECTION_LENGTH),
        nullable=True,
        default=None,
    )
    heading: Mapped[str | None] = mapped_column(
        String(MAX_CHUNK_HEADING_LENGTH),
        nullable=True,
        default=None,
    )
    token_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    char_length: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS),
        nullable=True,
        default=None,
    )
    embedding_model: Mapped[str | None] = mapped_column(
        String(MAX_EMBEDDING_MODEL_LENGTH),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_document_chunks_workspace_id_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "version_id",
            "chunk_index",
            name="uq_document_chunks_version_index",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id", "version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_dchunks_ws_doc_version",
            ondelete="CASCADE",
        ),
        Index("ix_document_chunks_workspace_id", "workspace_id"),
        Index("ix_document_chunks_version_id", "version_id"),
        Index("ix_document_chunks_document_id", "document_id"),
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("embedding IS NOT NULL"),
        ),
        CheckConstraint(
            "chunk_index >= 0",
            name="chunk_index_non_negative",
        ),
        CheckConstraint(
            "token_count > 0",
            name="token_count_positive",
        ),
        CheckConstraint(
            "char_length > 0",
            name="char_length_positive",
        ),
        CheckConstraint(
            "char_length = length(content)",
            name="char_length_matches_content",
        ),
        CheckConstraint(
            "length(trim(content)) > 0",
            name="content_not_empty",
        ),
        CheckConstraint(
            "(embedding IS NULL) = (embedding_model IS NULL)",
            name="embedding_metadata_paired",
        ),
    )

    # Relationships
    version: Mapped[KnowledgeDocumentVersion] = relationship(
        "KnowledgeDocumentVersion",
        back_populates="chunks",
        foreign_keys=[workspace_id, document_id, version_id],
        lazy="raise",
    )
    document: Mapped[KnowledgeDocument] = relationship(
        "KnowledgeDocument",
        primaryjoin="and_(DocumentChunk.workspace_id == KnowledgeDocument.workspace_id, DocumentChunk.document_id == KnowledgeDocument.id)",
        foreign_keys="[DocumentChunk.workspace_id, DocumentChunk.document_id]",
        lazy="raise",
        viewonly=True,
    )

    @validates("chunk_index")
    def validate_chunk_index(self, key: str, value: int) -> int:
        """Validate chunk index is non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Chunk index must be an integer")
        if value < 0:
            raise ValueError(f"Chunk index must be >= 0: {value}")
        return value

    @validates("content")
    def validate_content(self, key: str, value: str) -> str:
        """Validate chunk content is non-empty."""
        if not isinstance(value, str):
            raise TypeError("Chunk content must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Chunk content cannot be empty or whitespace-only")
        return normalized

    @validates("token_count")
    def validate_token_count(self, key: str, value: int) -> int:
        """Validate token count is positive integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Token count must be an integer")
        if value <= 0:
            raise ValueError(f"Token count must be > 0: {value}")
        return value

    @validates("char_length")
    def validate_char_length(self, key: str, value: int) -> int:
        """Validate character length is positive integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Character length must be an integer")
        if value <= 0:
            raise ValueError(f"Character length must be > 0: {value}")
        return value

    def __repr__(self) -> str:
        return (
            f"<DocumentChunk id={self.id} version_id={self.version_id} "
            f"chunk_index={self.chunk_index} token_count={self.token_count}>"
        )


class KnowledgeDocumentPublicationEventType(StrEnum):
    """Allowed durable publication audit event types."""

    PUBLISHED = "published"
    UNPUBLISHED = "unpublished"
    ARCHIVED = "archived"
    RETURNED_TO_DRAFT = "returned_to_draft"


class KnowledgeDocumentPublicationEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only durable audit trail for KnowledgeDocument publication transitions.

    Uses UUID snapshot columns without cascading foreign keys so audit history
    survives permanent deletion of workspaces, Knowledge Bases, documents,
    versions, or users.
    """

    __tablename__ = "knowledge_document_publication_events"

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('published', 'unpublished', 'archived', 'returned_to_draft')",
            name="ck_kdoc_pub_events_event_type",
        ),
        CheckConstraint(
            "previous_status IN ('draft', 'under_review', 'published', 'archived')",
            name="ck_kdoc_pub_events_previous_status",
        ),
        CheckConstraint(
            "new_status IN ('draft', 'under_review', 'published', 'archived')",
            name="ck_kdoc_pub_events_new_status",
        ),
        Index(
            "ix_kdoc_pub_events_ws_doc_created",
            "workspace_id",
            "document_id",
            "created_at",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<KnowledgeDocumentPublicationEvent id={self.id} "
            f"document_id={self.document_id} event_type={self.event_type}>"
        )
