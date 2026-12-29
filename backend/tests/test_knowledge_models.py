"""Unit tests for Knowledge Base domain models."""

import uuid

import pytest
from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)


class TestKnowledgeMetadataAndMappers:
    """Validate declarative metadata and relationship mappers."""

    def test_tables_registered_in_metadata(self) -> None:
        table_names = set(Base.metadata.tables.keys())
        assert "knowledge_bases" in table_names
        assert "knowledge_documents" in table_names
        assert "knowledge_document_versions" in table_names
        assert "document_chunks" in table_names

    def test_mapper_configuration(self) -> None:
        # configure_mappers should complete without warning or exception
        configure_mappers()

    def test_knowledge_base_table_constraints(self) -> None:
        table = Base.metadata.tables["knowledge_bases"]
        constraint_names = {c.name for c in table.constraints if c.name}
        assert "uq_knowledge_bases_workspace_id_id" in constraint_names
        assert "ck_knowledge_bases_name_not_empty" in constraint_names
        assert "ck_knowledge_bases_slug_format" in constraint_names

    def test_knowledge_document_table_constraints(self) -> None:
        table = Base.metadata.tables["knowledge_documents"]
        constraint_names = {c.name for c in table.constraints if c.name}
        assert "uq_knowledge_documents_workspace_id_id" in constraint_names
        assert "uq_knowledge_documents_workspace_id_display_id" in constraint_names
        assert "fk_kdocs_workspace_kb" in constraint_names
        assert "fk_knowledge_documents_current_version" in constraint_names
        assert "ck_knowledge_documents_status_valid" in constraint_names
        assert "ck_knowledge_documents_title_not_empty" in constraint_names
        assert "ck_knowledge_documents_display_id_not_empty" in constraint_names
        assert "ck_knowledge_documents_category_not_empty" in constraint_names
        assert "ck_knowledge_documents_slug_format" in constraint_names

        current_version_fk = next(
            fk
            for fk in table.foreign_key_constraints
            if fk.name == "fk_knowledge_documents_current_version"
        )

        assert [element.parent.name for element in current_version_fk.elements] == [
            "workspace_id",
            "id",
            "current_version_id",
        ]

        assert [element.target_fullname for element in current_version_fk.elements] == [
            "knowledge_document_versions.workspace_id",
            "knowledge_document_versions.document_id",
            "knowledge_document_versions.id",
        ]

        assert current_version_fk.ondelete == "NO ACTION"

    def test_knowledge_document_version_table_constraints(self) -> None:
        table = Base.metadata.tables["knowledge_document_versions"]
        constraint_names = {c.name for c in table.constraints if c.name}
        assert "uq_knowledge_document_versions_workspace_id_id" in constraint_names
        assert "uq_kdoc_versions_ws_doc_id" in constraint_names
        assert "uq_kdoc_versions_doc_version" in constraint_names
        assert "fk_kdoc_versions_ws_doc" in constraint_names
        document_fk = next(
            fk
            for fk in table.foreign_key_constraints
            if fk.name == "fk_kdoc_versions_ws_doc"
        )

        assert [element.parent.name for element in document_fk.elements] == [
            "workspace_id",
            "document_id",
        ]

        assert [element.target_fullname for element in document_fk.elements] == [
            "knowledge_documents.workspace_id",
            "knowledge_documents.id",
        ]

        assert document_fk.ondelete == "CASCADE"
        assert (
            "ck_knowledge_document_versions_processing_status_valid" in constraint_names
        )
        assert "ck_knowledge_document_versions_source_type_valid" in constraint_names
        assert (
            "ck_knowledge_document_versions_version_number_positive" in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_chunk_count_non_negative"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_token_count_non_negative"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_version_label_not_empty" in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_upload_source_fields_required"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_text_source_fields_required"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_versions_indexed_status_requires_text"
            in constraint_names
        )

    def test_document_chunk_table_constraints(self) -> None:
        table = Base.metadata.tables["document_chunks"]
        constraint_names = {c.name for c in table.constraints if c.name}
        assert "uq_document_chunks_workspace_id_id" in constraint_names
        assert "uq_document_chunks_version_index" in constraint_names
        assert "fk_dchunks_ws_doc_version" in constraint_names
        assert "ck_document_chunks_char_length_matches_content" in constraint_names
        assert "ck_document_chunks_chunk_index_non_negative" in constraint_names
        assert "ck_document_chunks_token_count_positive" in constraint_names
        assert "ck_document_chunks_char_length_positive" in constraint_names
        assert "ck_document_chunks_content_not_empty" in constraint_names

        chunk_version_fk = next(
            fk
            for fk in table.foreign_key_constraints
            if fk.name == "fk_dchunks_ws_doc_version"
        )

        assert [element.parent.name for element in chunk_version_fk.elements] == [
            "workspace_id",
            "document_id",
            "version_id",
        ]

        assert chunk_version_fk.ondelete == "CASCADE"


class TestKnowledgeBaseModel:
    """Unit tests for KnowledgeBase instantiation and validations."""

    def test_valid_knowledge_base_creation(self) -> None:
        ws_id = uuid.uuid4()
        kb = KnowledgeBase(
            workspace_id=ws_id,
            name="  Support Docs  ",
            slug="  support-docs  ",
            description="Tenant support documentation",
        )
        assert kb.workspace_id == ws_id
        assert kb.name == "Support Docs"
        assert kb.slug == "support-docs"
        assert kb.description == "Tenant support documentation"
        assert kb.is_default is False

    def test_name_validation(self) -> None:
        ws_id = uuid.uuid4()
        with pytest.raises(TypeError, match="must be a string"):
            KnowledgeBase(workspace_id=ws_id, name=123, slug="valid-slug")  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="cannot be empty"):
            KnowledgeBase(workspace_id=ws_id, name="   ", slug="valid-slug")

        with pytest.raises(ValueError, match="exceeds 255 characters"):
            KnowledgeBase(workspace_id=ws_id, name="a" * 256, slug="valid-slug")

    def test_slug_validation(self) -> None:
        ws_id = uuid.uuid4()
        with pytest.raises(TypeError, match="must be a string"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug=123)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="cannot be empty"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug="   ")

        with pytest.raises(ValueError, match="exceeds 63 characters"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug="a" * 64)

        with pytest.raises(ValueError, match="Invalid knowledge base slug format"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug="invalid--slug")

        with pytest.raises(ValueError, match="Invalid knowledge base slug format"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug="-invalid-slug")

        with pytest.raises(ValueError, match="Invalid knowledge base slug format"):
            KnowledgeBase(workspace_id=ws_id, name="KB", slug="invalid_slug")


class TestKnowledgeDocumentModel:
    """Unit tests for KnowledgeDocument instantiation and validations."""

    def test_valid_document_creation(self) -> None:
        ws_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        doc = KnowledgeDocument(
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="  doc-001  ",
            title="  Return Policy  ",
            slug="  return-policy  ",
            category="  Policies  ",
            tags=["  refund ", "POLICY", "refund  "],
        )
        assert doc.workspace_id == ws_id
        assert doc.knowledge_base_id == kb_id
        assert doc.display_id == "DOC-001"
        assert doc.title == "Return Policy"
        assert doc.slug == "return-policy"
        assert doc.category == "Policies"
        assert doc.status == KnowledgeDocumentStatus.DRAFT
        assert doc.tags == ["refund", "policy"]
        assert doc.current_version_id is None

    def test_display_id_validation(self) -> None:
        ws_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        with pytest.raises(TypeError, match="must be a string"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id=123,  # type: ignore[arg-type]
                title="Title",
                slug="slug",
                category="General",
            )
        with pytest.raises(ValueError, match="cannot be empty"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="   ",
                title="Title",
                slug="slug",
                category="General",
            )
        with pytest.raises(ValueError, match="exceeds 32 characters"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="D" * 33,
                title="Title",
                slug="slug",
                category="General",
            )

    def test_status_validation(self) -> None:
        ws_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        doc = KnowledgeDocument(
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="DOC-1",
            title="Title",
            slug="slug",
            category="General",
            status=KnowledgeDocumentStatus.PUBLISHED,
        )
        assert doc.status == "published"

        with pytest.raises(ValueError, match="Invalid document status"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="DOC-1",
                title="Title",
                slug="slug",
                category="General",
                status="invalid_status",
            )

    def test_tags_validation(self) -> None:
        ws_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        with pytest.raises(TypeError, match="must be a sequence of strings"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="DOC-1",
                title="Title",
                slug="slug",
                category="General",
                tags="not-a-list",  # type: ignore[arg-type]
            )

        with pytest.raises(TypeError, match="Each tag must be a string"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="DOC-1",
                title="Title",
                slug="slug",
                category="General",
                tags=[123],  # type: ignore[list-item]
            )

        with pytest.raises(ValueError, match="Tag exceeds 64 characters"):
            KnowledgeDocument(
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id="DOC-1",
                title="Title",
                slug="slug",
                category="General",
                tags=["t" * 65],
            )


class TestKnowledgeDocumentVersionModel:
    """Unit tests for KnowledgeDocumentVersion instantiation and validations."""

    def test_valid_version_creation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        ver = KnowledgeDocumentVersion(
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=1,
            version_label="  v1.0  ",
            source_type=KnowledgeSourceType.EDITOR,
            extracted_text="Content text",
            extracted_text_sha256="b" * 64,
        )
        assert ver.workspace_id == ws_id
        assert ver.document_id == doc_id
        assert ver.version_number == 1
        assert ver.version_label == "v1.0"
        assert ver.source_type == KnowledgeSourceType.EDITOR
        assert ver.processing_status == KnowledgeProcessingStatus.PENDING
        assert ver.chunk_count == 0
        assert ver.token_count == 0

    def test_version_number_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        with pytest.raises(TypeError, match="must be an integer"):
            KnowledgeDocumentVersion(
                workspace_id=ws_id,
                document_id=doc_id,
                version_number=True,  # type: ignore[arg-type]
                version_label="v1",
            )
        with pytest.raises(ValueError, match="must be >= 1"):
            KnowledgeDocumentVersion(
                workspace_id=ws_id,
                document_id=doc_id,
                version_number=0,
                version_label="v1",
            )

    def test_sha256_format_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        with pytest.raises(ValueError, match="Must be 64-char lowercase hex"):
            KnowledgeDocumentVersion(
                workspace_id=ws_id,
                document_id=doc_id,
                version_number=1,
                version_label="v1",
                source_file_sha256="invalid-sha",
            )

        valid_sha = "c" * 64
        ver = KnowledgeDocumentVersion(
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=1,
            version_label="v1",
            source_file_sha256=valid_sha,
        )
        assert ver.source_file_sha256 == valid_sha

    def test_size_bytes_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        with pytest.raises(ValueError, match="Size bytes must be positive"):
            KnowledgeDocumentVersion(
                workspace_id=ws_id,
                document_id=doc_id,
                version_number=1,
                version_label="v1",
                size_bytes=0,
            )


class TestDocumentChunkModel:
    """Unit tests for DocumentChunk instantiation and validations."""

    def test_valid_chunk_creation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        chunk = DocumentChunk(
            workspace_id=ws_id,
            document_id=doc_id,
            version_id=ver_id,
            chunk_index=0,
            content="  Section intro paragraph  ",
            section_number="1.1",
            heading="Introduction",
            token_count=12,
            char_length=23,
        )
        assert chunk.workspace_id == ws_id
        assert chunk.document_id == doc_id
        assert chunk.version_id == ver_id
        assert chunk.chunk_index == 0
        assert chunk.content == "Section intro paragraph"
        assert chunk.token_count == 12
        assert chunk.char_length == 23

    def test_chunk_index_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        with pytest.raises(ValueError, match="must be >= 0"):
            DocumentChunk(
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=ver_id,
                chunk_index=-1,
                content="Text",
                token_count=1,
                char_length=4,
            )

    def test_content_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        with pytest.raises(ValueError, match="cannot be empty"):
            DocumentChunk(
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=ver_id,
                chunk_index=0,
                content="   ",
                token_count=1,
                char_length=4,
            )

    def test_token_and_char_validation(self) -> None:
        ws_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        with pytest.raises(ValueError, match="Token count must be > 0"):
            DocumentChunk(
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=ver_id,
                chunk_index=0,
                content="Text",
                token_count=0,
                char_length=4,
            )

        with pytest.raises(ValueError, match="Character length must be > 0"):
            DocumentChunk(
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=ver_id,
                chunk_index=0,
                content="Text",
                token_count=1,
                char_length=0,
            )


class TestKnowledgeDocumentUploadOperationModel:
    """Unit metadata tests for KnowledgeDocumentUploadOperation and version index."""

    def test_upload_operation_columns_statuses_constraints_and_fks(self) -> None:
        table = Base.metadata.tables["knowledge_document_upload_operations"]
        for col in (
            "upload_lease_token",
            "upload_lease_expires_at",
            "recovery_lease_token",
            "recovery_lease_expires_at",
        ):
            assert col in table.columns
            assert table.columns[col].nullable is True

        assert {s.value for s in KnowledgeDocumentUploadOperationStatus} == {
            "prepared",
            "stored",
            "completed",
            "cleanup_pending",
            "cleaned",
            "manual_review",
        }

        constraint_names = {c.name for c in table.constraints if c.name}
        assert (
            "ck_knowledge_document_upload_operations_status_valid" in constraint_names
        )
        assert (
            "ck_knowledge_document_upload_operations_manual_review_has_no_retry"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_upload_operations_upload_lease_pair"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_upload_operations_recovery_lease_pair"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_upload_operations_exclusive_active_leases"
            in constraint_names
        )
        assert (
            "ck_knowledge_document_upload_operations_terminal_status_clears_leases"
            in constraint_names
        )

        fks = {fk.name: fk for fk in table.foreign_key_constraints}
        assert (
            fks[
                "fk_knowledge_document_upload_operations_workspace_id_workspaces"
            ].ondelete
            == "RESTRICT"
        )
        assert fks["fk_kdoc_upload_ops_workspace_kb"].ondelete == "RESTRICT"
        assert fks["fk_kdoc_upload_ops_workspace_document"].ondelete == "RESTRICT"
        assert (
            fks["fk_kdoc_upload_ops_workspace_document_version"].ondelete == "RESTRICT"
        )
        assert (
            fks["fk_knowledge_document_upload_operations_actor_user_id_users"].ondelete
            == "SET NULL"
        )

        op_indexes = {idx.name for idx in table.indexes}
        assert "ix_kdoc_upload_ops_recovery_claim" in op_indexes

        ver_table = Base.metadata.tables["knowledge_document_versions"]
        ver_indexes = {idx.name for idx in ver_table.indexes}
        assert "ix_kdoc_versions_storage_key" in ver_indexes

        op = KnowledgeDocumentUploadOperation(
            workspace_id=uuid.uuid4(),
            knowledge_base_id=uuid.uuid4(),
            storage_key=f"knowledge-documents/{uuid.uuid4().hex}",
            original_filename="test.pdf",
            mime_type="application/pdf",
            size_bytes=100,
        )
        assert op.upload_lease_token is None
        assert op.recovery_lease_token is None


def test_embedding_processing_status_is_supported() -> None:
    """Embedding is a valid document-version processing state."""
    assert KnowledgeProcessingStatus.EMBEDDING.value == "embedding"

    table = KnowledgeDocumentVersion.__table__

    constraint = next(
        item
        for item in table.constraints
        if item.name == "ck_knowledge_document_versions_processing_status_valid"
    )

    assert "embedding" in str(constraint.sqltext)


def test_document_chunk_embedding_metadata_and_hnsw_index() -> None:
    """DocumentChunk exposes nullable Vector(1536), embedding_model, pairing check, and partial HNSW index."""
    from pgvector.sqlalchemy import Vector

    from app.models.knowledge import DocumentChunk

    table = DocumentChunk.__table__

    assert "embedding" in table.columns
    embedding_col = table.columns["embedding"]
    assert embedding_col.nullable is True
    assert isinstance(embedding_col.type, Vector)
    assert embedding_col.type.dim == 1536

    assert "embedding_model" in table.columns
    model_col = table.columns["embedding_model"]
    assert model_col.nullable is True
    assert model_col.type.length == 128

    constraint_names = {c.name for c in table.constraints if c.name}
    assert "ck_document_chunks_embedding_metadata_paired" in constraint_names

    hnsw_index = next(
        (
            idx
            for idx in table.indexes
            if idx.name == "ix_document_chunks_embedding_hnsw"
        ),
        None,
    )
    assert hnsw_index is not None
    assert hnsw_index.dialect_options["postgresql"]["using"] == "hnsw"
    assert hnsw_index.dialect_options["postgresql"]["ops"] == {
        "embedding": "vector_cosine_ops"
    }
    assert "embedding IS NOT NULL" in str(
        hnsw_index.dialect_options["postgresql"]["where"]
    )
