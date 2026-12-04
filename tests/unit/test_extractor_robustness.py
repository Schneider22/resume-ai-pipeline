"""
test_extractor_robustness.py

Unit tests for TextExtractor robustness enhancements (Stage 2.1):
1. DOCX: Extraction of paragraphs and tables (document.tables), row/cell preservation,
   merged cells deduplication, and nested tables.
2. PDF: Existence check before opening, standard builtins.FileNotFoundError for missing files,
   scanned page detection without vector text, controlled OCR fallback via pytesseract,
   safe handling when Tesseract is not available, and OCR failure resilience.
All tests use temporary directories and mocked OCR to guarantee determinism.
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import patch, MagicMock

import docx
import fitz
from PIL import Image
import pytest
import pytesseract

from modules.extractor import TextExtractor


@pytest.fixture
def extractor() -> TextExtractor:
    """Provides a fresh TextExtractor instance."""
    return TextExtractor()


# ==============================================================================
# DOCX Robustness Tests (Paragraphs + Tables)
# ==============================================================================


@pytest.mark.unit
def test_extract_docx_with_single_and_multiple_tables(
    extractor: TextExtractor,
    sample_docx_tables_path: Path,
) -> None:
    """Verifies that TextExtractor extracts paragraphs and tables in document order."""
    extracted = extractor.extract(sample_docx_tables_path)

    # Paragraph assertions
    assert "Curriculum Vitae" in extracted
    assert "Work History:" in extracted
    assert "Competencies Matrix:" in extracted
    assert "Education & Honors:" in extracted

    # Table 1 content assertions (headers and cell values separated by ' | ')
    assert "Role | Company | Years" in extracted
    assert "Senior Data Engineer | Acme Corp | 2021-Present" in extracted
    assert "Backend Developer | Globex Inc | 2018-2020" in extracted

    # Table 2 content assertions
    assert "Core Technologies" in extracted
    assert "Python | FastAPI, Docker" in extracted


@pytest.mark.unit
def test_extract_docx_with_merged_cells_deduplication(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that horizontally merged cells do not duplicate their content across the row."""
    doc = docx.Document()
    table = doc.add_table(rows=2, cols=3)

    # Merge row 0 cells (0 to 2) into one single wide header
    cell_start = table.cell(0, 0)
    cell_end = table.cell(0, 2)
    cell_start.merge(cell_end)
    cell_start.text = "Unified Wide Header"

    # Row 1 with normal distinct cells
    table.cell(1, 0).text = "Column 1"
    table.cell(1, 1).text = "Column 2"
    table.cell(1, 2).text = "Column 3"

    target_file = tmp_path / "merged_cells.docx"
    doc.save(str(target_file))

    extracted = extractor.extract(target_file)
    lines = [line.strip() for line in extracted.split("\n") if line.strip()]

    # Line 0 must contain "Unified Wide Header" exactly once
    assert lines[0] == "Unified Wide Header"
    assert lines[1] == "Column 1 | Column 2 | Column 3"


@pytest.mark.unit
def test_extract_docx_with_nested_tables(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies extraction of content from nested tables inside a cell."""
    doc = docx.Document()
    table = doc.add_table(rows=1, cols=1)
    outer_cell = table.cell(0, 0)
    outer_cell.text = "Outer Project Scope"

    # Add nested table inside outer cell
    nested_table = outer_cell.add_table(rows=1, cols=2)
    nested_table.cell(0, 0).text = "Subproject A"
    nested_table.cell(0, 1).text = "Status: Completed"

    target_file = tmp_path / "nested_tables.docx"
    doc.save(str(target_file))

    extracted = extractor.extract(target_file)
    assert "Outer Project Scope" in extracted
    assert "Subproject A" in extracted
    assert "Status: Completed" in extracted


# ==============================================================================
# PDF Robustness Tests (Standard Exceptions + OCR Fallback)
# ==============================================================================


@pytest.mark.unit
def test_extract_nonexistent_pdf_raises_standard_filenotfound(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """
    Verifies that a nonexistent PDF path raises standard Python builtins.FileNotFoundError
    rather than pymupdf.FileNotFoundError (RuntimeError subclass).
    """
    missing_pdf = tmp_path / "nonexistent_document.pdf"

    with pytest.raises(FileNotFoundError) as exc_info:
        extractor.extract(missing_pdf)

    # Must be an exact instance/subclass of built-in FileNotFoundError
    assert isinstance(exc_info.value, FileNotFoundError)
    assert not issubclass(fitz.FileNotFoundError, FileNotFoundError)


@pytest.mark.unit
def test_extract_nonexistent_docx_raises_standard_filenotfound(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that a nonexistent DOCX raises builtins.FileNotFoundError."""
    missing_docx = tmp_path / "missing.docx"
    with pytest.raises(FileNotFoundError):
        extractor.extract(missing_docx)


@pytest.mark.unit
def test_extract_nonexistent_image_raises_standard_filenotfound(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that a nonexistent image raises builtins.FileNotFoundError."""
    missing_img = tmp_path / "missing.png"
    with pytest.raises(FileNotFoundError):
        extractor.extract(missing_img)


@pytest.mark.unit
def test_extract_pdf_vector_text_only_does_not_invoke_ocr(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that PDFs with vector text are extracted directly without invoking OCR."""
    pdf_path = tmp_path / "vector_text.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Pure Vector Text - Senior Software Architect")
    doc.save(str(pdf_path))
    doc.close()

    with patch("pytesseract.image_to_string") as mock_ocr:
        extracted = extractor.extract(pdf_path)

        assert "Pure Vector Text - Senior Software Architect" in extracted
        mock_ocr.assert_not_called()


@pytest.mark.unit
def test_extract_pdf_scanned_page_applies_ocr_fallback(
    extractor: TextExtractor,
    sample_scanned_pdf_path: Path,
) -> None:
    """
    Verifies that a scanned PDF page with no vector text automatically triggers
    the OCR fallback and incorporates transcribed text.
    """
    mock_ocr_text = "Scanned Diploma: Bachelor of Computer Science - 2024"

    with patch("pytesseract.image_to_string", return_value=mock_ocr_text) as mock_ocr:
        extracted = extractor.extract(sample_scanned_pdf_path)

        assert mock_ocr_text in extracted
        mock_ocr.assert_called_once()


@pytest.mark.unit
def test_extract_pdf_scanned_page_when_tesseract_unavailable(
    extractor: TextExtractor,
    sample_scanned_pdf_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Verifies that when Tesseract is not installed or not in PATH,
    TextExtractor logs a clear warning and inserts a warning marker without raising an unhandled exception.
    """
    with patch("pytesseract.image_to_string", side_effect=pytesseract.TesseractNotFoundError()):
        extracted = extractor.extract(sample_scanned_pdf_path)

        # Warning marker in extracted text to indicate incomplete extraction
        assert "[WARNING: Scanned page requires OCR but Tesseract is not available]" in extracted
        # Logged warning
        assert "Tesseract OCR is not installed or available in PATH" in caplog.text


@pytest.mark.unit
def test_extract_pdf_scanned_page_empty_ocr_result(
    extractor: TextExtractor,
    sample_scanned_pdf_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verifies handling when OCR recognizes no text on a blank or low-contrast image."""
    with patch("pytesseract.image_to_string", return_value="   "):
        extracted = extractor.extract(sample_scanned_pdf_path)

        assert "[WARNING: Page contains image with no recognizable text]" in extracted
        assert "OCR recognized no text on page" in caplog.text


@pytest.mark.unit
def test_extract_pdf_scanned_page_when_ocr_fails_with_generic_error(
    extractor: TextExtractor,
    sample_scanned_pdf_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verifies handling when OCR engine raises an unexpected error."""
    with patch("pytesseract.image_to_string", side_effect=RuntimeError("Internal OCR Engine Crash")):
        extracted = extractor.extract(sample_scanned_pdf_path)

        assert "[WARNING: OCR processing failed for page]" in extracted
        assert "OCR processing failed for page" in caplog.text


@pytest.mark.unit
def test_extract_image_file_when_tesseract_unavailable(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that attempting to extract a standalone image raises RuntimeError when Tesseract is missing."""
    img_path = tmp_path / "photo.jpg"
    img_path.write_bytes(b"\xff\xd8\xfffakejpeg")

    with patch("PIL.Image.open"), \
         patch("pytesseract.image_to_string", side_effect=pytesseract.TesseractNotFoundError()):
        with pytest.raises(RuntimeError, match="Tesseract OCR is not installed or available in PATH"):
            extractor.extract(img_path)
