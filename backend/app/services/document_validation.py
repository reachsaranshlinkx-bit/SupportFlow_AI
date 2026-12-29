"""SupportFlow Knowledge Base — Document Upload Validation Service.

Phase 6.3.3.2.3: Secure file validation for the five supported document formats.

Responsibilities
----------------
- Filename sanitization (path traversal, control characters, reserved names).
- File size enforcement (empty-file rejection, 25 MiB hard limit).
- Server-side binary format detection (never trusting the client Content-Type).
- Content-structure validation per format:
    PDF  — ``%PDF`` magic signature (strict; BOM-prefixed PDFs are not supported).
    TXT  — strict UTF-8, no embedded NUL bytes, no non-printable binary content.
    MD   — strict UTF-8 (same rules as TXT; Markdown is a text subset).
    DOC  — OLE2 magic bytes + ``WordDocument`` stream presence via ``olefile``.
    DOCX — ZIP structure + required Word XML entry presence + archive-safety checks.

Design constraints
------------------
- Never uses client-supplied ``Content-Type``.
- Never uses the original filename as a filesystem path.
- File size is enforced **before** content validation so a 1 GiB upload is
  rejected after a streaming byte-count pass rather than fully parsed.
- Restores the stream position to 0 after validation, including on error paths.
- Fully synchronous — callers are responsible for running in a thread if needed
  (``asyncio.to_thread``).
- No network calls, no DB access, no storage writes.

Dependencies
------------
- ``filetype``  (pure Python): detects PDF, DOCX (ZIP-based), PNG, JPEG, etc.
- ``olefile``   (pure Python): parses OLE2 Compound Document files; used to verify
  that a ``.doc`` file genuinely contains a ``WordDocument`` stream and is not merely
  a generic OLE container (e.g. an XLS or PPT file renamed to ``.doc``).
  ``olefile.OleFileIO`` accepts a seekable file-like object directly.
- stdlib ``zipfile``: used for DOCX archive safety checks (entry count, decompressed
  size, compression ratio).  ``zipfile.ZipFile`` accepts a seekable file-like object.
- stdlib ``codecs``: incremental UTF-8 decoder for correct multi-byte boundary handling
  when streaming text files in fixed-size chunks.
"""

from __future__ import annotations

import codecs
import os
import re
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from typing import BinaryIO
from xml.etree.ElementTree import ParseError

import filetype
import olefile
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from app.models.knowledge import MAX_ORIGINAL_FILENAME_LENGTH
from app.schemas.knowledge import ALLOWED_MIME_TYPES

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Number of bytes read for magic-byte / binary detection.
# 512 bytes covers all signatures we check; keep small to avoid buffering.
_SNIFF_SIZE = 512

# PDF must start with this exact sequence (BOM-prefixed PDFs are non-standard
# and not supported; the check is intentionally strict).
_PDF_SIGNATURE = b"%PDF-"

# OLE2 Compound Document magic (8 bytes).
_OLE2_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# DOCX safety thresholds.
# A legitimate 25 MiB DOCX decompresses to roughly 100–300 MiB of XML.
# A ZIP bomb may decompress to tens of GiB.  Cap at 500 MiB total and 1 000 entries.
_DOCX_MAX_ENTRY_COUNT = 1_000
_DOCX_MAX_DECOMPRESSED_BYTES = 500 * 1024 * 1024  # 500 MiB
_DOCX_MAX_COMPRESSION_RATIO = 100  # per individual entry

# For the two required DOCX entries we actually decompress up to this many bytes
# to verify CRC integrity (zipfile verifies CRC on read).
_DOCX_MAX_XML_ENTRY_BYTES = 16 * 1024 * 1024  # 16 MiB
_DOCX_READ_CHUNK_BYTES = 64 * 1024  # 64 KiB

# Required Word XML entries that every valid DOCX must contain.
_DOCX_REQUIRED_ENTRIES = frozenset(
    {
        "[Content_Types].xml",
        "word/document.xml",
    }
)

# Control characters rejected in filenames (ASCII 0x00–0x1F and DEL 0x7F).
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

# Windows reserved device names (case-insensitive).
# Checked against the first dot-segment so that "NUL.tar.gz" is also caught.
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

# Characters illegal in Windows filenames (beyond control characters).
_WINDOWS_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*]')

# Mapping from canonical extension → canonical MIME type.
# Used to enforce that the client-declared extension matches detected content.
_EXTENSION_TO_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Reverse map: MIME → canonical extension (first/preferred one).
_MIME_TO_EXTENSION: dict[str, str] = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}

# ---------------------------------------------------------------------------
# Validation result and exception types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ValidatedFileMetadata:
    """Metadata produced by successful file validation.

    All fields are derived from the actual file content — never from
    client-supplied headers or filenames.
    """

    sanitized_filename: str
    """Original filename, path-stripped and control-character-cleaned."""

    mime_type: str
    """Canonical MIME type detected from file content (not from client Content-Type)."""

    extension: str
    """Lowercase canonical extension, e.g. ``.pdf``, ``.docx``."""

    size_bytes: int
    """Exact byte count of the uploaded file (measured during validation)."""


class DocumentValidationError(Exception):
    """Base class for all document validation failures.

    Raised by :func:`validate_upload` when a file fails any validation check.
    The ``detail`` attribute contains a human-readable explanation safe to
    return in an API error response.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class FilenameValidationError(DocumentValidationError):
    """The original filename is empty, unsafe, or contains illegal characters."""


class FileSizeValidationError(DocumentValidationError):
    """The file is empty or exceeds the maximum allowed size."""


class FileTooLargeValidationError(FileSizeValidationError):
    """The uploaded file exceeds the configured maximum size."""


class MimeTypeValidationError(DocumentValidationError):
    """The detected MIME type is not in the allowed set, or the client
    extension does not match the detected content type."""


class ContentValidationError(DocumentValidationError):
    """The file content does not match the expected structure for its format."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_upload(
    stream: BinaryIO,
    *,
    original_filename: str | None,
    max_bytes: int,
) -> ValidatedFileMetadata:
    """Validate an uploaded file and return sanitized metadata.

    Reads the stream from its current position.  Always seeks back to position 0
    before returning (including on error), so the caller can safely pass the
    stream to storage.

    Validation order
    ----------------
    1. Filename sanitization.
    2. Extension extraction and allowlist check.
    3. Header sniff (empty-file guard).
    4. MIME detection from content.
    5. MIME allowlist + extension-match check.
    6. File size measurement (streaming, enforced *before* content parsing).
    7. Format-specific content validation.

    Parameters
    ----------
    stream:
        A binary-mode, seekable file-like object (e.g. SpooledTemporaryFile
        from FastAPI ``UploadFile``).
    original_filename:
        The filename string from the multipart ``Content-Disposition`` header.
        May be ``None`` or empty; will be sanitized regardless.
    max_bytes:
        Maximum allowed file size in bytes.  Should come from
        ``settings.DOCUMENT_STORAGE_MAX_FILE_BYTES``.

    Returns
    -------
    ValidatedFileMetadata
        Sanitized metadata derived entirely from the actual file content.

    Raises
    ------
    FilenameValidationError
        Filename is empty, unsafe, or contains illegal characters after sanitization.
    FileSizeValidationError
        File is empty or larger than ``max_bytes``.
    MimeTypeValidationError
        MIME type not in allowlist, or extension does not match detected content.
    ContentValidationError
        File content does not conform to its declared format's structure.
    """
    try:
        stream.seek(0)

        # --- Step 1: Filename sanitization ---
        sanitized_filename = _sanitize_filename(original_filename)

        # --- Step 2: Determine expected extension ---
        client_ext = _extract_extension(sanitized_filename)
        if client_ext not in _EXTENSION_TO_MIME:
            raise MimeTypeValidationError(
                f"Unsupported file extension '{client_ext}'. "
                f"Allowed: {', '.join(sorted(_EXTENSION_TO_MIME))}."
            )

        # --- Step 3: Read header bytes for content detection (empty-file guard) ---
        header = stream.read(_SNIFF_SIZE)
        if not header:
            raise FileSizeValidationError("File is empty.")
        stream.seek(0)

        # --- Step 4: Detect content type from bytes ---
        detected_mime = _detect_mime(header, client_ext)

        # --- Step 5: Validate detected MIME against allowlist and extension ---
        if detected_mime not in ALLOWED_MIME_TYPES:
            raise MimeTypeValidationError(
                f"Detected file type '{detected_mime}' is not permitted."
            )
        expected_mime = _EXTENSION_TO_MIME[client_ext]
        if detected_mime != expected_mime:
            raise MimeTypeValidationError(
                f"File extension '{client_ext}' does not match detected "
                f"content type '{detected_mime}'."
            )

        # --- Step 6: Measure exact file size (streaming) BEFORE content parsing ---
        # Enforcing the size limit here prevents large DOC/DOCX/PDF files from being
        # fully buffered or parsed before the byte-count limit is applied.
        stream.seek(0)
        size_bytes = _measure_size(stream, max_bytes=max_bytes)

        # --- Step 7: Format-specific content validation ---
        stream.seek(0)
        _validate_content(stream, detected_mime, header)
        stream.seek(0)

        return ValidatedFileMetadata(
            sanitized_filename=sanitized_filename,
            mime_type=detected_mime,
            extension=client_ext,
            size_bytes=size_bytes,
        )

    except DocumentValidationError:
        stream.seek(0)
        raise
    except Exception:
        stream.seek(0)
        raise


# ---------------------------------------------------------------------------
# Filename sanitization
# ---------------------------------------------------------------------------


def _sanitize_filename(original: str | None) -> str:
    """Return a safe, path-stripped copy of the original filename.

    Raises
    ------
    FilenameValidationError
        On empty input, path traversal, control characters, Windows reserved
        names, filenames that are too long, or filenames with illegal characters.
    """
    if not original:
        raise FilenameValidationError("No filename provided.")

    # Strip any path component from both POSIX and Windows separators.
    # Use os.path.basename on a normalised path so that "../../etc/passwd"
    # and "..\\..\\Windows\\system32\\cmd.exe" both reduce to their basename.
    posix_stripped = original.replace("\\", "/")
    basename = os.path.basename(posix_stripped)

    if not basename or basename in (".", ".."):
        raise FilenameValidationError(
            "Filename must not be empty or a path traversal sequence."
        )

    # Reject control characters (including NUL, CR, LF).
    if _CONTROL_CHAR_RE.search(basename):
        raise FilenameValidationError("Filename contains invalid control characters.")

    # Reject remaining Windows-illegal characters that survive path stripping.
    if _WINDOWS_ILLEGAL_CHARS_RE.search(basename):
        raise FilenameValidationError(
            "Filename contains characters not allowed in filenames."
        )

    # Reject Unicode categories that are visually confusing or zero-width.
    for ch in basename:
        cat = unicodedata.category(ch)
        if cat in ("Cf",):  # format characters (e.g. zero-width joiner)
            raise FilenameValidationError(
                "Filename contains disallowed Unicode formatting characters."
            )

    # Windows reserved device names (CON, NUL, COM1, etc.).
    # Check the first dot-segment so "NUL.tar.gz" → first_segment "NUL" is caught.
    first_segment = basename.split(".")[0].upper()
    if first_segment in _WINDOWS_RESERVED_NAMES:
        raise FilenameValidationError(
            f"Filename '{basename}' uses a reserved Windows device name."
        )

    # Reject filenames that are too long (preserve extension by rejecting, not truncating).
    if len(basename) > MAX_ORIGINAL_FILENAME_LENGTH:
        raise FilenameValidationError(
            f"Filename exceeds the maximum allowed length of "
            f"{MAX_ORIGINAL_FILENAME_LENGTH} characters."
        )

    return basename


def _extract_extension(filename: str) -> str:
    """Return the lowercase extension of *filename*, including the leading dot.

    Raises
    ------
    MimeTypeValidationError
        If the filename has no extension.
    """
    if "." not in filename:
        raise MimeTypeValidationError("Filename has no extension.")
    _, ext = filename.rsplit(".", 1)
    ext_lower = f".{ext.lower()}"
    return ext_lower


# ---------------------------------------------------------------------------
# MIME detection
# ---------------------------------------------------------------------------


def _detect_mime(header: bytes, client_ext: str) -> str:
    """Detect the canonical MIME type from the first ``_SNIFF_SIZE`` bytes.

    Uses ``filetype`` for binary formats (PDF, DOCX).
    Uses OLE2 magic bytes for DOC.
    Falls back to UTF-8 text detection for TXT and Markdown (which have no magic).

    Returns the canonical MIME string — never the client-supplied value.
    """
    # DOC: OLE2 magic — filetype does not detect OLE2, check manually first.
    if header[:8] == _OLE2_SIGNATURE:
        return "application/msword"

    # PDF: explicitly verify — filetype also handles this but be explicit.
    if header[:5] == _PDF_SIGNATURE:
        return "application/pdf"

    # A ZIP-based .docx file is only a candidate.
    # The DOCX validator must verify the actual Word archive structure.
    if client_ext == ".docx" and header.startswith(b"PK\x03\x04"):
        return _EXTENSION_TO_MIME[".docx"]

    # Binary format detection via filetype (handles DOCX as ZIP, plus others).
    kind = filetype.guess(header)
    if kind is not None:
        return kind.mime

    # filetype returns None for plain text (no magic bytes).
    # Accept as text only if the client extension declares a text type.
    if client_ext in (".txt", ".md", ".markdown"):
        return _EXTENSION_TO_MIME[client_ext]

    # Binary file with unknown magic — reject.
    return "application/octet-stream"


# ---------------------------------------------------------------------------
# Format-specific content validators
# ---------------------------------------------------------------------------


def _validate_content(stream: BinaryIO, mime_type: str, header: bytes) -> None:
    """Dispatch to the appropriate format validator.

    ``stream`` is seeked to 0 before this call; individual validators may
    consume the stream.  The caller re-seeks to 0 after this returns.
    """
    if mime_type == "application/pdf":
        _validate_pdf(header)
    elif mime_type in ("text/plain", "text/markdown"):
        _validate_text(stream)
    elif mime_type == "application/msword":
        _validate_doc(stream)
    elif (
        mime_type
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ):
        _validate_docx(stream)


def _validate_pdf(header: bytes) -> None:
    """Verify the PDF magic signature.

    A minimal check: a valid PDF must start with ``%PDF-``.  BOM-prefixed PDFs
    are non-standard and not supported by this validator.  We do not parse the
    full xref table — that is the responsibility of the text-extraction pipeline.
    """
    if not header.startswith(_PDF_SIGNATURE):
        raise ContentValidationError("File does not have a valid PDF signature.")


def _validate_text(stream: BinaryIO) -> None:
    """Verify that the entire file is valid UTF-8 text with no binary content.

    Reads in 64 KiB chunks to avoid buffering the full file.

    Uses :class:`codecs.IncrementalDecoder` to correctly handle multi-byte
    UTF-8 characters that span chunk boundaries (e.g. a 3-byte sequence split
    across two 65 536-byte reads).

    Checks for:
    - UTF-8 decodability (including across chunk boundaries).
    - Absence of NUL bytes (indicates binary content).
    - Absence of non-printable control characters other than CR, LF, TAB, FF, VT.
    """
    chunk_size = 65_536
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    while True:
        chunk = stream.read(chunk_size)
        is_last = len(chunk) < chunk_size  # True when stream is exhausted

        if chunk:
            # NUL byte check — fastest binary indicator.
            if b"\x00" in chunk:
                raise ContentValidationError(
                    "Text file contains NUL bytes; binary content is not allowed."
                )
            # UTF-8 incremental decode — buffers incomplete multi-byte sequences.
            try:
                decoded = decoder.decode(chunk, final=is_last)
            except UnicodeDecodeError as exc:
                raise ContentValidationError(f"File is not valid UTF-8: {exc}") from exc
            # Reject non-printable control characters (except CR, LF, TAB, FF, VT).
            for i, ch in enumerate(decoded):
                cp = ord(ch)
                if cp < 0x20 and cp not in (0x09, 0x0A, 0x0B, 0x0C, 0x0D):
                    raise ContentValidationError(
                        f"Text file contains non-printable control character "
                        f"U+{cp:04X} at decoded offset {i}."
                    )
        else:
            # Flush the decoder on the final (empty) read.
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError as exc:
                raise ContentValidationError(f"File is not valid UTF-8: {exc}") from exc

        if is_last:
            break


def _validate_doc(stream: BinaryIO) -> None:
    """Verify that an OLE2 file contains a real WordDocument stream."""
    try:
        ole = olefile.OleFileIO(
            stream,
            raise_defects=olefile.DEFECT_INCORRECT,
        )
    except Exception as exc:
        raise ContentValidationError(
            f"File is not a valid OLE2 Compound Document: {exc}"
        ) from exc

    try:
        entry_type = ole.get_type("WordDocument")

        if entry_type != olefile.STGTY_STREAM:
            raise ContentValidationError(
                "File does not contain a valid WordDocument stream. "
                "This is not a valid Word .doc file."
            )
    finally:
        ole.close()


def _validate_docx(stream: BinaryIO) -> None:
    """Validate DOCX ZIP structure, decompression safety, CRC and XML."""

    expected_roots = {
        "[Content_Types].xml": (
            "{http://schemas.openxmlformats.org/package/2006/content-types}Types"
        ),
        "word/document.xml": (
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document"
        ),
    }

    try:
        with zipfile.ZipFile(stream) as zf:
            entries = zf.infolist()

            if len(entries) > _DOCX_MAX_ENTRY_COUNT:
                raise ContentValidationError(
                    f"DOCX archive has too many entries ({len(entries)}); "
                    f"maximum is {_DOCX_MAX_ENTRY_COUNT}."
                )

            entry_names = [entry.filename for entry in entries]

            if len(entry_names) != len(set(entry_names)):
                raise ContentValidationError(
                    "DOCX archive contains duplicate entry names."
                )

            missing = _DOCX_REQUIRED_ENTRIES - set(entry_names)

            if missing:
                raise ContentValidationError(
                    "DOCX archive is missing required entries: "
                    f"{', '.join(sorted(missing))}."
                )

            # First pass: reject suspicious metadata before decompression.
            total_metadata_size = 0

            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise ContentValidationError(
                        f"DOCX entry '{entry.filename}' is encrypted."
                    )

                if entry.compress_type not in (
                    zipfile.ZIP_STORED,
                    zipfile.ZIP_DEFLATED,
                ):
                    raise ContentValidationError(
                        f"DOCX entry '{entry.filename}' uses "
                        "an unsupported compression method."
                    )

                if entry.file_size < 0 or entry.compress_size < 0:
                    raise ContentValidationError(
                        "DOCX archive contains invalid size metadata."
                    )

                if entry.compress_size == 0:
                    if entry.file_size > 0:
                        raise ContentValidationError(
                            f"DOCX entry '{entry.filename}' has invalid "
                            "compressed-size metadata."
                        )
                else:
                    ratio = entry.file_size / entry.compress_size

                    if ratio > _DOCX_MAX_COMPRESSION_RATIO:
                        raise ContentValidationError(
                            f"DOCX entry '{entry.filename}' has a suspicious "
                            f"compression ratio ({ratio:.1f}:1); "
                            "possible ZIP bomb."
                        )

                total_metadata_size += entry.file_size

                if total_metadata_size > _DOCX_MAX_DECOMPRESSED_BYTES:
                    raise ContentValidationError(
                        "DOCX archive decompressed size exceeds "
                        f"{_DOCX_MAX_DECOMPRESSED_BYTES // (1024 * 1024)} "
                        "MiB limit; possible ZIP bomb."
                    )

            # Keep only the two required XML files in memory.
            xml_contents = {name: bytearray() for name in _DOCX_REQUIRED_ENTRIES}

            # Second pass: fully decompress EVERY entry.
            # Reading to EOF allows zipfile to verify CRC checksums.
            total_actual_size = 0

            for entry in entries:
                actual_entry_size = 0

                with zf.open(entry, "r") as member:
                    while True:
                        chunk = member.read(_DOCX_READ_CHUNK_BYTES)

                        if not chunk:
                            break

                        chunk_size = len(chunk)
                        actual_entry_size += chunk_size
                        total_actual_size += chunk_size

                        if actual_entry_size > entry.file_size:
                            raise ContentValidationError(
                                f"DOCX entry '{entry.filename}' exceeds "
                                "its declared uncompressed size."
                            )

                        if total_actual_size > _DOCX_MAX_DECOMPRESSED_BYTES:
                            raise ContentValidationError(
                                "DOCX archive actual decompressed size "
                                "exceeds the configured limit."
                            )

                        if entry.filename in xml_contents:
                            if actual_entry_size > _DOCX_MAX_XML_ENTRY_BYTES:
                                raise ContentValidationError(
                                    f"DOCX XML entry '{entry.filename}' "
                                    "exceeds the XML size limit."
                                )

                            xml_contents[entry.filename].extend(chunk)

                if actual_entry_size != entry.file_size:
                    raise ContentValidationError(
                        f"DOCX entry '{entry.filename}' has an "
                        "inconsistent uncompressed size."
                    )

            # Third pass: safely parse required XML.
            for entry_name, expected_root in expected_roots.items():
                try:
                    root = DefusedET.fromstring(
                        bytes(xml_contents[entry_name]),
                        forbid_dtd=True,
                        forbid_entities=True,
                        forbid_external=True,
                    )
                except (
                    DefusedXmlException,
                    ParseError,
                    ValueError,
                ) as exc:
                    raise ContentValidationError(
                        f"DOCX XML entry '{entry_name}' is invalid or unsafe: {exc}"
                    ) from exc

                if root.tag != expected_root:
                    raise ContentValidationError(
                        f"DOCX XML entry '{entry_name}' has an unexpected root element."
                    )

    except ContentValidationError:
        raise
    except (
        zipfile.BadZipFile,
        RuntimeError,
        OSError,
        EOFError,
        zlib.error,
        NotImplementedError,
    ) as exc:
        raise ContentValidationError(
            f"DOCX ZIP archive could not be read completely or CRC-verified: {exc}"
        ) from exc


# ---------------------------------------------------------------------------
# File size measurement
# ---------------------------------------------------------------------------


def _measure_size(stream: BinaryIO, *, max_bytes: int) -> int:
    """Count bytes in *stream* without loading the full content into memory.

    Raises
    ------
    FileSizeValidationError
        If the stream is empty or exceeds ``max_bytes``.
    """
    chunk_size = 65_536
    total = 0
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise FileTooLargeValidationError(
                f"File size exceeds the maximum allowed size of "
                f"{max_bytes // (1024 * 1024)} MiB."
            )
    if total == 0:
        raise FileSizeValidationError("File is empty.")
    return total


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------

__all__ = [
    # Semi-private constants exposed for test access.
    "_DOCX_MAX_COMPRESSION_RATIO",
    "_DOCX_MAX_DECOMPRESSED_BYTES",
    "_DOCX_MAX_ENTRY_COUNT",
    "_EXTENSION_TO_MIME",
    "_MIME_TO_EXTENSION",
    "ContentValidationError",
    "DocumentValidationError",
    "FileSizeValidationError",
    "FileTooLargeValidationError",
    "FilenameValidationError",
    "MimeTypeValidationError",
    "ValidatedFileMetadata",
    "validate_upload",
]
