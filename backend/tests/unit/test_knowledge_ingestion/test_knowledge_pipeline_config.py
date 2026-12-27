"""Unit tests for M2 OpenAI, chunking, and RAG configuration settings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

pytestmark = pytest.mark.unit


class TestKnowledgePipelineConfiguration:
    def test_defaults_and_missing_api_key_are_valid(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        cfg = Settings(_env_file=None)

        assert cfg.OPENAI_API_KEY is None
        assert cfg.OPENAI_EMBEDDING_MODEL == "text-embedding-3-small"
        assert cfg.OPENAI_EMBEDDING_DIMENSIONS == 1536
        assert cfg.OPENAI_EMBEDDING_TIMEOUT_SECONDS == 30.0
        assert cfg.OPENAI_EMBEDDING_BATCH_SIZE == 64

        assert cfg.KNOWLEDGE_CHUNK_MAX_TOKENS == 600
        assert cfg.KNOWLEDGE_CHUNK_OVERLAP_TOKENS == 80
        assert cfg.KNOWLEDGE_MAX_EXTRACTED_CHARS == 5_000_000

        assert cfg.OPENAI_CHAT_MODEL == "gpt-6-luna"
        assert cfg.OPENAI_CHAT_TIMEOUT_SECONDS == 60.0
        assert cfg.KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS == 3000
        assert cfg.KNOWLEDGE_RETRIEVAL_TOP_K == 8
        assert cfg.KNOWLEDGE_RETRIEVAL_MAX_TOP_K == 20
        assert cfg.KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY == 0.35

    def test_openai_api_key_is_masked_in_representations(self) -> None:
        sentinel = "sk-test-super-secret-value-123456"
        cfg = Settings(_env_file=None, OPENAI_API_KEY=sentinel)

        assert cfg.OPENAI_API_KEY is not None
        assert cfg.OPENAI_API_KEY.get_secret_value() == sentinel
        assert sentinel not in repr(cfg)
        assert sentinel not in str(cfg.OPENAI_API_KEY)

    def test_empty_openai_api_key_normalizes_to_none_and_whitespace_rejected(
        self,
    ) -> None:
        cfg = Settings(_env_file=None, OPENAI_API_KEY="")
        assert cfg.OPENAI_API_KEY is None

        with pytest.raises(ValidationError):
            Settings(_env_file=None, OPENAI_API_KEY="   ")

        with pytest.raises(ValidationError):
            Settings(_env_file=None, OPENAI_API_KEY=" sk-test ")

    @pytest.mark.parametrize("dimensions", [512, 1024, 3072, 0, -1])
    def test_invalid_embedding_dimensions_rejected(self, dimensions: int) -> None:
        with pytest.raises(ValidationError, match="1536|positive integer"):
            Settings(_env_file=None, OPENAI_EMBEDDING_DIMENSIONS=dimensions)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", 0),
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", -5.0),
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", 301.0),
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", float("nan")),
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", float("inf")),
            ("OPENAI_EMBEDDING_TIMEOUT_SECONDS", True),
            ("OPENAI_CHAT_TIMEOUT_SECONDS", 0),
            ("OPENAI_CHAT_TIMEOUT_SECONDS", 301.0),
            ("OPENAI_CHAT_TIMEOUT_SECONDS", True),
            ("OPENAI_EMBEDDING_BATCH_SIZE", 0),
            ("OPENAI_EMBEDDING_BATCH_SIZE", 2049),
        ],
    )
    def test_invalid_timeouts_and_batch_size_rejected(
        self,
        field: str,
        value: object,
    ) -> None:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{field: value})  # type: ignore[arg-type]

    def test_invalid_chunk_size_and_overlap_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, KNOWLEDGE_CHUNK_MAX_TOKENS=0)

        with pytest.raises(ValidationError):
            Settings(_env_file=None, KNOWLEDGE_CHUNK_MAX_TOKENS=8193)

        with pytest.raises(ValidationError):
            Settings(_env_file=None, KNOWLEDGE_CHUNK_OVERLAP_TOKENS=-1)

        with pytest.raises(ValidationError, match="strictly less"):
            Settings(
                _env_file=None,
                KNOWLEDGE_CHUNK_MAX_TOKENS=200,
                KNOWLEDGE_CHUNK_OVERLAP_TOKENS=200,
            )

        with pytest.raises(ValidationError, match="strictly less"):
            Settings(
                _env_file=None,
                KNOWLEDGE_CHUNK_MAX_TOKENS=200,
                KNOWLEDGE_CHUNK_OVERLAP_TOKENS=250,
            )

    def test_invalid_retrieval_top_k_relationship_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must not exceed"):
            Settings(
                _env_file=None,
                KNOWLEDGE_RETRIEVAL_TOP_K=25,
                KNOWLEDGE_RETRIEVAL_MAX_TOP_K=20,
            )

        with pytest.raises(ValidationError):
            Settings(_env_file=None, KNOWLEDGE_RETRIEVAL_MAX_TOP_K=101)

    @pytest.mark.parametrize(
        "similarity",
        [-0.01, 1.01, float("nan"), float("inf"), True],
    )
    def test_invalid_similarity_threshold_rejected(self, similarity: object) -> None:
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY=similarity,  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize(
        "field",
        [
            "OPENAI_EMBEDDING_DIMENSIONS",
            "OPENAI_EMBEDDING_BATCH_SIZE",
            "KNOWLEDGE_CHUNK_MAX_TOKENS",
            "KNOWLEDGE_CHUNK_OVERLAP_TOKENS",
            "KNOWLEDGE_MAX_EXTRACTED_CHARS",
            "KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS",
            "KNOWLEDGE_RETRIEVAL_TOP_K",
            "KNOWLEDGE_RETRIEVAL_MAX_TOP_K",
        ],
    )
    def test_boolean_values_rejected_for_strict_integer_settings(
        self,
        field: str,
    ) -> None:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{field: True})  # type: ignore[arg-type]
