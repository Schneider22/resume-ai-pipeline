"""
extractor.py

Extracts text from supported file types (TXT, PDF, DOCX, and images).
Supports table extraction in DOCX and controlled OCR fallback in PDFs.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

import fitz
import pytesseract
from PIL import Image
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from modules.detector import FileDetector


class TextExtractor:
    """
    Extracts text from TXT, PDF, DOCX and image files.
    """

    def __init__(self) -> None:
        self.logger = logging.getLogger("ResumeAI")

    def extract(self, file_path: Path | str) -> str:
        """
        Extract text from a file.

        Parameters
        ----------
        file_path : Path | str
            Path to the document to be processed.

        Returns
        -------
        str
            Extracted text content.

        Raises
        ------
        FileNotFoundError
            If the target file does not exist on disk.
        ValueError
            If the file extension is not supported.
        """
        path = Path(file_path)

        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        file_type = FileDetector.detect(path)

        if file_type == "TEXT":
            return self._extract_txt(path)

        if file_type == "PDF":
            return self._extract_pdf(path)

        if file_type == "DOCX":
            return self._extract_docx(path)

        if file_type == "IMAGE":
            return self._extract_image(path)

        raise ValueError(f"Unsupported file type: {file_type}")

    # --------------------------------------------------

    def _extract_txt(self, file_path: Path) -> str:
        return file_path.read_text(encoding="utf-8")

    # --------------------------------------------------

    def _extract_pdf(self, file_path: Path) -> str:
        text_pages: list[str] = []
        pdf = fitz.open(file_path)

        try:
            for page_idx, page in enumerate(pdf):
                page_num = page_idx + 1
                page_text = page.get_text()

                if page_text and page_text.strip():
                    text_pages.append(page_text.strip())
                else:
                    self.logger.info(
                        "Page %d of '%s' contains no extractable vector text. Attempting OCR fallback...",
                        page_num,
                        file_path.name,
                    )
                    ocr_text = self._ocr_pdf_page(page, file_path, page_num)
                    if ocr_text:
                        text_pages.append(ocr_text)
        finally:
            pdf.close()

        return "\n".join(text_pages)

    # --------------------------------------------------

    def _ocr_pdf_page(self, page: Any, file_path: Path, page_num: int) -> str:
        """
        Extracts text from a single PDF page using OCR.
        """
        try:
            pix = page.get_pixmap()
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            ocr_text = pytesseract.image_to_string(img).strip()

            if not ocr_text:
                self.logger.warning(
                    "OCR recognized no text on page %d of '%s'. Page may be blank or low-contrast.",
                    page_num,
                    file_path.name,
                )
                return "[WARNING: Page contains image with no recognizable text]"

            return ocr_text

        except (pytesseract.TesseractNotFoundError, OSError) as ex:
            self.logger.warning(
                "Tesseract OCR is not installed or available in PATH. "
                "Page %d of '%s' could not be transcribed via OCR. Extraction is incomplete.",
                page_num,
                file_path.name,
            )
            return "[WARNING: Scanned page requires OCR but Tesseract is not available]"

        except Exception as ex:
            self.logger.warning(
                "OCR processing failed for page %d of '%s': %s",
                page_num,
                file_path.name,
                str(ex),
            )
            return "[WARNING: OCR processing failed for page]"

    # --------------------------------------------------

    def _extract_docx(self, file_path: Path) -> str:
        document = Document(file_path)
        content_parts: list[str] = []

        # Iterate through root body elements in visual document order
        for child in document.element.body:
            if child.tag.endswith("p"):
                p = Paragraph(child, document)
                text = p.text.strip()
                if text:
                    content_parts.append(text)
            elif child.tag.endswith("tbl"):
                tbl = Table(child, document)
                tbl_text = self._extract_table_text(tbl)
                if tbl_text:
                    content_parts.append(tbl_text)

        return "\n".join(content_parts)

    def _extract_table_text(self, table: Table) -> str:
        """
        Extracts structured text from a docx Table, handling merged cells and nested tables.
        """
        table_rows: list[str] = []

        for row in table.rows:
            seen_cells: set[int] = set()
            row_cells: list[str] = []

            for cell in row.cells:
                # Deduplicate merged cells that share the same underlying XML element
                cell_xml_id = id(cell._tc)
                if cell_xml_id not in seen_cells:
                    seen_cells.add(cell_xml_id)

                    cell_text = cell.text.strip()
                    if cell_text:
                        row_cells.append(cell_text)

                    # Extract nested tables if any
                    for nested_tbl in cell.tables:
                        nested_text = self._extract_table_text(nested_tbl)
                        if nested_text:
                            row_cells.append(nested_text)

            if row_cells:
                table_rows.append(" | ".join(row_cells))

        return "\n".join(table_rows)

    # --------------------------------------------------

    def _extract_image(self, file_path: Path) -> str:
        image = Image.open(file_path)
        try:
            return pytesseract.image_to_string(image).strip()
        except (pytesseract.TesseractNotFoundError, OSError) as ex:
            self.logger.warning(
                "Tesseract OCR is not available in PATH. Image '%s' could not be processed.",
                file_path.name,
            )
            raise RuntimeError(
                f"Tesseract OCR is not installed or available in PATH to process image: {file_path.name}"
            ) from ex
