"""Servicio de ingesta y preservación segura de documentos para el Expediente Profesional Maestro."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import shutil
from typing import Any, Optional

import fitz

from modules.detector import FileDetector
from modules.models.traceability import DocumentSource


class DocumentIngestor:
    """Ingesta, valida, calcula hashes criptográficos y preserva documentos originales."""

    MIME_TYPES = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    def __init__(self, storage_dir: Optional[Path | str] = None) -> None:
        self.storage_dir = Path(storage_dir) if storage_dir else Path("data/documents")
        self.logger = logging.getLogger("ResumeAI")

    def ingest(
        self,
        file_path: Path | str,
        document_type: str = "resume",
        document_id: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> DocumentSource:
        """Valida y copia un documento a la carpeta de preservación, generando un DocumentSource inmutable."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"El documento a ingresar no existe en disco: '{path.resolve()}'")

        # 1. Identificar formato y validar extensión soportada
        file_type = FileDetector.detect(path)

        # 2. Calcular hash criptográfico SHA-256 del contenido binario
        content_bytes = path.read_bytes()
        file_hash = hashlib.sha256(content_bytes).hexdigest()

        # 3. Detectar conteo de páginas si es PDF
        page_count = None
        if path.suffix.lower() == ".pdf":
            try:
                with fitz.open(path) as doc:
                    page_count = len(doc)
            except Exception as e:
                self.logger.warning("No se pudo determinar el número de páginas de '%s': %s", path.name, e)
                page_count = None

        doc_id = document_id or f"doc_{file_hash[:10]}"
        mime = self.MIME_TYPES.get(path.suffix.lower(), "application/octet-stream")

        # 4. Preservar el documento original evitando sobrescrituras silenciosas
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        dest_path = self.storage_dir / path.name

        if dest_path.exists():
            existing_hash = hashlib.sha256(dest_path.read_bytes()).hexdigest()
            if existing_hash != file_hash:
                # Si existe un archivo con el mismo nombre pero diferente contenido,
                # se genera un nombre no colisionante con el hash para evitar sobrescritura silenciosa
                stem = path.stem
                suffix = path.suffix
                dest_path = self.storage_dir / f"{stem}_{file_hash[:8]}{suffix}"
                if not dest_path.exists():
                    shutil.copy2(path, dest_path)
        else:
            shutil.copy2(path, dest_path)

        meta = dict(metadata or {})
        meta.update({
            "original_filename": path.name,
            "detected_file_type": file_type,
            "stored_path": str(dest_path),
            "file_size_bytes": len(content_bytes),
        })

        return DocumentSource(
            document_id=doc_id,
            filename=dest_path.name,
            file_hash_sha256=file_hash,
            mime_type=mime,
            document_type=document_type,
            page_count=page_count,
            metadata=meta,
        )
