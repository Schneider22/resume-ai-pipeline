"""Pruebas unitarias para DocumentIngestor."""

import hashlib
from pathlib import Path
import fitz
import pytest

from modules.ingestor import DocumentIngestor


class TestDocumentIngestor:
    """Pruebas del servicio de ingesta y preservación documental."""

    def test_ingest_txt_file(self, tmp_path: Path):
        """Ingesta exitosa de un archivo TXT sintético."""
        docs_dir = tmp_path / "documents"
        src_file = tmp_path / "perfil.txt"
        src_file.write_text("Ingeniero de Datos Senior", encoding="utf-8")

        ingestor = DocumentIngestor(storage_dir=docs_dir)
        source = ingestor.ingest(src_file, document_type="resume")

        assert source.filename == "perfil.txt"
        assert source.document_type == "resume"
        assert source.mime_type == "text/plain"
        assert source.file_hash_sha256 == hashlib.sha256(b"Ingeniero de Datos Senior").hexdigest()
        assert (docs_dir / "perfil.txt").is_file()

    def test_ingest_pdf_with_page_count(self, tmp_path: Path):
        """Ingesta de PDF sintético detectando el número exacto de páginas."""
        docs_dir = tmp_path / "documents"
        pdf_file = tmp_path / "curriculum.pdf"

        doc = fitz.open()
        doc.new_page()
        doc.new_page()
        doc.save(pdf_file)
        doc.close()

        ingestor = DocumentIngestor(storage_dir=docs_dir)
        source = ingestor.ingest(pdf_file, document_type="resume")

        assert source.filename == "curriculum.pdf"
        assert source.page_count == 2
        assert source.mime_type == "application/pdf"
        assert (docs_dir / "curriculum.pdf").is_file()

    def test_ingest_nonexistent_file_raises_filenotfound(self, tmp_path: Path):
        """Intentar ingresar un archivo que no existe levanta FileNotFoundError."""
        ingestor = DocumentIngestor(storage_dir=tmp_path / "docs")
        with pytest.raises(FileNotFoundError):
            ingestor.ingest(tmp_path / "fantasma.pdf")

    def test_ingest_unsupported_format_raises_value_error(self, tmp_path: Path):
        """Intentar ingresar una extensión no soportada levanta ValueError."""
        bad_file = tmp_path / "archivo.exe"
        bad_file.write_bytes(b"\x00\x01\x02")

        ingestor = DocumentIngestor(storage_dir=tmp_path / "docs")
        with pytest.raises(ValueError) as exc:
            ingestor.ingest(bad_file)
        assert "unsupported" in str(exc.value).lower()

    def test_avoid_silent_overwrite_on_name_collision(self, tmp_path: Path):
        """Si se ingresa un archivo con mismo nombre pero distinto hash, no lo sobrescribe silenciosamente."""
        docs_dir = tmp_path / "documents"
        ingestor = DocumentIngestor(storage_dir=docs_dir)

        # Primer archivo cv.txt
        f1 = tmp_path / "dir1" / "cv.txt"
        f1.parent.mkdir()
        f1.write_text("Version Uno", encoding="utf-8")
        s1 = ingestor.ingest(f1)
        assert s1.filename == "cv.txt"

        # Segundo archivo cv.txt con contenido diferente
        f2 = tmp_path / "dir2" / "cv.txt"
        f2.parent.mkdir()
        f2.write_text("Version Dos Distinta", encoding="utf-8")
        s2 = ingestor.ingest(f2)

        # Debe generar un nombre no colisionante para no sobrescribir el primero
        assert s2.filename != "cv.txt"
        assert "cv_" in s2.filename
        assert (docs_dir / "cv.txt").read_text(encoding="utf-8") == "Version Uno"
        assert (docs_dir / s2.filename).read_text(encoding="utf-8") == "Version Dos Distinta"
