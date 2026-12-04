"""
test_extractor.py

Unit tests for TextExtractor in modules/extractor.py.
Validates extraction from synthetic TXT, DOCX, and PDF documents,
as well as error handling for unsupported formats and missing files.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch, MagicMock

import docx
import fitz
import pytest

from modules.extractor import TextExtractor


@pytest.fixture
def extractor() -> TextExtractor:
    """Provides a fresh TextExtractor instance."""
    return TextExtractor()


@pytest.mark.unit
def test_extract_txt_file(extractor: TextExtractor, tmp_path: Path) -> None:
    """Verifies text extraction from a UTF-8 text file."""
    txt_file = tmp_path / "sample.txt"
    sample_content = "Line 1: Senior Software Engineer\nLine 2: Python, AWS, Docker\nLine 3: 5+ years experience"
    txt_file.write_text(sample_content, encoding="utf-8")

    extracted = extractor.extract(txt_file)
    assert extracted == sample_content


@pytest.mark.unit
def test_extract_docx_file(extractor: TextExtractor, tmp_path: Path) -> None:
    """Verifies text extraction from a synthetic Word (.docx) document."""
    docx_file = tmp_path / "sample.docx"
    doc = docx.Document()
    doc.add_paragraph("Jane Doe — Curriculum Vitae")
    doc.add_paragraph("Summary: Experienced Solutions Architect.")
    doc.add_paragraph("")  # Empty paragraph should be ignored by TextExtractor
    doc.add_paragraph("Skills: Python, Kubernetes, PostgreSQL.")
    doc.save(str(docx_file))

    extracted = extractor.extract(docx_file)
    assert "Jane Doe — Curriculum Vitae" in extracted
    assert "Experienced Solutions Architect." in extracted
    assert "Skills: Python, Kubernetes, PostgreSQL." in extracted
    # Empty paragraph should have been filtered out
    lines = extracted.split("\n")
    assert len(lines) == 3


@pytest.mark.unit
def test_extract_pdf_file(extractor: TextExtractor, tmp_path: Path) -> None:
    """Verifies text extraction from a synthetic PDF document created with PyMuPDF."""
    pdf_file = tmp_path / "sample.pdf"
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "John Smith — Senior Data Engineer")
    page.insert_text((72, 100), "Expert in Spark, Airflow, and Cloud Data Warehousing.")
    pdf.save(str(pdf_file))
    pdf.close()

    extracted = extractor.extract(pdf_file)
    assert "John Smith" in extracted
    assert "Senior Data Engineer" in extracted
    assert "Airflow" in extracted


@pytest.mark.unit
def test_extract_image_file_mocked(extractor: TextExtractor, tmp_path: Path) -> None:
    """Verifies image extraction flow by mocking pytesseract and PIL.Image."""
    img_file = tmp_path / "sample.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\nfakeimagecontent")

    mock_text = "Scanned Resume Content: Alex Doe - 2026"
    with patch("PIL.Image.open") as mock_open, \
         patch("pytesseract.image_to_string", return_value=mock_text) as mock_ocr:
        mock_image_instance = MagicMock()
        mock_open.return_value = mock_image_instance

        extracted = extractor.extract(img_file)
        assert extracted == mock_text
        mock_open.assert_called_once_with(img_file)
        mock_ocr.assert_called_once_with(mock_image_instance)


@pytest.mark.unit
def test_extract_sample_fixtures(
    extractor: TextExtractor,
    sample_job_path: Path,
    sample_resume_path: Path,
) -> None:
    """Verifies extraction from the synthetic repository test fixtures."""
    job_text = extractor.extract(sample_job_path)
    assert "Senior Python Engineer" in job_text
    assert "Acme Tech Solutions" in job_text

    resume_text = extractor.extract(sample_resume_path)
    assert "Alex Mercer" in resume_text
    assert "alex.mercer@example.com" in resume_text


@pytest.mark.unit
def test_extract_unsupported_file_type_raises_value_error(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that an unsupported extension raises ValueError."""
    unsupported_file = tmp_path / "data.csv"
    unsupported_file.write_text("col1,col2\nval1,val2", encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported file type"):
        extractor.extract(unsupported_file)


@pytest.mark.unit
def test_extract_nonexistent_txt_file_raises_filenotfound(
    extractor: TextExtractor,
    tmp_path: Path,
) -> None:
    """Verifies that attempting to extract a missing file raises FileNotFoundError."""
    missing_file = tmp_path / "does_not_exist.txt"
    with pytest.raises(FileNotFoundError):
        extractor.extract(missing_file)
