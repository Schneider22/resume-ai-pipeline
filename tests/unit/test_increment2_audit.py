"""Pruebas formales de auditoría y demostración de invariantes del Incremento 2.

Cubre exhaustivamente:
1. Verificación de estados y evidencias (invariantes de TraceabilityRecord y HumanReviewService).
2. Inmutabilidad y detección de adulteración en la auditoría HITL (cadena criptográfica).
3. Motor de conciliación no destructivo (preservación de evidencias, solapamiento como alerta).
4. Ingesta y extracción robusta (idempotencia, colisión de nombres, manejo de errores y OCR ausente).
"""

from datetime import date, datetime, timezone
import hashlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import fitz
from PIL import Image
import pytest
from pydantic import ValidationError
import pytesseract

from modules.candidate_extractor import CandidateExtractor
from modules.detector import FileDetector
from modules.extractor import TextExtractor
from modules.ingestor import DocumentIngestor
from modules.models import (
    DocumentSource,
    Evidence,
    MasterDossier,
    ReconciliationIssueType,
    Skill,
    TraceabilityRecord,
    VerificationState,
    WorkExperience,
)
from modules.reconciler import DossierReconciler
from modules.review_service import (
    HumanReviewService,
    ReviewAction,
    ReviewDecision,
    compute_decision_hash,
)


# ============================================================================
# 1. Verificación de estados y evidencias
# ============================================================================

class TestAuditStateAndEvidenceInvariants:
    """Demostración formal de invariantes de estados y evidencias."""

    def test_extracted_fact_always_starts_in_pending_confirmation(self, tmp_path):
        """Demuestra que todo hecho extraído comienza indefectiblemente en 'pending_confirmation'."""
        sample_doc = tmp_path / "cv.txt"
        sample_doc.write_text(
            "EXPERIENCIA LABORAL\n"
            "Empresa: Acme Corp\n"
            "Cargo: Ingeniero de Software\n"
            "Periodo: 2020 - 2022\n\n"
            "HABILIDADES\n"
            "- Python\n"
            "- Docker\n"
            "- SQL\n",
            encoding="utf-8",
        )

        ingestor = DocumentIngestor(storage_dir=tmp_path / "docs")
        source = ingestor.ingest(sample_doc)

        extractor = CandidateExtractor()
        candidates = extractor.extract_candidates(
            text=sample_doc.read_text(encoding="utf-8"),
            source=source,
        )

        assert len(candidates["skills"]) > 0
        for skill in candidates["skills"]:
            assert skill.traceability.status == VerificationState.PENDING_CONFIRMATION
            assert skill.traceability.validated_by is None
            assert skill.traceability.validated_at is None
            assert len(skill.traceability.evidences) >= 1
            assert skill.traceability.evidences[0].document_id == source.document_id

        assert len(candidates["experiences"]) > 0
        for exp in candidates["experiences"]:
            assert exp.traceability.status == VerificationState.PENDING_CONFIRMATION
            assert exp.traceability.validated_by is None

    def test_presence_of_evidence_alone_does_not_produce_verification(self):
        """Demuestra que la simple adición o presencia de evidencias no altera el estado a 'verified'."""
        sk = Skill(skill_id="sk_py", name="Python")
        assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION

        # Agregar múltiples evidencias
        ev1 = Evidence(
            document_id="doc_1",
            excerpt="Experto en Python",
            extraction_method="rule_based",
            confidence_score=0.95,
        )
        ev2 = Evidence(
            document_id="doc_2",
            excerpt="Certificado Python Avanzado",
            extraction_method="ocr",
            confidence_score=1.0,
        )
        sk.traceability.add_evidence(ev1)
        sk.traceability.add_evidence(ev2)

        # Invariante: La presencia de evidencias NO produce verificación automática
        assert len(sk.traceability.evidences) == 2
        assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION
        assert sk.traceability.validated_by is None

    def test_transition_to_verified_requires_explicit_human_decision_and_evidence(self):
        """Demuestra que la transición a 'verified' exige estrictamente un revisor humano y evidencias."""
        dossier = MasterDossier(dossier_id="d_req_verify")
        source = DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="hash123")
        dossier.add_source(source)

        service = HumanReviewService()

        # Caso A: Sin evidencias documentales -> Falla obligatoriamente
        sk_no_ev = Skill(skill_id="sk_no_ev", name="Rust")
        dossier.add_skill(sk_no_ev)

        with pytest.raises(ValueError) as exc:
            service.accept_candidate(
                dossier=dossier,
                entity_type="skill",
                entity_id="sk_no_ev",
                reviewer="Auditor Calificado",
                verify_with_evidence=True,
            )
        assert "carece de evidencias" in str(exc.value).lower()
        assert sk_no_ev.traceability.status == VerificationState.PENDING_CONFIRMATION

        # Caso B: Con evidencias pero sin revisor humano -> Falla obligatoriamente
        sk_with_ev = Skill(skill_id="sk_with_ev", name="Rust")
        sk_with_ev.traceability.add_evidence(
            Evidence(document_id="doc_1", excerpt="Programador Rust sénior")
        )
        dossier.add_skill(sk_with_ev)

        with pytest.raises(ValueError) as exc_rev:
            service.accept_candidate(
                dossier=dossier,
                entity_type="skill",
                entity_id="sk_with_ev",
                reviewer="",  # Revisor vacío
                verify_with_evidence=True,
            )
        assert "reviewer" in str(exc_rev.value).lower()
        assert sk_with_ev.traceability.status == VerificationState.PENDING_CONFIRMATION

        # Caso C: Con evidencias Y revisor humano explícito -> Transición exitosa
        decision = service.accept_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id="sk_with_ev",
            reviewer="Auditor Oficial",
            notes="Validado contra título profesional",
            verify_with_evidence=True,
        )
        assert decision.action == ReviewAction.ACCEPT
        assert sk_with_ev.traceability.status == VerificationState.VERIFIED
        assert sk_with_ev.traceability.validated_by == "Auditor Oficial"

    def test_cannot_bypass_rules_via_direct_assignment(self):
        """Demuestra que la configuración de validación en asignación e instanciación impide eludir las reglas directamente."""
        # Intento de bypass 1: Asignar VERIFIED directamente a un registro sin evidencias levanta ValidationError
        sk1 = Skill(skill_id="sk_sec_1", name="Seguridad")
        with pytest.raises(ValidationError) as exc1:
            sk1.traceability.status = VerificationState.VERIFIED
        assert "al menos una evidencia" in str(exc1.value)

        # Intento de bypass 2: Instanciar con VERIFIED sin evidencias levanta ValidationError
        with pytest.raises(ValidationError) as exc2:
            TraceabilityRecord(status=VerificationState.VERIFIED)
        assert "al menos una evidencia" in str(exc2.value)

        # Intento de bypass 3: Instanciar con VERIFIED y evidencia pero sin validador levanta ValidationError
        with pytest.raises(ValidationError) as exc3:
            TraceabilityRecord(
                status=VerificationState.VERIFIED,
                evidences=[Evidence(document_id="doc_1", excerpt="Soporte")],
            )
        assert "sin identificar al validador" in str(exc3.value)

        # Intento de bypass 4: Instanciar con VERIFIED y validador pero sin evidencias levanta ValidationError
        with pytest.raises(ValidationError) as exc4:
            TraceabilityRecord(
                status=VerificationState.VERIFIED,
                validated_by="Revisor",
            )
        assert "al menos una evidencia" in str(exc4.value)

    def test_each_evidence_preserves_individual_state(self):
        """Demuestra que cada evidencia conserva sus metadatos y métodos de extracción diferenciados."""
        exp = WorkExperience(
            experience_id="exp_ind",
            company="Globex",
            position="Arquitecto",
            start_date="2021",
        )
        ev_ocr = Evidence(
            document_id="doc_pdf_1",
            excerpt="Arquitecto de Soluciones en Globex",
            page_number=2,
            section="Experiencia Laboral",
            extraction_method="ocr",
            confidence_score=0.88,
        )
        ev_text = Evidence(
            document_id="doc_docx_2",
            excerpt="Cargo: Arquitecto - Globex Corp",
            page_number=None,
            section="Historial",
            extraction_method="rule_based",
            confidence_score=0.99,
        )
        exp.traceability.add_evidence(ev_ocr)
        exp.traceability.add_evidence(ev_text)

        assert len(exp.traceability.evidences) == 2
        # Primera evidencia conserva método OCR y página
        assert exp.traceability.evidences[0].extraction_method == "ocr"
        assert exp.traceability.evidences[0].page_number == 2
        assert exp.traceability.evidences[0].confidence_score == 0.88

        # Segunda evidencia conserva método rule_based
        assert exp.traceability.evidences[1].extraction_method == "rule_based"
        assert exp.traceability.evidences[1].page_number is None
        assert exp.traceability.evidences[1].confidence_score == 0.99

    def test_reconciliation_never_promotes_evidences_automatically(self):
        """Demuestra que el proceso de conciliación nunca eleva estados de verificación ni muta el expediente."""
        dossier = MasterDossier(dossier_id="d_reconcile_no_promote")
        dossier.add_source(DocumentSource(document_id="doc_a", filename="a.pdf", file_hash_sha256="hashA"))
        dossier.add_source(DocumentSource(document_id="doc_b", filename="b.pdf", file_hash_sha256="hashB"))

        sk1 = Skill(skill_id="sk_1", name="PostgreSQL")
        sk1.traceability.add_evidence(Evidence(document_id="doc_a", excerpt="Uso de PostgreSQL"))
        sk2 = Skill(skill_id="sk_2", name="Postgres")
        sk2.traceability.add_evidence(Evidence(document_id="doc_b", excerpt="Base de datos Postgres"))

        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        # Se generan propuestas
        assert len(report.proposals) > 0
        for p in report.proposals:
            assert p.requires_user_confirmation is True

        # Invariante: Los estados en el expediente permanecen intactos
        assert sk1.traceability.status == VerificationState.PENDING_CONFIRMATION
        assert sk2.traceability.status == VerificationState.PENDING_CONFIRMATION


# ============================================================================
# 2. Inmutabilidad de la auditoría HITL y detección de adulteración
# ============================================================================

class TestHITLAuditImmutabilityAndTamperResistance:
    """Demostración de la inmutabilidad y resistencia a manipulación de la auditoría humana."""

    def test_review_decision_is_strictly_immutable(self):
        """Demuestra que una ReviewDecision no puede ser alterada una vez creada (frozen=True)."""
        decision = ReviewDecision(
            entity_type="skill",
            entity_id="sk_1",
            action=ReviewAction.ACCEPT,
            reviewer="Auditor",
            previous_status=VerificationState.PENDING_CONFIRMATION,
            new_status=VerificationState.VERIFIED,
            notes="Nota original",
        )
        assert decision.entry_hash != ""

        # Intento de modificar acción
        with pytest.raises(ValidationError):
            decision.action = ReviewAction.REJECT

        # Intento de modificar evaluador
        with pytest.raises(ValidationError):
            decision.reviewer = "Impostor"

        # Intento de modificar notas
        with pytest.raises(ValidationError):
            decision.notes = "Nota alterada"

    def test_audit_log_cryptographic_chain_validates_clean_trail(self):
        """Demuestra que un flujo normal de decisiones genera una cadena criptográfica válida."""
        dossier = MasterDossier(dossier_id="d_clean_chain")
        dossier.add_source(DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="h1"))

        sk1 = Skill(skill_id="sk_1", name="Python")
        sk1.traceability.add_evidence(Evidence(document_id="doc_1", excerpt="Python"))
        sk2 = Skill(skill_id="sk_2", name="Java")
        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        service = HumanReviewService()
        service.accept_candidate(dossier, "skill", "sk_1", reviewer="Rev A", verify_with_evidence=True)
        service.reject_candidate(dossier, "skill", "sk_2", reviewer="Rev B", notes="No deseado")

        is_valid, error = HumanReviewService.verify_audit_trail(dossier)
        assert is_valid is True
        assert error is None
        assert dossier.metadata["review_audit_count"] == 2

    def test_tamper_detection_on_modified_historical_decision(self):
        """Demuestra que modificar cualquier campo de una decisión histórica en metadata es detectado."""
        dossier = MasterDossier(dossier_id="d_tamper_modify")
        dossier.add_source(DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="h1"))

        sk = Skill(skill_id="sk_t", name="AWS")
        sk.traceability.add_evidence(Evidence(document_id="doc_1", excerpt="AWS Cloud"))
        dossier.add_skill(sk)

        service = HumanReviewService()
        service.accept_candidate(dossier, "skill", "sk_t", reviewer="Auditor A")

        # Ataque: Modificar el campo 'action' en el log histórico
        dossier.metadata["review_audit_log"][0]["action"] = "reject"

        is_valid, error = HumanReviewService.verify_audit_trail(dossier)
        assert is_valid is False
        assert "Hash adulterado" in error

    def test_tamper_detection_on_deleted_historical_decision(self):
        """Demuestra que eliminar una decisión de la lista o romper eslabones es detectado."""
        dossier = MasterDossier(dossier_id="d_tamper_delete")
        sk1 = Skill(skill_id="sk_1", name="C++")
        sk2 = Skill(skill_id="sk_2", name="Rust")
        sk3 = Skill(skill_id="sk_3", name="Go")
        dossier.add_skill(sk1)
        dossier.add_skill(sk2)
        dossier.add_skill(sk3)

        service = HumanReviewService()
        service.request_changes(dossier, "skill", "sk_1", reviewer="R1")
        service.reject_candidate(dossier, "skill", "sk_2", reviewer="R2")
        service.request_changes(dossier, "skill", "sk_3", reviewer="R3")

        # Caso A: Eliminar el último registro
        dossier.metadata["review_audit_log"].pop()
        is_valid, error = HumanReviewService.verify_audit_trail(dossier)
        assert is_valid is False
        assert "Discrepancia en contador de auditoría" in error

        # Caso B: Eliminar el registro intermedio y forzar count y head rompe la cadena (previous_hash discrepante)
        # Re-armar el dossier para el caso B
        dossier_b = MasterDossier(dossier_id="d_tamper_b")
        dossier_b.add_skill(sk1)
        dossier_b.add_skill(sk2)
        dossier_b.add_skill(sk3)
        service_b = HumanReviewService()
        service_b.request_changes(dossier_b, "skill", "sk_1", reviewer="R1")
        service_b.reject_candidate(dossier_b, "skill", "sk_2", reviewer="R2")
        service_b.request_changes(dossier_b, "skill", "sk_3", reviewer="R3")

        # Eliminar el elemento 1 (medio)
        del dossier_b.metadata["review_audit_log"][1]
        dossier_b.metadata["review_audit_count"] = 2
        dossier_b.metadata["review_audit_head"] = dossier_b.metadata["review_audit_log"][-1]["entry_hash"]

        is_valid_b, error_b = HumanReviewService.verify_audit_trail(dossier_b)
        assert is_valid_b is False
        assert "Cadena rota" in error_b


# ============================================================================
# 3. Conciliación no destructiva
# ============================================================================

class TestReconcilerNonDestructiveBehavior:
    """Demostración de que el reconciliador no altera el expediente ni destruye evidencias."""

    def test_merge_proposals_do_not_delete_original_evidences(self):
        """Demuestra que las propuestas de fusión combinan y respetan las evidencias originales."""
        dossier = MasterDossier(dossier_id="d_merge_ev")
        dossier.add_source(DocumentSource(document_id="doc_1", filename="cv1.pdf", file_hash_sha256="h1"))
        dossier.add_source(DocumentSource(document_id="doc_2", filename="cv2.pdf", file_hash_sha256="h2"))

        sk1 = Skill(skill_id="sk_k8s", name="Kubernetes")
        sk1.traceability.add_evidence(Evidence(document_id="doc_1", excerpt="K8s cluster setup"))
        sk2 = Skill(skill_id="sk_k8s_alias", name="k8s")
        sk2.traceability.add_evidence(Evidence(document_id="doc_2", excerpt="Despliegue k8s"))

        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        # Localizar la propuesta de fusión
        merge_proposals = [p for p in report.proposals if p.suggested_action == "merge_evidences"]
        assert len(merge_proposals) > 0
        proposal = merge_proposals[0]

        # La propuesta suma las evidencias en su cálculo sin destruir ninguna
        assert proposal.proposed_resolution["combined_evidences_count"] == 2
        assert len(sk1.traceability.evidences) == 1
        assert len(sk2.traceability.evidences) == 1

    def test_chronological_overlap_is_an_alert_not_a_contradiction(self):
        """Demuestra que el solapamiento temporal se emite como alerta informativa para humanos."""
        dossier = MasterDossier(dossier_id="d_overlap")
        exp1 = WorkExperience(
            experience_id="exp_corp1",
            company="Empresa Alfa",
            position="Ingeniero",
            start_date="2022-01-01",
            end_date="2022-12-31",
        )
        exp2 = WorkExperience(
            experience_id="exp_corp2",
            company="Empresa Beta",
            position="Consultor",
            start_date="2022-06-01",
            end_date="2023-06-30",
        )
        dossier.add_experience(exp1)
        dossier.add_experience(exp2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        overlap_proposals = [
            p for p in report.proposals
            if p.issue_type == ReconciliationIssueType.CHRONOLOGICAL_INCONSISTENCY
        ]
        assert len(overlap_proposals) == 1
        p = overlap_proposals[0]
        # Invariante: La acción sugerida es revisión cronológica ('review_chronology'), NO eliminación
        assert p.suggested_action == "review_chronology"
        assert p.requires_user_confirmation is True
        assert "Solapamiento laboral prolongado" in p.summary

    def test_reconciler_never_modifies_dossier_directly(self):
        """Demuestra que ejecutar reconcile() no altera en absoluto el expediente recibido."""
        dossier = MasterDossier(dossier_id="d_unmodified")
        sk = Skill(skill_id="sk_1", name="Docker")
        dossier.add_skill(sk)

        dump_before = dossier.model_dump_json()

        reconciler = DossierReconciler()
        _ = reconciler.reconcile(dossier)

        dump_after = dossier.model_dump_json()
        assert dump_before == dump_after


# ============================================================================
# 4. Ingesta y Extracción Robusta
# ============================================================================

class TestIngestionAndExtractionRobustness:
    """Demostración de robustez en ingesta, preservación y extracción de documentos."""

    def test_reingest_same_document_is_idempotent(self, tmp_path):
        """Demuestra que reingestar un archivo idéntico no lo duplica ni corrompe el hash."""
        sample_file = tmp_path / "cv_identico.txt"
        sample_file.write_text("Contenido único de prueba.", encoding="utf-8")

        storage = tmp_path / "storage"
        ingestor = DocumentIngestor(storage_dir=storage)

        source_1 = ingestor.ingest(sample_file)
        source_2 = ingestor.ingest(sample_file)

        assert source_1.file_hash_sha256 == source_2.file_hash_sha256
        assert source_1.filename == source_2.filename
        # En el disco solo existe una copia física
        stored_files = list(storage.glob("*"))
        assert len(stored_files) == 1

    def test_same_name_different_content_avoids_silent_overwrite(self, tmp_path):
        """Demuestra que dos documentos con el mismo nombre y diferente contenido se preservan ambos sin sobrescritura."""
        dir1 = tmp_path / "folder1"
        dir2 = tmp_path / "folder2"
        dir1.mkdir()
        dir2.mkdir()

        file1 = dir1 / "curriculum.txt"
        file2 = dir2 / "curriculum.txt"

        file1.write_text("Versión 1 del currículum con perfil de Desarrollador Junior.", encoding="utf-8")
        file2.write_text("Versión 2 del currículum con perfil de Desarrollador Senior.", encoding="utf-8")

        storage = tmp_path / "storage"
        ingestor = DocumentIngestor(storage_dir=storage)

        source_1 = ingestor.ingest(file1)
        source_2 = ingestor.ingest(file2)

        assert source_1.file_hash_sha256 != source_2.file_hash_sha256
        assert source_1.filename != source_2.filename

        # Ambos archivos están físicamente en el storage
        stored_files = list(storage.glob("*"))
        assert len(stored_files) == 2

    def test_nonexistent_file_raises_file_not_found_error(self, tmp_path):
        """Demuestra que intentar ingresar un archivo inexistente levanta FileNotFoundError."""
        ingestor = DocumentIngestor(storage_dir=tmp_path / "storage")
        missing_file = tmp_path / "fantasma.pdf"

        with pytest.raises(FileNotFoundError):
            ingestor.ingest(missing_file)

    def test_unsupported_file_extension_raises_value_error(self, tmp_path):
        """Demuestra que formatos no soportados levantan ValueError por FileDetector."""
        unsupported = tmp_path / "ejecutable.exe"
        unsupported.write_bytes(b"MZ\x90\x00BinaryContent")

        ingestor = DocumentIngestor(storage_dir=tmp_path / "storage")
        with pytest.raises(ValueError) as exc:
            ingestor.ingest(unsupported)
        assert "unsupported" in str(exc.value).lower()

    def test_scanned_pdf_without_tesseract_handled_gracefully(self, tmp_path):
        """Demuestra que un PDF escaneado sin Tesseract no provoca fallo y genera advertencia explícita."""
        pdf_path = tmp_path / "scanned_dummy.pdf"
        doc = fitz.open()
        page = doc.new_page(width=300, height=300)
        # Dibujar elementos gráficos sin texto vectorial
        page.draw_rect(fitz.Rect(10, 10, 100, 100), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
        doc.save(pdf_path)
        doc.close()

        extractor = TextExtractor()
        # Simular que Tesseract no está instalado lanzando TesseractNotFoundError
        with patch("pytesseract.image_to_string", side_effect=pytesseract.TesseractNotFoundError()):
            extracted = extractor.extract(pdf_path)

        # Invariante: No debe lanzar excepción, sino retornar advertencia controlada
        assert "[WARNING:" in extracted
        assert "requires OCR but Tesseract is not available" in extracted

    def test_evidence_traceability_links_to_source_document(self, tmp_path):
        """Demuestra la trazabilidad bidireccional entre la evidencia y el documento fuente."""
        sample_file = tmp_path / "mi_cv.txt"
        sample_file.write_text(
            "HABILIDADES\n"
            "- Inteligencia Artificial\n"
            "- Machine Learning\n",
            encoding="utf-8",
        )

        ingestor = DocumentIngestor(storage_dir=tmp_path / "storage")
        source = ingestor.ingest(sample_file, document_type="resume")

        dossier = MasterDossier(dossier_id="d_trace_link")
        dossier.add_source(source)

        extractor = CandidateExtractor()
        candidates = extractor.extract_candidates(
            text=sample_file.read_text(encoding="utf-8"),
            source=source,
        )

        for sk in candidates["skills"]:
            dossier.add_skill(sk)

        source_ids = {s.document_id for s in dossier.sources}
        assert source.document_id in source_ids
        assert len(dossier.skills) > 0
        for skill in dossier.skills:
            for ev in skill.traceability.evidences:
                assert ev.document_id == source.document_id
                assert ev.document_id in source_ids
