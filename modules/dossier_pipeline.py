"""Flujo integrado (Pipeline E2E) del Expediente Profesional Maestro.

Conecta de extremo a extremo:
- Ingesta y preservación documental (DocumentIngestor).
- Extracción de texto y tablas (TextExtractor).
- Detección determinística de candidatos (CandidateExtractor).
- Conciliación no destructiva de observaciones (DossierReconciler).
- Auditoría y revisión humana HITL (HumanReviewService).
- Persistencia, snapshots y versionamiento semántico (MasterDossierRepository).
- Adaptador de consultas y trazabilidad (DossierQueryAdapter).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from modules.candidate_extractor import CandidateExtractor
from modules.dossier_repository import MasterDossierRepository
from modules.extractor import TextExtractor
from modules.ingestor import DocumentIngestor
from modules.models.dossier import MasterDossier
from modules.models.reconciliation import ReconciliationReport
from modules.models.traceability import DocumentSource
from modules.query_adapter import DossierQueryAdapter
from modules.reconciler import DossierReconciler
from modules.review_service import HumanReviewService, ReviewDecision


class MasterDossierPipeline:
    """Orquestador integral del ciclo de vida del Expediente Profesional Maestro."""

    def __init__(
        self,
        repository: Optional[MasterDossierRepository] = None,
        ingestor: Optional[DocumentIngestor] = None,
        extractor: Optional[TextExtractor] = None,
        candidate_extractor: Optional[CandidateExtractor] = None,
        reconciler: Optional[DossierReconciler] = None,
        review_service: Optional[HumanReviewService] = None,
    ) -> None:
        self.repository = repository or MasterDossierRepository()
        self.ingestor = ingestor or DocumentIngestor(storage_dir=self.repository.documents_dir)
        self.extractor = extractor or TextExtractor()
        self.candidate_extractor = candidate_extractor or CandidateExtractor()
        self.reconciler = reconciler or DossierReconciler()
        self.review_service = review_service or HumanReviewService()
        self.logger = logging.getLogger("ResumeAI")

    def ingest_and_process_document(
        self,
        dossier: MasterDossier,
        file_path: Union[Path, str],
        document_type: str = "resume",
        document_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[DocumentSource, Dict[str, Any]]:
        """Ejecuta las etapas A, B y C del flujo: ingesta, extracción y registro de candidatos.
        
        Todos los hechos extraídos se incorporan al dossier en estado 'pending_confirmation'.
        """
        path = Path(file_path)

        # A. Ingesta y preservación física del documento
        source = self.ingestor.ingest(
            file_path=path,
            document_type=document_type,
            document_id=document_id,
            metadata=metadata,
        )

        # Registrar la fuente documental en el dossier (si no estaba ya registrada)
        if not dossier.get_source(source.document_id):
            dossier.add_source(source)

        # B. Extracción de texto y estructura (DOCX / PDF)
        raw_text = self.extractor.extract(path)

        # C. Identificación de hechos candidatos con evidencia y estado pending_confirmation
        candidates = self.candidate_extractor.extract_candidates(raw_text, source)
        self.candidate_extractor.add_candidates_to_dossier(dossier, candidates)

        return source, candidates

    def run_reconciliation(self, dossier: MasterDossier) -> ReconciliationReport:
        """Etapa D: Ejecuta la conciliación de observaciones de forma estrictamente read-only."""
        return self.reconciler.reconcile(dossier)

    def review_candidate(
        self,
        dossier: MasterDossier,
        entity_type: str,
        entity_id: str,
        action: str,
        reviewer: str,
        notes: Optional[str] = None,
        verify_with_evidence: bool = True,
    ) -> ReviewDecision:
        """Etapa E: Aplica una decisión humana (accept, reject, request_changes) sobre un candidato."""
        act = action.lower().strip()
        if act == "accept":
            return self.review_service.accept_candidate(
                dossier=dossier,
                entity_type=entity_type,
                entity_id=entity_id,
                reviewer=reviewer,
                notes=notes,
                verify_with_evidence=verify_with_evidence,
            )
        elif act == "reject":
            return self.review_service.reject_candidate(
                dossier=dossier,
                entity_type=entity_type,
                entity_id=entity_id,
                reviewer=reviewer,
                notes=notes,
            )
        elif act in ("request_changes", "request"):
            return self.review_service.request_changes(
                dossier=dossier,
                entity_type=entity_type,
                entity_id=entity_id,
                reviewer=reviewer,
                notes=notes,
            )
        else:
            raise ValueError(f"Acción de revisión no reconocida: '{action}'. Use 'accept', 'reject' o 'request_changes'.")

    def save_dossier(
        self,
        dossier: MasterDossier,
        bump: Optional[str] = "auto",
        notes: Optional[str] = None,
    ) -> Tuple[MasterDossier, bool]:
        """Etapa F: Persiste el expediente con snapshot histórico y versionamiento semántico."""
        return self.repository.save(dossier, bump=bump, notes=notes)

    def query(self, dossier: MasterDossier) -> DossierQueryAdapter:
        """Etapa G: Retorna el adaptador de consulta e inspección para el expediente."""
        return DossierQueryAdapter(dossier)
