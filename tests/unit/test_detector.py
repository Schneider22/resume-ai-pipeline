"""
test_detector.py

Unit tests for FileDetector in modules/detector.py.
Validates file extension detection, case insensitivity, and unsupported format handling.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from modules.detector import FileDetector


@pytest.mark.unit
def test_detect_text_file() -> None:
    """Verifies that .txt extension is detected as TEXT."""
    assert FileDetector.detect(Path("job.txt")) == "TEXT"
    assert FileDetector.detect(Path("path/to/nested/offer.txt")) == "TEXT"


@pytest.mark.unit
def test_detect_pdf_file() -> None:
    """Verifies that .pdf extension is detected as PDF."""
    assert FileDetector.detect(Path("resume.pdf")) == "PDF"
    assert FileDetector.detect(Path("/absolute/path/candidate.pdf")) == "PDF"


@pytest.mark.unit
def test_detect_docx_file() -> None:
    """Verifies that .docx extension is detected as DOCX."""
    assert FileDetector.detect(Path("cv.docx")) == "DOCX"


@pytest.mark.unit
def test_detect_image_files() -> None:
    """Verifies that image extensions (.png, .jpg, .jpeg) are detected as IMAGE."""
    assert FileDetector.detect(Path("scan.png")) == "IMAGE"
    assert FileDetector.detect(Path("photo.jpg")) == "IMAGE"
    assert FileDetector.detect(Path("document.jpeg")) == "IMAGE"


@pytest.mark.unit
@pytest.mark.parametrize(
    "filename, expected_type",
    [
        ("JOB.TXT", "TEXT"),
        ("RESUME.PDF", "PDF"),
        ("CV.Docx", "DOCX"),
        ("Scan.PNG", "IMAGE"),
        ("Photo.JPG", "IMAGE"),
        ("Doc.JPEG", "IMAGE"),
    ],
)
def test_detect_case_insensitivity(filename: str, expected_type: str) -> None:
    """Verifies that extension detection is strictly case-insensitive."""
    assert FileDetector.detect(Path(filename)) == expected_type


@pytest.mark.unit
@pytest.mark.parametrize(
    "filename",
    [
        "data.csv",
        "data.json",
        "document.html",
        "script.py",
        "archive.zip",
        "binary.exe",
        "notes.md",
    ],
)
def test_detect_unsupported_extensions_raise_value_error(filename: str) -> None:
    """Verifies that unsupported extensions raise a descriptive ValueError."""
    with pytest.raises(ValueError, match="Unsupported file type"):
        FileDetector.detect(Path(filename))


@pytest.mark.unit
def test_detect_file_without_extension_raises_value_error() -> None:
    """Verifies that a file without extension raises ValueError."""
    with pytest.raises(ValueError, match="Unsupported file type"):
        FileDetector.detect(Path("Makefile"))


@pytest.mark.unit
def test_supported_types_mapping() -> None:
    """Verifies that SUPPORTED_TYPES contains all expected extensions."""
    expected_extensions = {".txt", ".pdf", ".docx", ".png", ".jpg", ".jpeg"}
    assert set(FileDetector.SUPPORTED_TYPES.keys()) == expected_extensions
