"""Unit tests for deterministic cl100k_base token-aware chunking."""

from __future__ import annotations

import pytest
import tiktoken

from app.services.knowledge_chunking import (
    CHUNKING_ENCODING_NAME,
    ChunkTokenLimitError,
    chunk_normalized_text,
)

pytestmark = pytest.mark.unit


class TestKnowledgeChunking:
    def test_empty_and_whitespace_text_returns_no_chunks(self) -> None:
        assert chunk_normalized_text("") == []
        assert chunk_normalized_text("   \n\n\t  ") == []

    def test_text_smaller_than_one_chunk(self) -> None:
        text = "Returns are accepted within thirty days of delivery."
        chunks = chunk_normalized_text(text, max_tokens=600, overlap_tokens=80)
        assert len(chunks) == 1
        assert chunks[0].chunk_index == 0
        assert chunks[0].content == text
        assert chunks[0].char_length == len(text)
        assert 0 < chunks[0].token_count <= 600

    def test_large_text_uses_600_token_limit_and_80_token_overlap(self) -> None:
        encoding = tiktoken.get_encoding(CHUNKING_ENCODING_NAME)
        # ~1,500 tokens of deterministic prose
        text = " ".join(f"word{i}" for i in range(800))
        total_tokens = len(encoding.encode(text, disallowed_special=()))
        assert total_tokens > 600

        chunks = chunk_normalized_text(text, max_tokens=600, overlap_tokens=80)
        assert len(chunks) >= 3

        for idx, chunk in enumerate(chunks):
            assert chunk.chunk_index == idx
            assert chunk.content.strip() != ""
            assert 0 < chunk.token_count <= 600
            assert chunk.char_length == len(chunk.content)

        # Verify 80-token overlap between consecutive chunks
        all_tokens = encoding.encode(text, disallowed_special=())
        expected_overlap = encoding.decode(all_tokens[520:600])
        assert chunks[0].content.endswith(expected_overlap)
        assert chunks[1].content.startswith(expected_overlap)

        # Verify no missing source text: every word appears in at least one chunk
        combined = " ".join(c.content for c in chunks)
        for i in range(800):
            assert f"word{i}" in combined

    def test_deterministic_results(self) -> None:
        text = " ".join(f"clause-{i}" for i in range(450))
        first = chunk_normalized_text(text, max_tokens=200, overlap_tokens=40)
        second = chunk_normalized_text(text, max_tokens=200, overlap_tokens=40)
        assert first == second

    def test_unicode_hindi_and_emoji_preservation_without_corruption(self) -> None:
        # Hindi (Devanagari) and 4-byte emoji sequences often span multiple cl100k_base tokens.
        text = " ".join(
            [
                "सपोर्टफ़्लो सहायता नीति 📦🚀",
                "ग्राहक वापसी नियम ✅",
                "धनवापसी प्रक्रिया 💳✨",
            ]
            * 40
        )
        chunks = chunk_normalized_text(text, max_tokens=25, overlap_tokens=5)
        assert len(chunks) > 1
        for chunk in chunks:
            assert "\ufffd" not in chunk.content
            assert 0 < chunk.token_count <= 25
            assert chunk.content.strip() != ""
            # Must remain valid UTF-8
            chunk.content.encode("utf-8", errors="strict")

        combined = " ".join(c.content for c in chunks)
        assert "सपोर्टफ़्लो" in combined
        assert "📦🚀" in combined
        assert "💳✨" in combined

    def test_extremely_small_token_limit_never_exceeds_max_tokens(self) -> None:
        # 4-byte emoji spans > 1 token in cl100k_base -> must raise instead of exceeding max_tokens=1
        with pytest.raises(ChunkTokenLimitError):
            chunk_normalized_text("🚀", max_tokens=1, overlap_tokens=0)

        with pytest.raises(ChunkTokenLimitError):
            chunk_normalized_text("सपोर्ट", max_tokens=1, overlap_tokens=0)

        # When a multibyte char fits within max_tokens=4, every chunk stays <= 4 tokens
        chunks = chunk_normalized_text(
            "सपोर्ट 🚀 नीति ✅",
            max_tokens=4,
            overlap_tokens=1,
        )
        assert len(chunks) >= 2
        for chunk in chunks:
            assert "\ufffd" not in chunk.content
            assert 0 < chunk.token_count <= 4

    def test_whitespace_and_markdown_boundaries_preserved_across_chunks(self) -> None:
        text = (
            "# Policy\n\n"
            "- First item\n"
            "  - Nested item\n\n"
            "```python\n"
            "def f():\n"
            "    return 1\n"
            "```\n\n"
            "Final paragraph."
        )
        chunks = chunk_normalized_text(text, max_tokens=10, overlap_tokens=0)
        assert len(chunks) >= 2
        for chunk in chunks:
            assert chunk.content.strip() != ""
            assert 0 < chunk.token_count <= 10

        # Concatenating zero-overlap chunks reproduces the exact source text
        assert "".join(c.content for c in chunks) == text

    def _assert_chunks_valid(
        self,
        chunks,
        *,
        max_tokens: int,
        expected_text: str,
        zero_overlap: bool = False,
    ) -> None:
        assert len(chunks) >= 1
        for idx, chunk in enumerate(chunks):
            assert chunk.chunk_index == idx
            assert chunk.content.strip() != ""
            assert "\ufffd" not in chunk.content
            assert 0 < chunk.token_count <= max_tokens
            assert chunk.char_length == len(chunk.content)
            chunk.content.encode("utf-8", errors="strict")

        if zero_overlap:
            assert "".join(c.content for c in chunks) == expected_text
        else:
            reconstructed = chunks[0].content
            for chunk in chunks[1:]:
                max_overlap = min(len(reconstructed), len(chunk.content))
                matched = 0
                for k in range(max_overlap, 0, -1):
                    if reconstructed.endswith(chunk.content[:k]):
                        matched = k
                        break
                reconstructed += chunk.content[matched:]
            assert reconstructed == expected_text

    def test_long_whitespace_between_sections_zero_and_positive_overlap(
        self,
    ) -> None:
        ws_run = "\n\t \n\t \n\t \n\t "
        text = f"Section-01{ws_run}Section-02"

        chunks_zero = chunk_normalized_text(text, max_tokens=8, overlap_tokens=0)
        self._assert_chunks_valid(
            chunks_zero, max_tokens=8, expected_text=text, zero_overlap=True
        )
        assert (
            chunk_normalized_text(text, max_tokens=8, overlap_tokens=0) == chunks_zero
        )

        chunks_pos = chunk_normalized_text(text, max_tokens=8, overlap_tokens=3)
        self._assert_chunks_valid(
            chunks_pos, max_tokens=8, expected_text=text, zero_overlap=False
        )
        assert chunk_normalized_text(text, max_tokens=8, overlap_tokens=3) == chunks_pos

    def test_long_leading_and_trailing_whitespace_runs(self) -> None:
        leading_ws = "\n\t \n\t "
        text_leading = f"{leading_ws}Segment-Alpha Segment-Beta Segment-Gamma"
        chunks_lead = chunk_normalized_text(
            text_leading, max_tokens=8, overlap_tokens=2
        )
        self._assert_chunks_valid(
            chunks_lead, max_tokens=8, expected_text=text_leading, zero_overlap=False
        )

        trailing_ws = "\n\t \n\t "
        text_trailing = f"Segment-Alpha Segment-Beta Segment-Gamma{trailing_ws}"
        chunks_trail = chunk_normalized_text(
            text_trailing, max_tokens=8, overlap_tokens=2
        )
        self._assert_chunks_valid(
            chunks_trail, max_tokens=8, expected_text=text_trailing, zero_overlap=False
        )

    def test_impossible_whitespace_run_raises_chunk_token_limit_error(self) -> None:
        # 20+ whitespace tokens in the middle cannot fit in max_tokens=4 across 2 chunks.
        huge_ws = "\n\t \n\t " * 10
        with pytest.raises(ChunkTokenLimitError):
            chunk_normalized_text(f"Start{huge_ws}End", max_tokens=4, overlap_tokens=0)

        with pytest.raises(ChunkTokenLimitError):
            chunk_normalized_text(f"{huge_ws}Start", max_tokens=4, overlap_tokens=0)

        with pytest.raises(ChunkTokenLimitError):
            chunk_normalized_text(f"Start{huge_ws}", max_tokens=4, overlap_tokens=0)

    def test_unique_numbered_segments_with_repeated_whitespace_and_overlap(
        self,
    ) -> None:
        segments = [f"[SEG-{i:03d}]" for i in range(1, 25)]
        ws = "\n\t \n\t "
        text = ws.join(segments)

        chunks_zero = chunk_normalized_text(text, max_tokens=15, overlap_tokens=0)
        self._assert_chunks_valid(
            chunks_zero, max_tokens=15, expected_text=text, zero_overlap=True
        )

        chunks_pos = chunk_normalized_text(text, max_tokens=15, overlap_tokens=4)
        self._assert_chunks_valid(
            chunks_pos, max_tokens=15, expected_text=text, zero_overlap=False
        )
        # Ensure every unique segment appears at least once and no non-overlap duplication occurred
        for seg in segments:
            assert any(seg in c.content for c in chunks_pos)

    def test_multilingual_unique_segments_hindi_and_emoji_with_overlap(self) -> None:
        items = [f"भाग-{i:02d}-सपोर्ट📦नीति🚀" for i in range(1, 16)]
        text = " \n ".join(items)
        chunks = chunk_normalized_text(text, max_tokens=16, overlap_tokens=5)
        self._assert_chunks_valid(
            chunks, max_tokens=16, expected_text=text, zero_overlap=False
        )

    def test_multilingual_overlap_and_positive_overlap_reconstruction(self) -> None:
        # Multilingual text with Hindi and 4-byte emoji where overlap boundaries
        # fall inside multibyte UTF-8 characters.
        text = "सपोर्टफ़्लो📦नीति🚀सहायता✅वापसी💳प्रक्रिया✨" * 8
        chunks = chunk_normalized_text(text, max_tokens=12, overlap_tokens=4)
        self._assert_chunks_valid(
            chunks, max_tokens=12, expected_text=text, zero_overlap=False
        )

    def test_whitespace_runs_longer_than_available_capacity_preserved(self) -> None:
        # Alternating newlines/tabs create multiple whitespace tokens (> max_tokens=5).
        ws_run = "\n\t \n\t \n\t \n\t "
        text = f"Alpha{ws_run}Beta"
        chunks = chunk_normalized_text(text, max_tokens=5, overlap_tokens=0)
        self._assert_chunks_valid(
            chunks, max_tokens=5, expected_text=text, zero_overlap=True
        )
