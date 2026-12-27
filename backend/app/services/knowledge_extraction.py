"""Secure document text extraction, normalization, and deterministic hashing."""

from __future__ import annotations

import codecs
import hashlib
import re
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from typing import BinaryIO

import docx
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.config import settings
from app.services.knowledge_ingestion_worker import PermanentIngestionError

_DOCX_MAX_ENTRY_COUNT = 1_000
_DOCX_MAX_DECOMPRESSED_BYTES = 500 * 1024 * 1024
_DOCX_MAX_COMPRESSION_RATIO = 100
_DOCX_REQUIRED_ENTRIES = frozenset({"[Content_Types].xml", "word/document.xml"})
_TEXT_READ_CHUNK_BYTES = 64 * 1024

_HORIZONTAL_WS_RE = re.compile(r"[^\S\n]+")
_EXCESS_NEWLINES_RE = re.compile(r"\n{3,}")
_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_LIST_ITEM_RE = re.compile(r"^([ \t]+)((?:[-*+]|\d+[.)])[ \t]+)(.*)$")
_INDENTED_CODE_RE = re.compile(r"^(?: {4,}|\t).*$")


class KnowledgeExtractionError(PermanentIngestionError):
    """Base permanent error for document text extraction failures."""


class UnsupportedDocumentFormatError(KnowledgeExtractionError):
    """Document MIME type is unsupported for text extraction."""


class MalformedDocumentError(KnowledgeExtractionError):
    """Document binary structure or text encoding is malformed or unreadable."""


class EncryptedDocumentError(KnowledgeExtractionError):
    """Document is encrypted or password-protected and cannot be extracted."""


class EmptyExtractedTextError(KnowledgeExtractionError):
    """Document produced no non-whitespace text after extraction and normalization."""


class ExtractedTextLimitExceededError(KnowledgeExtractionError):
    """Extracted document text exceeds the configured character limit."""


@dataclass(frozen=True, slots=True)
class ExtractedDocumentResult:
    """Result of extracting, normalizing, and hashing a document's text."""

    raw_text: str
    normalized_text: str
    sha256: str
    mime_type: str
    char_count: int
    page_count: int | None = None


def normalize_extracted_text(text: str) -> str:
    """Normalize Unicode, line endings, NUL bytes, and whitespace deterministically.

    Preserves Markdown fenced code blocks, indented code lines, and nested list
    indentation while normalizing ordinary prose whitespace and paragraph breaks.
    """
    if not isinstance(text, str):
        raise TypeError("Extracted text must be a string.")

    cleaned = text.replace("\x00", "")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = unicodedata.normalize("NFC", cleaned)

    normalized_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    consecutive_blank = 0

    for line in cleaned.split("\n"):
        if in_fence:
            normalized_lines.append(line)
            stripped_fence = line.lstrip(" \t")
            if (
                stripped_fence.startswith(fence_char * fence_len)
                and stripped_fence.strip(fence_char + " \t") == ""
            ):
                in_fence = False
                fence_char = ""
                fence_len = 0
            consecutive_blank = 0
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            in_fence = True
            fence_char = marker[0]
            fence_len = len(marker)
            normalized_lines.append(line)
            consecutive_blank = 0
            continue

        if not line.strip():
            consecutive_blank += 1
            if consecutive_blank <= 1:
                normalized_lines.append("")
            continue

        consecutive_blank = 0
        list_match = _LIST_ITEM_RE.match(line)
        if list_match:
            indent, bullet, rest = list_match.groups()
            normalized_rest = _HORIZONTAL_WS_RE.sub(" ", rest).strip()
            normalized_lines.append(
                f"{indent}{bullet}{normalized_rest}"
                if normalized_rest
                else f"{indent}{bullet}".rstrip()
            )
        elif _INDENTED_CODE_RE.match(line):
            normalized_lines.append(line)
        else:
            normalized_lines.append(_HORIZONTAL_WS_RE.sub(" ", line).strip())

    while normalized_lines and normalized_lines[0] == "":
        normalized_lines.pop(0)
    while normalized_lines and normalized_lines[-1] == "":
        normalized_lines.pop()

    return "\n".join(normalized_lines)


def hash_normalized_text(normalized_text: str) -> str:
    """Compute lowercase SHA-256 hex digest of UTF-8 normalized text."""
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


def _resolve_max_extracted_chars(max_extracted_chars: int | None) -> int:
    limit = (
        settings.KNOWLEDGE_MAX_EXTRACTED_CHARS
        if max_extracted_chars is None
        else max_extracted_chars
    )
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("max_extracted_chars must be a positive integer.")
    return limit


def _check_char_limit(total_chars: int, limit: int) -> None:
    if total_chars > limit:
        raise ExtractedTextLimitExceededError(
            "Extracted text exceeds the configured maximum character limit.",
            error_code="ExtractedTextLimitExceeded",
        )


def _extract_pdf_text(
    stream: BinaryIO,
    *,
    max_chars: int,
) -> tuple[str, int]:
    try:
        reader = PdfReader(stream, strict=False)
        if reader.is_encrypted:
            raise EncryptedDocumentError(
                "Encrypted PDF documents are not supported.",
                error_code="EncryptedPdf",
            )

        pages: list[str] = []
        total_chars = 0
        page_count = len(reader.pages)

        for page in reader.pages:
            page_text = page.extract_text() or ""
            if page_text:
                separator_len = 2 if pages else 0
                total_chars += separator_len + len(page_text)
                _check_char_limit(total_chars, max_chars)
                pages.append(page_text)

        return "\n\n".join(pages), page_count
    except KnowledgeExtractionError:
        raise
    except (PdfReadError, ValueError, EOFError, OSError, zlib.error) as exc:
        raise MalformedDocumentError(
            "PDF document is malformed or unreadable.",
            error_code="MalformedPdf",
        ) from exc
    except Exception as exc:
        raise MalformedDocumentError(
            "PDF extraction failed due to malformed document structure.",
            error_code="MalformedPdf",
        ) from exc


def _validate_docx_archive_limits(stream: BinaryIO) -> None:
    try:
        with zipfile.ZipFile(stream) as zf:
            entries = zf.infolist()
            if len(entries) > _DOCX_MAX_ENTRY_COUNT:
                raise MalformedDocumentError(
                    "DOCX archive exceeds maximum entry count.",
                    error_code="DocxArchiveLimitExceeded",
                )

            entry_names = [entry.filename for entry in entries]
            if len(entry_names) != len(set(entry_names)):
                raise MalformedDocumentError(
                    "DOCX archive contains duplicate entries.",
                    error_code="MalformedDocx",
                )

            if not _DOCX_REQUIRED_ENTRIES.issubset(set(entry_names)):
                raise MalformedDocumentError(
                    "DOCX archive is missing required Word XML entries.",
                    error_code="MalformedDocx",
                )

            total_decompressed = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise EncryptedDocumentError(
                        "Encrypted DOCX documents are not supported.",
                        error_code="EncryptedDocx",
                    )
                if entry.compress_type not in (
                    zipfile.ZIP_STORED,
                    zipfile.ZIP_DEFLATED,
                ):
                    raise MalformedDocumentError(
                        "DOCX archive uses an unsupported compression method.",
                        error_code="MalformedDocx",
                    )
                if entry.file_size < 0 or entry.compress_size < 0:
                    raise MalformedDocumentError(
                        "DOCX archive has invalid size metadata.",
                        error_code="MalformedDocx",
                    )
                if entry.compress_size == 0 and entry.file_size > 0:
                    raise MalformedDocumentError(
                        "DOCX archive has invalid compressed size metadata.",
                        error_code="MalformedDocx",
                    )
                if entry.compress_size > 0:
                    ratio = entry.file_size / entry.compress_size
                    if ratio > _DOCX_MAX_COMPRESSION_RATIO:
                        raise MalformedDocumentError(
                            "DOCX archive exceeds safe compression ratio.",
                            error_code="DocxArchiveLimitExceeded",
                        )
                total_decompressed += entry.file_size
                if total_decompressed > _DOCX_MAX_DECOMPRESSED_BYTES:
                    raise MalformedDocumentError(
                        "DOCX archive exceeds maximum decompressed size.",
                        error_code="DocxArchiveLimitExceeded",
                    )
    except KnowledgeExtractionError:
        raise
    except (zipfile.BadZipFile, ValueError, OSError, zlib.error) as exc:
        raise MalformedDocumentError(
            "DOCX archive is malformed or unreadable.",
            error_code="MalformedDocx",
        ) from exc


def _extract_docx_text(stream: BinaryIO, *, max_chars: int) -> str:
    stream.seek(0)
    _validate_docx_archive_limits(stream)
    stream.seek(0)

    try:
        document = docx.Document(stream)
        blocks: list[str] = []
        total_chars = 0

        for child in document.element.body.iterchildren():
            if isinstance(child, CT_P):
                text = Paragraph(child, document).text
                if text:
                    separator_len = 2 if blocks else 0
                    total_chars += separator_len + len(text)
                    _check_char_limit(total_chars, max_chars)
                    blocks.append(text)
            elif isinstance(child, CT_Tbl):
                table = Table(child, document)
                for row in table.rows:
                    cell_texts = [cell.text.strip() for cell in row.cells]
                    row_line = " | ".join(t for t in cell_texts if t)
                    if row_line:
                        separator_len = 2 if blocks else 0
                        total_chars += separator_len + len(row_line)
                        _check_char_limit(total_chars, max_chars)
                        blocks.append(row_line)

        return "\n\n".join(blocks)
    except KnowledgeExtractionError:
        raise
    except Exception as exc:
        raise MalformedDocumentError(
            "DOCX document is malformed or unreadable.",
            error_code="MalformedDocx",
        ) from exc


def _extract_utf8_text(stream: BinaryIO, *, max_chars: int) -> str:
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    parts: list[str] = []
    total_chars = 0

    while True:
        chunk = stream.read(_TEXT_READ_CHUNK_BYTES)
        if chunk == b"":
            try:
                decoded = decoder.decode(b"", final=True)
            except UnicodeDecodeError as exc:
                raise MalformedDocumentError(
                    "Text document is not valid UTF-8.",
                    error_code="InvalidTextEncoding",
                ) from exc
            if decoded:
                total_chars += len(decoded)
                _check_char_limit(total_chars, max_chars)
                parts.append(decoded)
            break

        try:
            decoded = decoder.decode(chunk, final=False)
        except UnicodeDecodeError as exc:
            raise MalformedDocumentError(
                "Text document is not valid UTF-8.",
                error_code="InvalidTextEncoding",
            ) from exc

        if decoded:
            total_chars += len(decoded)
            _check_char_limit(total_chars, max_chars)
            parts.append(decoded)

    return "".join(parts)


def extract_document_text(
    stream: BinaryIO,
    *,
    mime_type: str,
    max_extracted_chars: int | None = None,
) -> ExtractedDocumentResult:
    """Extract, normalize, and hash text from a validated document stream."""
    limit = _resolve_max_extracted_chars(max_extracted_chars)
    stream.seek(0)

    page_count: int | None = None
    if mime_type == "application/msword":
        raise UnsupportedDocumentFormatError(
            "Legacy .doc format is not supported for text extraction; "
            "convert to .docx or .pdf.",
            error_code="UnsupportedLegacyDocFormat",
        )
    if mime_type == "application/pdf":
        raw_text, page_count = _extract_pdf_text(stream, max_chars=limit)
    elif (
        mime_type
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ):
        raw_text = _extract_docx_text(stream, max_chars=limit)
    elif mime_type in ("text/plain", "text/markdown"):
        raw_text = _extract_utf8_text(stream, max_chars=limit)
    else:
        raise UnsupportedDocumentFormatError(
            f"Unsupported document MIME type for extraction: '{mime_type}'.",
            error_code="UnsupportedDocumentFormat",
        )

    normalized_text = normalize_extracted_text(raw_text)
    if not normalized_text:
        raise EmptyExtractedTextError(
            "Document contains no extractable text.",
            error_code="EmptyExtractedText",
        )

    _check_char_limit(len(normalized_text), limit)
    sha256 = hash_normalized_text(normalized_text)

    return ExtractedDocumentResult(
        raw_text=raw_text,
        normalized_text=normalized_text,
        sha256=sha256,
        mime_type=mime_type,
        char_count=len(normalized_text),
        page_count=page_count,
    )
