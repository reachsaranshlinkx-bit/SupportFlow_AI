"""Deterministic token-aware document chunking using cl100k_base."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from app.core.config import settings

CHUNKING_ENCODING_NAME = "cl100k_base"


class ChunkTokenLimitError(ValueError):
    """Raised when content or unavoidable whitespace cannot fit within max_tokens."""


@dataclass(frozen=True, slots=True)
class DocumentChunkData:
    """Deterministic chunk payload ready for embedding and persistence."""

    chunk_index: int
    content: str
    token_count: int
    char_length: int
    heading: str | None = None
    section_number: str | None = None


@lru_cache(maxsize=1)
def _get_encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding(CHUNKING_ENCODING_NAME)


def _resolve_chunk_bounds(
    *,
    max_tokens: int | None,
    overlap_tokens: int | None,
) -> tuple[int, int]:
    resolved_max = (
        settings.KNOWLEDGE_CHUNK_MAX_TOKENS if max_tokens is None else max_tokens
    )
    resolved_overlap = (
        settings.KNOWLEDGE_CHUNK_OVERLAP_TOKENS
        if overlap_tokens is None
        else overlap_tokens
    )

    if (
        isinstance(resolved_max, bool)
        or not isinstance(resolved_max, int)
        or resolved_max <= 0
    ):
        raise ValueError("max_tokens must be a positive integer.")
    if (
        isinstance(resolved_overlap, bool)
        or not isinstance(resolved_overlap, int)
        or resolved_overlap < 0
    ):
        raise ValueError("overlap_tokens must be a non-negative integer.")
    if resolved_overlap >= resolved_max:
        raise ValueError("overlap_tokens must be strictly less than max_tokens.")

    return resolved_max, resolved_overlap


def _slice_text(
    source_bytes: bytes,
    cumulative_bytes: list[int],
    start_idx: int,
    end_idx: int,
) -> str:
    return source_bytes[cumulative_bytes[start_idx] : cumulative_bytes[end_idx]].decode(
        "utf-8", errors="strict"
    )


def _count_tokens(encoding: tiktoken.Encoding, text: str) -> int:
    return len(encoding.encode(text, disallowed_special=()))


def _fit_chunk_end(
    *,
    encoding: tiktoken.Encoding,
    source_bytes: bytes,
    cumulative_bytes: list[int],
    valid_boundaries: list[bool],
    start_idx: int,
    max_end_idx: int,
    min_end_idx: int,
    max_tokens: int,
) -> tuple[int, str, int] | None:
    """Find the largest valid boundary in [min_end_idx, max_end_idx] within max_tokens."""
    end_idx = max_end_idx
    while end_idx >= min_end_idx:
        if not valid_boundaries[end_idx]:
            end_idx -= 1
            continue
        candidate = _slice_text(source_bytes, cumulative_bytes, start_idx, end_idx)
        token_count = _count_tokens(encoding, candidate)
        if token_count <= max_tokens:
            return end_idx, candidate, token_count
        end_idx -= 1
    return None


def chunk_normalized_text(
    text: str,
    *,
    max_tokens: int | None = None,
    overlap_tokens: int | None = None,
) -> list[DocumentChunkData]:
    """Split normalized text into deterministic, Unicode-safe token chunks.

    Tracks exact token/byte source positions so overlap never duplicates or drops
    underlying source characters. Raises ``ChunkTokenLimitError`` if a single
    Unicode character or an unavoidable whitespace run cannot fit within
    ``max_tokens`` without emitting a whitespace-only chunk.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string.")

    resolved_max, resolved_overlap = _resolve_chunk_bounds(
        max_tokens=max_tokens,
        overlap_tokens=overlap_tokens,
    )

    if not text.strip():
        return []

    encoding = _get_encoding()
    tokens = encoding.encode(text, disallowed_special=())
    total_tokens = len(tokens)
    if total_tokens == 0:
        return []

    source_bytes = encoding.decode_bytes(tokens)
    cumulative_bytes = [0] * (total_tokens + 1)
    for idx, tok in enumerate(tokens):
        cumulative_bytes[idx + 1] = cumulative_bytes[idx] + len(
            encoding.decode_bytes([tok])
        )

    valid_boundaries = [False] * (total_tokens + 1)
    valid_boundaries[0] = True
    valid_boundaries[total_tokens] = True
    total_byte_len = len(source_bytes)
    for idx in range(1, total_tokens):
        pos = cumulative_bytes[idx]
        valid_boundaries[idx] = pos == total_byte_len or (
            (source_bytes[pos] & 0xC0) != 0x80
        )

    chunks: list[DocumentChunkData] = []
    chunk_ranges: list[tuple[int, int]] = []
    covered_end = 0
    next_candidate_start = 0

    while covered_end < total_tokens:
        # Find the first valid boundary > covered_end that includes non-whitespace.
        first_nonws_end: int | None = None
        probe = covered_end + 1
        while probe <= total_tokens:
            if (
                valid_boundaries[probe]
                and _slice_text(
                    source_bytes, cumulative_bytes, covered_end, probe
                ).strip()
            ):
                first_nonws_end = probe
                break
            probe += 1

        # Case 1: Only trailing whitespace remains in [covered_end, total_tokens].
        if first_nonws_end is None:
            prev_start, prev_end = chunk_ranges[-1]
            extended = _slice_text(
                source_bytes, cumulative_bytes, prev_start, total_tokens
            )
            ext_tokens = _count_tokens(encoding, extended)
            if ext_tokens <= resolved_max:
                chunks[-1] = DocumentChunkData(
                    chunk_index=chunks[-1].chunk_index,
                    content=extended,
                    token_count=ext_tokens,
                    char_length=len(extended),
                )
                chunk_ranges[-1] = (prev_start, total_tokens)
                covered_end = total_tokens
                break

            # Try splitting the previous chunk so its tail carries the trailing whitespace.
            split_found = False
            split_pt = prev_end - 1
            while split_pt > prev_start:
                if not valid_boundaries[split_pt]:
                    split_pt -= 1
                    continue
                head_text = _slice_text(
                    source_bytes, cumulative_bytes, prev_start, split_pt
                )
                tail_text = _slice_text(
                    source_bytes, cumulative_bytes, split_pt, total_tokens
                )
                if head_text.strip() and tail_text.strip():
                    head_tokens = _count_tokens(encoding, head_text)
                    tail_tokens = _count_tokens(encoding, tail_text)
                    if head_tokens <= resolved_max and tail_tokens <= resolved_max:
                        chunks[-1] = DocumentChunkData(
                            chunk_index=chunks[-1].chunk_index,
                            content=head_text,
                            token_count=head_tokens,
                            char_length=len(head_text),
                        )
                        chunk_ranges[-1] = (prev_start, split_pt)
                        chunks.append(
                            DocumentChunkData(
                                chunk_index=len(chunks),
                                content=tail_text,
                                token_count=tail_tokens,
                                char_length=len(tail_text),
                            )
                        )
                        chunk_ranges.append((split_pt, total_tokens))
                        covered_end = total_tokens
                        split_found = True
                        break
                split_pt -= 1

            if not split_found:
                raise ChunkTokenLimitError(
                    "Trailing whitespace exceeds available chunk token capacity "
                    f"(max_tokens={resolved_max}) and cannot be preserved without "
                    "emitting a whitespace-only chunk."
                )
            break

        # Case 2: Non-whitespace content exists starting at or after covered_end.
        chunk_start = next_candidate_start
        max_end = min(total_tokens, chunk_start + resolved_max)
        fitted = (
            _fit_chunk_end(
                encoding=encoding,
                source_bytes=source_bytes,
                cumulative_bytes=cumulative_bytes,
                valid_boundaries=valid_boundaries,
                start_idx=chunk_start,
                max_end_idx=max_end,
                min_end_idx=first_nonws_end,
                max_tokens=resolved_max,
            )
            if max_end >= first_nonws_end
            else None
        )

        # If overlap prevented reaching first_nonws_end, retry without overlap from covered_end.
        if fitted is None and chunk_start < covered_end:
            chunk_start = covered_end
            max_end = min(total_tokens, chunk_start + resolved_max)
            if max_end >= first_nonws_end:
                fitted = _fit_chunk_end(
                    encoding=encoding,
                    source_bytes=source_bytes,
                    cumulative_bytes=cumulative_bytes,
                    valid_boundaries=valid_boundaries,
                    start_idx=chunk_start,
                    max_end_idx=max_end,
                    min_end_idx=first_nonws_end,
                    max_tokens=resolved_max,
                )

        # If [covered_end, first_nonws_end] still exceeds max_tokens, try attaching a
        # whitespace prefix to the previous chunk so the remainder fits in the next chunk.
        if fitted is None and chunks:
            prev_start, _prev_end = chunk_ranges[-1]
            mid = first_nonws_end - 1
            while mid > covered_end:
                if not valid_boundaries[mid]:
                    mid -= 1
                    continue
                prev_extended = _slice_text(
                    source_bytes, cumulative_bytes, prev_start, mid
                )
                prev_ext_tokens = _count_tokens(encoding, prev_extended)
                if prev_ext_tokens <= resolved_max:
                    rem_max_end = min(total_tokens, mid + resolved_max)
                    rem_fitted = (
                        _fit_chunk_end(
                            encoding=encoding,
                            source_bytes=source_bytes,
                            cumulative_bytes=cumulative_bytes,
                            valid_boundaries=valid_boundaries,
                            start_idx=mid,
                            max_end_idx=rem_max_end,
                            min_end_idx=first_nonws_end,
                            max_tokens=resolved_max,
                        )
                        if rem_max_end >= first_nonws_end
                        else None
                    )
                    if rem_fitted is not None:
                        chunks[-1] = DocumentChunkData(
                            chunk_index=chunks[-1].chunk_index,
                            content=prev_extended,
                            token_count=prev_ext_tokens,
                            char_length=len(prev_extended),
                        )
                        chunk_ranges[-1] = (prev_start, mid)
                        chunk_start = mid
                        fitted = rem_fitted
                        break
                mid -= 1

        if fitted is None:
            raise ChunkTokenLimitError(
                "Source content or whitespace run cannot fit within "
                f"max_tokens={resolved_max} without emitting a whitespace-only "
                "or oversized chunk."
            )

        chunk_end, content, token_count = fitted
        chunks.append(
            DocumentChunkData(
                chunk_index=len(chunks),
                content=content,
                token_count=token_count,
                char_length=len(content),
            )
        )
        chunk_ranges.append((chunk_start, chunk_end))
        covered_end = chunk_end

        if covered_end >= total_tokens:
            break

        next_start = max(chunk_start + 1, covered_end - resolved_overlap)
        while next_start < covered_end and not valid_boundaries[next_start]:
            next_start += 1
        if next_start <= chunk_start:
            next_start = covered_end
        next_candidate_start = next_start

    return chunks
