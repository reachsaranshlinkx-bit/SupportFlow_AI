"""Tests for Phase 6.3.3.2.3 — Secure Knowledge Base Document Validation.

All tests are in-memory: no database, no network, no filesystem I/O.
Fixtures build minimal valid binary structures from scratch.
"""

from __future__ import annotations

import io
import warnings
import zipfile
from unittest.mock import MagicMock, patch

import olefile
import pytest

from app.models.knowledge import MAX_ORIGINAL_FILENAME_LENGTH
from app.services.document_validation import (
    _DOCX_MAX_ENTRY_COUNT,
    _OLE2_SIGNATURE,
    _PDF_SIGNATURE,
    ContentValidationError,
    FilenameValidationError,
    FileSizeValidationError,
    MimeTypeValidationError,
    ValidatedFileMetadata,
    validate_upload,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_25_MiB = 25 * 1024 * 1024

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


def _stream(data: bytes) -> io.BytesIO:
    """Wrap bytes in a seekable BytesIO stream."""
    return io.BytesIO(data)


def _minimal_pdf() -> bytes:
    return b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def _minimal_txt() -> bytes:
    return b"Hello, world!\nThis is plain text.\n"


def _minimal_md() -> bytes:
    return b"# Heading\n\nSome *markdown* content.\n"


def _minimal_docx() -> bytes:
    """Build a minimal valid DOCX (ZIP with required Word XML entries)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# DOCX security test fixtures
# ---------------------------------------------------------------------------

_VALID_CONTENT_TYPES_XML = (
    b'<?xml version="1.0"?>'
    b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    b'<Default Extension="rels" '
    b'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    b"</Types>"
)

_VALID_WORD_DOCUMENT_XML = (
    b'<?xml version="1.0"?>'
    b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
    b'wordprocessingml/2006/main">'
    b"<w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body>"
    b"</w:document>"
)


def _docx_with_xml(
    content_types: bytes = _VALID_CONTENT_TYPES_XML,
    document: bytes = _VALID_WORD_DOCUMENT_XML,
) -> bytes:
    """Build a DOCX archive with supplied XML contents."""
    buf = io.BytesIO()

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/document.xml", document)

    return buf.getvalue()


def _minimal_ole2_with_word_stream() -> bytes:
    """Return the bytes of a minimal valid OLE2 file containing a WordDocument stream.

    Building a fully compliant OLE2 binary from scratch is complex; we use
    unittest.mock to avoid a real olefile dependency in the "valid DOC" path.
    For tests that must exercise the real parser (invalid OLE2, missing stream),
    we craft the bytes carefully.
    """
    # We cannot easily build a byte-perfect OLE2 without olefile write support,
    # so valid-DOC tests mock olefile.OleFileIO.  See TestDOCValidation.
    return _OLE2_SIGNATURE + b"\x00" * 504  # 512 bytes starting with OLE2 magic


# ---------------------------------------------------------------------------
# TestFilenameValidation
# ---------------------------------------------------------------------------


class TestFilenameValidation:
    """Tests for _sanitize_filename via validate_upload."""

    def _call(self, filename: str | None, data: bytes = _minimal_pdf()) -> None:
        """Call validate_upload with a given filename and PDF-like content."""
        validate_upload(
            _stream(data),
            original_filename=filename,
            max_bytes=_25_MiB,
        )

    def test_valid_filename_pdf(self) -> None:
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename="report.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "report.pdf"
        assert result.extension == ".pdf"

    def test_valid_filename_with_spaces(self) -> None:
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename="my report 2024.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "my report 2024.pdf"

    def test_empty_filename_raises(self) -> None:
        with pytest.raises(FilenameValidationError, match="No filename provided"):
            self._call("")

    def test_none_filename_raises(self) -> None:
        with pytest.raises(FilenameValidationError, match="No filename provided"):
            self._call(None)

    def test_windows_path_traversal(self) -> None:
        # Path is stripped; only the basename "passwd.pdf" remains — which is valid.
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename="..\\..\\etc\\passwd.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "passwd.pdf"

    def test_posix_path_traversal(self) -> None:
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename="../../etc/passwd.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "passwd.pdf"

    def test_mixed_separators_traversal(self) -> None:
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename="..\\..//etc/passwd.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "passwd.pdf"

    def test_control_character_in_filename(self) -> None:
        with pytest.raises(FilenameValidationError, match="control characters"):
            self._call("file\x00name.pdf")

    def test_windows_reserved_CON(self) -> None:
        with pytest.raises(
            FilenameValidationError, match="reserved Windows device name"
        ):
            self._call("CON.pdf")

    def test_windows_reserved_NUL_multiple_ext(self) -> None:
        """NUL.tar.pdf — first segment 'NUL' must be caught."""
        with pytest.raises(
            FilenameValidationError, match="reserved Windows device name"
        ):
            self._call("NUL.tar.pdf")

    def test_filename_too_long_raises(self) -> None:
        long_name = "a" * (MAX_ORIGINAL_FILENAME_LENGTH - 3) + ".pdf"
        assert len(long_name) > MAX_ORIGINAL_FILENAME_LENGTH
        with pytest.raises(
            FilenameValidationError, match="exceeds the maximum allowed length"
        ):
            self._call(long_name)

    def test_filename_at_exact_limit_passes(self) -> None:
        # stem of length (MAX - 4) + ".pdf" = MAX exactly
        stem = "a" * (MAX_ORIGINAL_FILENAME_LENGTH - 4)
        filename = stem + ".pdf"
        assert len(filename) == MAX_ORIGINAL_FILENAME_LENGTH
        result = validate_upload(
            _stream(_minimal_pdf()),
            original_filename=filename,
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == filename

    def test_windows_illegal_chars(self) -> None:
        with pytest.raises(FilenameValidationError, match="characters not allowed"):
            self._call("file<name.pdf")

    def test_dot_only_filename(self) -> None:
        with pytest.raises(FilenameValidationError, match="path traversal"):
            self._call(".")

    def test_dotdot_filename(self) -> None:
        with pytest.raises(FilenameValidationError, match="path traversal"):
            self._call("..")

    def test_unicode_zero_width_joiner_raises(self) -> None:
        # U+200D ZERO WIDTH JOINER is a Cf (format) category character.
        filename = "file\u200dname.pdf"
        with pytest.raises(FilenameValidationError, match="Unicode formatting"):
            self._call(filename)


# ---------------------------------------------------------------------------
# TestExtensionValidation
# ---------------------------------------------------------------------------


class TestExtensionValidation:
    def test_no_extension_raises(self) -> None:
        with pytest.raises(MimeTypeValidationError, match="no extension"):
            validate_upload(
                _stream(_minimal_pdf()),
                original_filename="README",
                max_bytes=_25_MiB,
            )

    def test_unsupported_extension_exe(self) -> None:
        with pytest.raises(MimeTypeValidationError, match="Unsupported file extension"):
            validate_upload(
                _stream(b"MZ" + b"\x00" * 100),
                original_filename="malware.exe",
                max_bytes=_25_MiB,
            )

    def test_unsupported_extension_html(self) -> None:
        with pytest.raises(MimeTypeValidationError, match="Unsupported file extension"):
            validate_upload(
                _stream(b"<html></html>"),
                original_filename="page.html",
                max_bytes=_25_MiB,
            )

    def test_unsupported_extension_py(self) -> None:
        with pytest.raises(MimeTypeValidationError, match="Unsupported file extension"):
            validate_upload(
                _stream(b"print('hello')"),
                original_filename="script.py",
                max_bytes=_25_MiB,
            )

    def test_all_supported_extensions_pass(self) -> None:
        cases = [
            ("doc.pdf", _minimal_pdf()),
            ("doc.txt", _minimal_txt()),
            ("doc.md", _minimal_md()),
            ("doc.markdown", _minimal_md()),
        ]
        for filename, data in cases:
            result = validate_upload(
                _stream(data),
                original_filename=filename,
                max_bytes=_25_MiB,
            )
            assert isinstance(result, ValidatedFileMetadata)

    def test_docx_extension_passes(self) -> None:
        result = validate_upload(
            _stream(_minimal_docx()),
            original_filename="doc.docx",
            max_bytes=_25_MiB,
        )
        assert result.extension == ".docx"


# ---------------------------------------------------------------------------
# TestFileSizeValidation
# ---------------------------------------------------------------------------


class TestFileSizeValidation:
    def test_empty_file_raises(self) -> None:
        with pytest.raises(FileSizeValidationError, match="empty"):
            validate_upload(
                _stream(b""),
                original_filename="empty.pdf",
                max_bytes=_25_MiB,
            )

    def test_file_exactly_at_limit_passes(self) -> None:
        # Build a "file" that is exactly 25 MiB.
        # We use a valid PDF header + padding so MIME detection passes.
        data = _PDF_SIGNATURE + b" " * (_25_MiB - len(_PDF_SIGNATURE))
        assert len(data) == _25_MiB
        result = validate_upload(
            _stream(data),
            original_filename="big.pdf",
            max_bytes=_25_MiB,
        )
        assert result.size_bytes == _25_MiB

    def test_file_one_byte_over_limit_raises(self) -> None:
        data = _PDF_SIGNATURE + b" " * (_25_MiB - len(_PDF_SIGNATURE) + 1)
        assert len(data) == _25_MiB + 1
        with pytest.raises(
            FileSizeValidationError, match="exceeds the maximum allowed size"
        ):
            validate_upload(
                _stream(data),
                original_filename="toobig.pdf",
                max_bytes=_25_MiB,
            )

    def test_size_measured_correctly(self) -> None:
        data = _minimal_pdf()
        result = validate_upload(
            _stream(data),
            original_filename="report.pdf",
            max_bytes=_25_MiB,
        )
        assert result.size_bytes == len(data)

    def test_size_checked_before_content_validation_doc(self) -> None:
        """An oversize DOC file must be rejected before olefile parsing."""
        # Craft a file that starts with OLE2 magic but is 1 byte over limit.
        data = _OLE2_SIGNATURE + b"\x00" * (_25_MiB - len(_OLE2_SIGNATURE) + 1)
        with pytest.raises(
            FileSizeValidationError, match="exceeds the maximum allowed size"
        ):
            validate_upload(
                _stream(data),
                original_filename="big.doc",
                max_bytes=_25_MiB,
            )

    def test_size_checked_before_content_validation_docx(self) -> None:
        """An oversize DOCX file must be rejected before ZIP parsing."""
        # Build a valid small DOCX then pad it massively.
        small_docx = _minimal_docx()
        # We just need the first 512 bytes to look like a ZIP (PK magic).
        data = small_docx[:4] + b"\x00" * (_25_MiB - 4 + 1)
        # This won't be valid DOCX content-wise, but the size check comes first.
        # The ZIP header is preserved so filetype detects it as ZIP/DOCX.
        # Rebuild properly: pad the actual docx bytes.
        data = small_docx + b"\x00" * (_25_MiB - len(small_docx) + 1)
        with pytest.raises(
            FileSizeValidationError, match="exceeds the maximum allowed size"
        ):
            validate_upload(
                _stream(data),
                original_filename="big.docx",
                max_bytes=_25_MiB,
            )


# ---------------------------------------------------------------------------
# TestPDFValidation
# ---------------------------------------------------------------------------


class TestPDFValidation:
    def test_valid_minimal_pdf(self) -> None:
        data = _minimal_pdf()
        result = validate_upload(
            _stream(data),
            original_filename="report.pdf",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "application/pdf"
        assert result.extension == ".pdf"

    def test_pdf_wrong_signature_raises(self) -> None:
        # JFIF header (JPEG) with .pdf extension
        jfif = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 100
        with pytest.raises((MimeTypeValidationError, ContentValidationError)):
            validate_upload(
                _stream(jfif),
                original_filename="fake.pdf",
                max_bytes=_25_MiB,
            )

    def test_pdf_just_signature_passes(self) -> None:
        """A file with only %PDF- header and minimal content still passes signature check."""
        data = b"%PDF-1.4\n%%EOF"
        result = validate_upload(
            _stream(data),
            original_filename="minimal.pdf",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "application/pdf"

    def test_pdf_spoofed_as_txt_raises(self) -> None:
        """PDF bytes with .txt extension must fail MIME/extension mismatch."""
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_pdf()),
                original_filename="disguised.txt",
                max_bytes=_25_MiB,
            )


# ---------------------------------------------------------------------------
# TestTXTValidation
# ---------------------------------------------------------------------------


class TestTXTValidation:
    def test_valid_ascii_text(self) -> None:
        result = validate_upload(
            _stream(b"Hello world\n"),
            original_filename="hello.txt",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/plain"

    def test_valid_utf8_text(self) -> None:
        # Multi-byte UTF-8 characters.
        data = "Héllo wörld — こんにちは\n".encode()
        result = validate_upload(
            _stream(data),
            original_filename="utf8.txt",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/plain"

    def test_utf8_chunk_boundary(self) -> None:
        """A 3-byte UTF-8 character (€ = 0xE2 0x82 0xAC) split at a 65536-byte boundary.

        Position 65535 holds the first byte of '€'; bytes 65536-65537 are in chunk 2.
        The incremental decoder must handle this without raising.
        """
        euro = "€".encode()  # 3 bytes: 0xE2 0x82 0xAC
        # Place euro so its first byte lands at index 65535 (last byte of chunk 1).
        content = b"A" * 65535 + euro + b"B" * 100
        result = validate_upload(
            _stream(content),
            original_filename="boundary.txt",
            max_bytes=_25_MiB,
        )
        assert result.size_bytes == len(content)

    def test_nul_byte_raises(self) -> None:
        data = b"Hello\x00World\n"
        with pytest.raises(ContentValidationError, match="NUL bytes"):
            validate_upload(
                _stream(data),
                original_filename="plain.txt",
                max_bytes=_25_MiB,
            )

    def test_invalid_utf8_raises(self) -> None:
        data = b"Hello \xff World\n"
        with pytest.raises(ContentValidationError, match="UTF-8"):
            validate_upload(
                _stream(data),
                original_filename="bad_utf8.txt",
                max_bytes=_25_MiB,
            )

    def test_control_char_SOH_raises(self) -> None:
        # SOH (0x01) is not in the allowed set (CR, LF, TAB, FF, VT).
        data = b"Hello\x01World\n"
        with pytest.raises(
            ContentValidationError, match="non-printable control character"
        ):
            validate_upload(
                _stream(data),
                original_filename="ctrl.txt",
                max_bytes=_25_MiB,
            )

    def test_allowed_control_chars_pass(self) -> None:
        # CR (0x0D), LF (0x0A), TAB (0x09), FF (0x0C), VT (0x0B) are permitted.
        data = b"Line1\r\nLine2\tTabbed\x0bVT\x0cFF\n"
        result = validate_upload(
            _stream(data),
            original_filename="controls.txt",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/plain"

    def test_binary_content_disguised_as_txt_raises(self) -> None:
        """PDF bytes with .txt extension must be rejected (MIME mismatch)."""
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_pdf()),
                original_filename="hidden.txt",
                max_bytes=_25_MiB,
            )


# ---------------------------------------------------------------------------
# TestMarkdownValidation
# ---------------------------------------------------------------------------


class TestMarkdownValidation:
    def test_valid_markdown(self) -> None:
        result = validate_upload(
            _stream(_minimal_md()),
            original_filename="readme.md",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/markdown"
        assert result.extension == ".md"

    def test_markdown_dot_markdown_extension(self) -> None:
        result = validate_upload(
            _stream(_minimal_md()),
            original_filename="readme.markdown",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/markdown"
        assert result.extension == ".markdown"

    def test_markdown_invalid_utf8_raises(self) -> None:
        data = b"# Heading\n\xff invalid utf-8\n"
        with pytest.raises(ContentValidationError, match="UTF-8"):
            validate_upload(
                _stream(data),
                original_filename="bad.md",
                max_bytes=_25_MiB,
            )

    def test_markdown_binary_raises(self) -> None:
        """NUL bytes in a .md file must be rejected."""
        data = b"# OK\n\x00binary\n"
        with pytest.raises(ContentValidationError, match="NUL bytes"):
            validate_upload(
                _stream(data),
                original_filename="binary.md",
                max_bytes=_25_MiB,
            )


# ---------------------------------------------------------------------------
# TestDOCValidation
# ---------------------------------------------------------------------------


class TestDOCValidation:
    """Tests for DOC (OLE2) validation.

    Valid-DOC tests use unittest.mock to avoid needing a byte-perfect OLE2 binary.
    Invalid-structure tests verify the actual error paths.
    """

    def test_valid_doc_with_word_stream(self) -> None:
        """A valid OLE2 file with WordDocument stream passes."""
        ole_mock = MagicMock()
        ole_mock.get_type.return_value = olefile.STGTY_STREAM

        data = _OLE2_SIGNATURE + b"\x00" * 504
        source = _stream(data)

        with patch(
            "app.services.document_validation.olefile.OleFileIO",
            return_value=ole_mock,
        ) as ole_factory:
            result = validate_upload(
                source,
                original_filename="document.doc",
                max_bytes=_25_MiB,
            )

        assert result.mime_type == "application/msword"
        ole_factory.assert_called_once_with(
            source,
            raise_defects=olefile.DEFECT_INCORRECT,
        )
        ole_mock.get_type.assert_called_once_with("WordDocument")
        ole_mock.close.assert_called_once()

    def test_doc_wrong_magic_raises(self) -> None:
        """Random bytes with .doc extension must fail MIME detection."""
        with pytest.raises((MimeTypeValidationError, ContentValidationError)):
            validate_upload(
                _stream(b"\x00" * 512),
                original_filename="fake.doc",
                max_bytes=_25_MiB,
            )

    def test_doc_ole2_without_word_stream_raises(self) -> None:
        """An OLE storage named WordDocument must not pass as a Word stream."""
        ole_mock = MagicMock()
        ole_mock.get_type.return_value = olefile.STGTY_STORAGE

        data = _OLE2_SIGNATURE + b"\x00" * 504

        with (
            patch(
                "app.services.document_validation.olefile.OleFileIO",
                return_value=ole_mock,
            ),
            pytest.raises(ContentValidationError, match="WordDocument stream"),
        ):
            validate_upload(
                _stream(data),
                original_filename="spreadsheet.doc",
                max_bytes=_25_MiB,
            )

        ole_mock.close.assert_called_once()

    def test_doc_truncated_ole_raises(self) -> None:
        """Corrupted OLE2 (only magic, no content) causes olefile to raise."""
        data = _OLE2_SIGNATURE  # Only 8 bytes — not a valid OLE2 container.
        with pytest.raises((ContentValidationError, FileSizeValidationError)):
            validate_upload(
                _stream(data),
                original_filename="truncated.doc",
                max_bytes=_25_MiB,
            )

    def test_doc_spoofed_as_pdf_raises(self) -> None:
        """OLE2 bytes with .pdf extension must fail MIME/extension mismatch."""
        data = _OLE2_SIGNATURE + b"\x00" * 504
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(data),
                original_filename="disguised.pdf",
                max_bytes=_25_MiB,
            )

    def test_doc_size_checked_before_ole_parsing(self) -> None:
        """Oversize DOC must be rejected before olefile is called."""
        data = _OLE2_SIGNATURE + b"\x00" * (_25_MiB - len(_OLE2_SIGNATURE) + 1)
        called = []

        original_ole = __import__("olefile").OleFileIO

        def mock_ole(stream: object) -> object:
            called.append(True)
            return original_ole(stream)  # type: ignore[arg-type]

        with (
            patch(
                "app.services.document_validation.olefile.OleFileIO",
                side_effect=mock_ole,
            ),
            pytest.raises(FileSizeValidationError),
        ):
            validate_upload(
                _stream(data),
                original_filename="big.doc",
                max_bytes=_25_MiB,
            )

        assert not called, "olefile.OleFileIO must not be called for an oversize file"


# ---------------------------------------------------------------------------
# TestDOCXValidation
# ---------------------------------------------------------------------------


class TestDOCXValidation:
    def test_valid_minimal_docx(self) -> None:
        result = validate_upload(
            _stream(_minimal_docx()),
            original_filename="doc.docx",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert result.extension == ".docx"

    def test_docx_missing_content_types_raises(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Intentionally omit [Content_Types].xml
            zf.writestr("word/document.xml", "<w:document/>")
        with pytest.raises(ContentValidationError, match="missing required entries"):
            validate_upload(
                _stream(buf.getvalue()),
                original_filename="bad.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_missing_word_document_raises(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Intentionally omit word/document.xml
            zf.writestr("[Content_Types].xml", "<Types/>")
        with pytest.raises(ContentValidationError, match="missing required entries"):
            validate_upload(
                _stream(buf.getvalue()),
                original_filename="bad.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_bad_zip_raises(self) -> None:
        with pytest.raises(ContentValidationError, match="ZIP"):
            validate_upload(
                _stream(b"PK\x03\x04"),
                original_filename="bad.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_too_many_entries_raises(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document/>")
            for i in range(_DOCX_MAX_ENTRY_COUNT):  # pushes total over limit
                zf.writestr(f"file{i}.bin", b"x")
        with pytest.raises(ContentValidationError, match="too many entries"):
            validate_upload(
                _stream(buf.getvalue()),
                original_filename="bomb.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_high_compression_ratio_raises(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Reject a DOCX containing a highly compressed entry."""
        monkeypatch.setattr(
            "app.services.document_validation._DOCX_MAX_COMPRESSION_RATIO",
            5,
        )

        buf = io.BytesIO()

        with zipfile.ZipFile(
            buf,
            "w",
            compression=zipfile.ZIP_DEFLATED,
        ) as zf:
            zf.writestr(
                "[Content_Types].xml",
                "<Types/>",
                compress_type=zipfile.ZIP_STORED,
            )
            zf.writestr(
                "word/document.xml",
                "<w:document/>",
                compress_type=zipfile.ZIP_STORED,
            )
            zf.writestr(
                "word/extra.xml",
                b"A" * 10_000,
                compress_type=zipfile.ZIP_DEFLATED,
            )

        with pytest.raises(
            ContentValidationError,
            match="compression ratio",
        ):
            validate_upload(
                _stream(buf.getvalue()),
                original_filename="bomb.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_decompressed_size_exceeds_limit_raises(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Reject a DOCX exceeding the aggregate decompressed-size limit."""
        monkeypatch.setattr(
            "app.services.document_validation._DOCX_MAX_DECOMPRESSED_BYTES",
            100,
        )
        monkeypatch.setattr(
            "app.services.document_validation._DOCX_MAX_COMPRESSION_RATIO",
            10_000,
        )

        data = _minimal_docx()

        with pytest.raises(
            ContentValidationError,
            match="decompressed size",
        ):
            validate_upload(
                _stream(data),
                original_filename="bomb.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_required_entries_actually_readable(self) -> None:
        """A read failure in a required DOCX entry must be rejected."""

        good_docx = _minimal_docx()
        original_open = zipfile.ZipFile.open

        def mock_open(
            self: zipfile.ZipFile,
            name: str | zipfile.ZipInfo,
            *args: object,
            **kwargs: object,
        ) -> object:
            # The validator now passes ZipInfo objects to ZipFile.open().
            entry_name = name.filename if isinstance(name, zipfile.ZipInfo) else name

            if entry_name == "[Content_Types].xml":
                raise zipfile.BadZipFile("CRC mismatch")

            return original_open(self, name, *args, **kwargs)

        with (
            patch.object(zipfile.ZipFile, "open", mock_open),
            pytest.raises(ContentValidationError, match="could not be read"),
        ):
            validate_upload(
                _stream(good_docx),
                original_filename="corrupt.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_duplicate_entry_names_raise(self) -> None:
        """Duplicate ZIP filenames must be rejected."""
        buf = io.BytesIO()

        with (
            zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf,
            warnings.catch_warnings(record=True) as caught,
        ):
            warnings.simplefilter("always", UserWarning)

            zf.writestr(
                "[Content_Types].xml",
                _VALID_CONTENT_TYPES_XML,
            )
            zf.writestr(
                "word/document.xml",
                _VALID_WORD_DOCUMENT_XML,
            )
            zf.writestr(
                "word/document.xml",
                _VALID_WORD_DOCUMENT_XML,
            )

        assert any(
            issubclass(item.category, UserWarning)
            and "Duplicate name" in str(item.message)
            for item in caught
        )

        with pytest.raises(
            ContentValidationError,
            match="duplicate entry names",
        ):
            validate_upload(
                _stream(buf.getvalue()),
                original_filename="duplicate.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_encrypted_entry_is_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Encrypted ZIP entries must be rejected before decompression."""
        original_infolist = zipfile.ZipFile.infolist

        def encrypted_infolist(
            archive: zipfile.ZipFile,
        ) -> list[zipfile.ZipInfo]:
            entries = original_infolist(archive)
            entries[0].flag_bits |= 0x1
            return entries

        monkeypatch.setattr(
            zipfile.ZipFile,
            "infolist",
            encrypted_infolist,
        )

        with pytest.raises(ContentValidationError, match="encrypted"):
            validate_upload(
                _stream(_docx_with_xml()),
                original_filename="encrypted.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_malformed_content_types_xml_raises(self) -> None:
        """Malformed Content_Types XML must be rejected."""
        data = _docx_with_xml(content_types=b"<Types>")

        with pytest.raises(
            ContentValidationError,
            match="invalid or unsafe",
        ):
            validate_upload(
                _stream(data),
                original_filename="malformed-content-types.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_malformed_word_document_xml_raises(self) -> None:
        """Malformed Word document XML must be rejected."""
        data = _docx_with_xml(document=b"<w:document>")

        with pytest.raises(
            ContentValidationError,
            match="invalid or unsafe",
        ):
            validate_upload(
                _stream(data),
                original_filename="malformed-document.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_dtd_entity_declaration_is_rejected(self) -> None:
        """XML DTD/entity declarations must be rejected."""
        unsafe_xml = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE Types [<!ENTITY injected "blocked">]>'
            b'<Types xmlns="http://schemas.openxmlformats.org/'
            b'package/2006/content-types">&injected;</Types>'
        )

        data = _docx_with_xml(content_types=unsafe_xml)

        with pytest.raises(
            ContentValidationError,
            match="invalid or unsafe",
        ):
            validate_upload(
                _stream(data),
                original_filename="unsafe-xml.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_unexpected_xml_root_is_rejected(self) -> None:
        """Required XML files must have their expected root elements."""
        data = _docx_with_xml(content_types=b"<UnexpectedRoot/>")

        with pytest.raises(
            ContentValidationError,
            match="unexpected root element",
        ):
            validate_upload(
                _stream(data),
                original_filename="wrong-root.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_spoofed_as_txt_raises(self) -> None:
        """ZIP bytes with .txt extension must be rejected (MIME mismatch)."""
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_docx()),
                original_filename="hidden.txt",
                max_bytes=_25_MiB,
            )

    def test_docx_size_checked_before_zip_parsing(self) -> None:
        """Oversize DOCX must be rejected before ZipFile is called."""
        small = _minimal_docx()
        data = small + b"\x00" * (_25_MiB - len(small) + 1)
        zip_called = []

        original_zip = zipfile.ZipFile.__init__

        def tracking_init(self: object, *args: object, **kwargs: object) -> None:
            zip_called.append(True)
            original_zip(self, *args, **kwargs)  # type: ignore[misc]

        with (
            patch.object(zipfile.ZipFile, "__init__", tracking_init),
            pytest.raises(FileSizeValidationError),
        ):
            validate_upload(
                _stream(data),
                original_filename="big.docx",
                max_bytes=_25_MiB,
            )
        assert not zip_called, "ZipFile must not be opened for an oversize file"


# ---------------------------------------------------------------------------
# TestStreamRestoration
# ---------------------------------------------------------------------------


class TestStreamRestoration:
    """Stream must be at position 0 after validate_upload, success or failure."""

    def test_stream_at_zero_after_success(self) -> None:
        s = _stream(_minimal_pdf())
        validate_upload(s, original_filename="ok.pdf", max_bytes=_25_MiB)
        assert s.tell() == 0

    def test_stream_at_zero_after_validation_error(self) -> None:
        # Size limit error.
        data = _PDF_SIGNATURE + b" " * (_25_MiB - len(_PDF_SIGNATURE) + 1)
        s = _stream(data)
        with pytest.raises(FileSizeValidationError):
            validate_upload(s, original_filename="big.pdf", max_bytes=_25_MiB)
        assert s.tell() == 0

    def test_stream_at_zero_after_filename_error(self) -> None:
        s = _stream(_minimal_pdf())
        with pytest.raises(FilenameValidationError):
            validate_upload(s, original_filename=None, max_bytes=_25_MiB)
        assert s.tell() == 0

    def test_stream_at_zero_after_content_error(self) -> None:
        s = _stream(b"Hello\x00World\n")
        with pytest.raises(ContentValidationError):
            validate_upload(s, original_filename="plain.txt", max_bytes=_25_MiB)
        assert s.tell() == 0

    def test_stream_at_zero_after_mime_error(self) -> None:
        # PDF bytes with .txt extension.
        s = _stream(_minimal_pdf())
        with pytest.raises(MimeTypeValidationError):
            validate_upload(s, original_filename="hidden.txt", max_bytes=_25_MiB)
        assert s.tell() == 0


# ---------------------------------------------------------------------------
# TestMIMESpoofing
# ---------------------------------------------------------------------------


class TestMIMESpoofing:
    """Files whose content does not match their extension must be rejected."""

    def test_pdf_bytes_with_docx_extension_raises(self) -> None:
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_pdf()),
                original_filename="disguised.docx",
                max_bytes=_25_MiB,
            )

    def test_docx_bytes_with_pdf_extension_raises(self) -> None:
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_docx()),
                original_filename="disguised.pdf",
                max_bytes=_25_MiB,
            )

    def test_ole2_bytes_with_txt_extension_raises(self) -> None:
        data = _OLE2_SIGNATURE + b"\x00" * 504
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(data),
                original_filename="disguised.txt",
                max_bytes=_25_MiB,
            )

    def test_exe_bytes_with_pdf_extension_raises(self) -> None:
        # MZ header (Windows PE executable).
        data = b"MZ" + b"\x00" * 510
        with pytest.raises((MimeTypeValidationError, ContentValidationError)):
            validate_upload(
                _stream(data),
                original_filename="malware.pdf",
                max_bytes=_25_MiB,
            )

    def test_png_bytes_with_pdf_extension_raises(self) -> None:
        # PNG magic bytes.
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        with pytest.raises((MimeTypeValidationError, ContentValidationError)):
            validate_upload(
                _stream(png),
                original_filename="image.pdf",
                max_bytes=_25_MiB,
            )

    def test_docx_bytes_with_txt_extension_raises(self) -> None:
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(_minimal_docx()),
                original_filename="hidden.txt",
                max_bytes=_25_MiB,
            )

    def test_ole2_bytes_with_pdf_extension_raises(self) -> None:
        """OLE2 (DOC) bytes with .pdf extension must be rejected."""
        data = _OLE2_SIGNATURE + b"\x00" * 504
        with pytest.raises(MimeTypeValidationError):
            validate_upload(
                _stream(data),
                original_filename="disguised.pdf",
                max_bytes=_25_MiB,
            )


# ---------------------------------------------------------------------------
# TestValidatedFileMetadataFields
# ---------------------------------------------------------------------------


class TestValidatedFileMetadataFields:
    """Verify every field of ValidatedFileMetadata for each format."""

    def test_pdf_metadata_fields(self) -> None:
        data = _minimal_pdf()
        result = validate_upload(
            _stream(data),
            original_filename="report.pdf",
            max_bytes=_25_MiB,
        )
        assert result.sanitized_filename == "report.pdf"
        assert result.mime_type == "application/pdf"
        assert result.extension == ".pdf"
        assert result.size_bytes == len(data)

    def test_txt_metadata_fields(self) -> None:
        data = _minimal_txt()
        result = validate_upload(
            _stream(data),
            original_filename="readme.txt",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/plain"
        assert result.extension == ".txt"
        assert result.size_bytes == len(data)

    def test_md_metadata_fields(self) -> None:
        data = _minimal_md()
        result = validate_upload(
            _stream(data),
            original_filename="readme.md",
            max_bytes=_25_MiB,
        )
        assert result.mime_type == "text/markdown"
        assert result.extension == ".md"

    def test_docx_metadata_fields(self) -> None:
        data = _minimal_docx()
        result = validate_upload(
            _stream(data),
            original_filename="doc.docx",
            max_bytes=_25_MiB,
        )
        assert result.extension == ".docx"
        assert result.size_bytes == len(data)

    def test_doc_metadata_fields(self) -> None:
        ole_mock = MagicMock()
        ole_mock.get_type.return_value = olefile.STGTY_STREAM

        data = _OLE2_SIGNATURE + b"\x00" * 504
        source = _stream(data)

        with patch(
            "app.services.document_validation.olefile.OleFileIO",
            return_value=ole_mock,
        ) as ole_factory:
            result = validate_upload(
                source,
                original_filename="legacy.doc",
                max_bytes=_25_MiB,
            )

        assert result.mime_type == "application/msword"
        assert result.extension == ".doc"
        assert result.size_bytes == len(data)

        ole_factory.assert_called_once_with(
            source,
            raise_defects=olefile.DEFECT_INCORRECT,
        )
        ole_mock.get_type.assert_called_once_with("WordDocument")
        ole_mock.close.assert_called_once()
