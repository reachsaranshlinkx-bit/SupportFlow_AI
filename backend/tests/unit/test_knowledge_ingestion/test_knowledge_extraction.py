"""Unit tests for document extraction, text normalization, and SHA-256 hashing."""

from __future__ import annotations

import zipfile
from io import BytesIO

import docx
import pytest
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from app.services.knowledge_extraction import (
    EmptyExtractedTextError,
    EncryptedDocumentError,
    ExtractedTextLimitExceededError,
    MalformedDocumentError,
    UnsupportedDocumentFormatError,
    extract_document_text,
    hash_normalized_text,
    normalize_extracted_text,
)

pytestmark = pytest.mark.unit

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_pdf_bytes(text: str, *, encrypt_password: str | None = None) -> bytes:
    """Generate a minimal synthetic PDF with Helvetica text using pypdf."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    resources = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    page[NameObject("/Resources")] = resources

    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content_stream = DecodedStreamObject()
    content_stream.set_data(
        f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    )
    page[NameObject("/Contents")] = writer._add_object(content_stream)
    page[NameObject("/MediaBox")] = page.get("/MediaBox") or [
        NumberObject(0),
        NumberObject(0),
        NumberObject(612),
        NumberObject(792),
    ]

    if encrypt_password is not None:
        writer.encrypt(encrypt_password)

    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_docx_bytes(
    paragraphs: list[str],
    *,
    tables: list[list[list[str]]] | None = None,
) -> bytes:
    doc = docx.Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    for table_rows in tables or []:
        if not table_rows:
            continue
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, cell_val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = cell_val
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


class _ShortReadStream:
    """Seekable binary stream that intentionally returns small 1-2 byte reads."""

    def __init__(self, data: bytes, *, max_read: int = 2) -> None:
        self._data = data
        self._pos = 0
        self._max_read = max_read

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            self._pos = offset
        elif whence == 1:
            self._pos += offset
        elif whence == 2:
            self._pos = len(self._data) + offset
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if self._pos >= len(self._data):
            return b""
        limit = self._max_read if size < 0 else min(size, self._max_read)
        chunk = self._data[self._pos : self._pos + limit]
        self._pos += len(chunk)
        return chunk


class TestTextNormalizationAndHashing:
    def test_unicode_nfc_and_line_endings_and_nul_and_whitespace(self) -> None:
        # 'e\u0301' (NFD) should normalize to '\u00e9' (NFC)
        raw = "  Cafe\u0301\x00   menu\r\n\r\n\r\nLine\t\ttwo\rLine   three  "
        normalized = normalize_extracted_text(raw)
        assert normalized == "Caf\u00e9 menu\n\nLine two\nLine three"

    def test_markdown_fenced_code_indented_code_and_nested_lists_preserved(
        self,
    ) -> None:
        raw = (
            "Intro   prose\r\n\r\n"
            "- Top item\r\n"
            "  - Nested item   one\r\n"
            "    - Deep   item\r\n\r\n"
            "```python\r\n"
            "def greet():\r\n"
            "    return   'hi'\r\n"
            "```\r\n\r\n"
            "    indented_code =   1\r\n"
        )
        normalized = normalize_extracted_text(raw)
        assert "Intro prose" in normalized
        assert "  - Nested item one" in normalized
        assert "    - Deep item" in normalized
        assert "```python\ndef greet():\n    return   'hi'\n```" in normalized
        assert "    indented_code =   1" in normalized

    def test_fenced_and_indented_code_whitespace_at_document_edges(self) -> None:
        # Document starts with indented code and ends with fenced code with trailing spaces.
        raw = (
            "    leading_code = 1  \r\n"
            "\r\n"
            "    second_line = 2\r\n"
            "\r\n"
            "Ordinary   prose   here\r\n"
            "\r\n"
            "- Top   item\r\n"
            "  - Nested   item\r\n"
            "\r\n"
            "```python\r\n"
            "  indented_inside = True  \r\n"
            "trailing_spaces = 'keep'   \r\n"
            "```"
        )
        expected = (
            "    leading_code = 1  \n"
            "\n"
            "    second_line = 2\n"
            "\n"
            "Ordinary prose here\n"
            "\n"
            "- Top item\n"
            "  - Nested item\n"
            "\n"
            "```python\n"
            "  indented_inside = True  \n"
            "trailing_spaces = 'keep'   \n"
            "```"
        )
        assert normalize_extracted_text(raw) == expected

    def test_deterministic_normalization_and_sha256(self) -> None:
        a = normalize_extracted_text("Hello\r\n\r\nWorld   !")
        b = normalize_extracted_text("Hello\n\nWorld !")
        assert a == b
        assert hash_normalized_text(a) == hash_normalized_text(b)
        assert len(hash_normalized_text(a)) == 64


class TestDocumentExtraction:
    def test_extract_valid_pdf(self) -> None:
        pdf_bytes = _make_pdf_bytes("SupportFlow Return Policy")
        result = extract_document_text(
            BytesIO(pdf_bytes),
            mime_type="application/pdf",
        )
        assert "SupportFlow Return Policy" in result.normalized_text
        assert result.page_count == 1
        assert len(result.sha256) == 64

    def test_extract_valid_docx_with_paragraphs_and_tables(self) -> None:
        docx_bytes = _make_docx_bytes(
            ["Returns Overview", "Items can be returned within 30 days."],
            tables=[[["Tier", "Window"], ["VIP", "60 days"]]],
        )
        result = extract_document_text(
            BytesIO(docx_bytes),
            mime_type=DOCX_MIME,
        )
        assert "Returns Overview" in result.normalized_text
        assert "Items can be returned within 30 days." in result.normalized_text
        assert "Tier | Window" in result.normalized_text
        assert "VIP | 60 days" in result.normalized_text

    def test_extract_valid_txt_and_markdown(self) -> None:
        txt = extract_document_text(
            BytesIO(b"Plain text   content\r\nSecond line"),
            mime_type="text/plain",
        )
        assert txt.normalized_text == "Plain text content\nSecond line"

        md = extract_document_text(
            BytesIO(b"# Heading\n\n- Bullet item\n"),
            mime_type="text/markdown",
        )
        assert md.normalized_text == "# Heading\n\n- Bullet item"

    def test_empty_document_raises_permanent_error(self) -> None:
        with pytest.raises(EmptyExtractedTextError) as exc_info:
            extract_document_text(BytesIO(b"   \r\n\t  "), mime_type="text/plain")
        assert exc_info.value.error_code == "EmptyExtractedText"

    def test_malformed_pdf_raises_permanent_error(self) -> None:
        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(
                BytesIO(b"%PDF-1.4\ncorrupt-payload-without-xref"),
                mime_type="application/pdf",
            )
        assert exc_info.value.error_code == "MalformedPdf"

    def test_encrypted_pdf_raises_permanent_error(self) -> None:
        pdf_bytes = _make_pdf_bytes("Secret", encrypt_password="secret-password")
        with pytest.raises(EncryptedDocumentError) as exc_info:
            extract_document_text(
                BytesIO(pdf_bytes),
                mime_type="application/pdf",
            )
        assert exc_info.value.error_code == "EncryptedPdf"

    def test_malformed_docx_raises_permanent_error(self) -> None:
        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(
                BytesIO(b"not-a-zip-archive"),
                mime_type=DOCX_MIME,
            )
        assert exc_info.value.error_code == "MalformedDocx"

    def test_docx_archive_entry_limit_enforced(self) -> None:
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<document/>")
            for i in range(1005):
                zf.writestr(f"extra/{i}.txt", "x")

        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(BytesIO(buf.getvalue()), mime_type=DOCX_MIME)
        assert exc_info.value.error_code == "DocxArchiveLimitExceeded"

    def test_legacy_doc_raises_unsupported_legacy_doc_error(self) -> None:
        with pytest.raises(UnsupportedDocumentFormatError) as exc_info:
            extract_document_text(
                BytesIO(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
                mime_type="application/msword",
            )
        assert exc_info.value.error_code == "UnsupportedLegacyDocFormat"

    def test_extracted_text_exceeding_max_chars_raises(self) -> None:
        with pytest.raises(ExtractedTextLimitExceededError) as exc_info:
            extract_document_text(
                BytesIO(b"A" * 100),
                mime_type="text/plain",
                max_extracted_chars=50,
            )
        assert exc_info.value.error_code == "ExtractedTextLimitExceeded"

    def test_short_reads_split_across_multibyte_hindi_characters(self) -> None:
        hindi_text = "सपोर्टफ़्लो सहायता नीति"
        stream = _ShortReadStream(hindi_text.encode("utf-8"), max_read=2)
        result = extract_document_text(
            stream,  # type: ignore[arg-type]
            mime_type="text/plain",
        )
        assert result.normalized_text == hindi_text

    def test_invalid_utf8_input_raises_malformed_document_error(self) -> None:
        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(
                BytesIO(b"valid prefix \xff\xfe invalid utf8"),
                mime_type="text/plain",
            )
        assert exc_info.value.error_code == "InvalidTextEncoding"

    def test_docx_compression_ratio_limit_enforced(self) -> None:
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<document/>")
            # Highly compressible payload (> 100:1 ratio)
            zf.writestr("word/huge.txt", "A" * 200_000)

        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(BytesIO(buf.getvalue()), mime_type=DOCX_MIME)
        assert exc_info.value.error_code == "DocxArchiveLimitExceeded"

    def test_docx_total_decompressed_size_limit_enforced(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import app.services.knowledge_extraction as extraction_mod

        monkeypatch.setattr(extraction_mod, "_DOCX_MAX_DECOMPRESSED_BYTES", 500)
        docx_bytes = _make_docx_bytes(["A" * 600])
        with pytest.raises(MalformedDocumentError) as exc_info:
            extract_document_text(BytesIO(docx_bytes), mime_type=DOCX_MIME)
        assert exc_info.value.error_code == "DocxArchiveLimitExceeded"

    def test_docx_and_pdf_exact_character_limit_boundaries(self) -> None:
        docx_bytes = _make_docx_bytes(["Alpha", "Beta"])
        baseline_docx = extract_document_text(
            BytesIO(docx_bytes),
            mime_type=DOCX_MIME,
        )
        exact_len = baseline_docx.char_count
        # Exact limit succeeds; one char below raises.
        ok_docx = extract_document_text(
            BytesIO(docx_bytes),
            mime_type=DOCX_MIME,
            max_extracted_chars=exact_len,
        )
        assert ok_docx.char_count == exact_len

        with pytest.raises(ExtractedTextLimitExceededError):
            extract_document_text(
                BytesIO(docx_bytes),
                mime_type=DOCX_MIME,
                max_extracted_chars=exact_len - 1,
            )

        pdf_bytes = _make_pdf_bytes("ExactLimitTest")
        baseline_pdf = extract_document_text(
            BytesIO(pdf_bytes),
            mime_type="application/pdf",
        )
        ok_pdf = extract_document_text(
            BytesIO(pdf_bytes),
            mime_type="application/pdf",
            max_extracted_chars=baseline_pdf.char_count,
        )
        assert ok_pdf.char_count == baseline_pdf.char_count

        with pytest.raises(ExtractedTextLimitExceededError):
            extract_document_text(
                BytesIO(pdf_bytes),
                mime_type="application/pdf",
                max_extracted_chars=baseline_pdf.char_count - 1,
            )
