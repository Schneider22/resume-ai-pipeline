"""Pruebas E2E completas para el flujo integral del Expediente Profesional Maestro.

Cubre las 14 especificaciones obligatorias:
1. Ingesta de documento DOCX sintético.
2. Ingesta de documento PDF sintético.
3. Extracción y generación de candidatos.
4. Asociación estricta entre candidatos y evidencias documentales.
5. Estado inicial 'pending_confirmation' en todos los hechos extraídos.
6. Ejecución del conciliador estrictamente read-only sin mutación del expediente.
7. Aceptación y rechazo mediante revisión humana (HITL).
8. Conservación del historial de auditoría de decisiones.
9. Persistencia y recuperación íntegra del expediente.
10. Creación de snapshots históricos y versionamiento semántico.
11. Idempotencia operativa ante contenido idéntico.
12. Recuperación controlada y no destructiva ante documentos o expedientes corruptos.
13. Integridad referencial entre fuentes documentales y evidencias.
14. Aislamiento completo del sistema de archivos mediante tmp_path.
"""

from pathlib import Path
from docx import Document
import fitz
import pytest

from modules.dossier_pipeline import MasterDossierPipeline
from modules.dossier_repository import (
    DossierCorruptedError,
    DossierNotFoundError,
    MasterDossierRepository,
)
from modules.models import (
    DocumentSource,
    Evidence,
    MasterDossier,
    ReconciliationIssueType,
    Skill,
    VerificationState,
    WorkExperience,
)
from modules.review_service import ReviewAction


@pytest.fixture
def isolated_pipeline_env(tmp_path: Path):
    """Provee un entorno E2E aislado con repositorio y pipeline configurados bajo tmp_path."""
    data_dir = tmp_path / "data"
    repo = MasterDossierRepository(data_dir=data_dir)
    pipeline = MasterDossierPipeline(repository=repo)
    dossier = repo.create_dossier(dossier_id="dossier_e2e_test")
    return pipeline, repo, dossier, tmp_path


# ============================================================================
# Helpers para creación de documentos sintéticos
# ============================================================================

def create_synthetic_docx(file_path: Path) -> Path:
    """Genera un archivo DOCX sintético con estructura tabular y encabezados."""
    doc = Document()
    doc.add_heading("CARLOS MENDEZ", level=1)
    doc.add_paragraph("Principal Software Architect | carlos.mendez@example.com")

    doc.add_heading("EXPERIENCIA LABORAL", level=2)
    tbl = doc.add_table(rows=1, cols=4)
    hdr_cells = tbl.rows[0].cells
    hdr_cells[0].text = "Cargo"
    hdr_cells[1].text = "Empresa"
    hdr_cells[2].text = "Periodo"
    hdr_cells[3].text = "Detalles"

    row = tbl.add_row().cells
    row[0].text = "Principal Architect"
    row[1].text = "Globex Corporation"
    row[2].text = "2020-01 - Present"
    row[3].text = "Liderazgo de 30 ingenieros en arquitectura orientada a eventos"

    doc.add_heading("HABILIDADES", level=2)
    doc.add_paragraph("- Python")
    doc.add_paragraph("- Kubernetes")
    doc.add_paragraph("- AWS")

    doc.add_heading("CERTIFICACIONES", level=2)
    doc.add_paragraph("Name: AWS Certified Solutions Architect Professional")
    doc.add_paragraph("Organization: Amazon Web Services")
    doc.add_paragraph("Date: 2021-04")

    doc.save(file_path)
    return file_path


def create_synthetic_pdf(file_path: Path) -> Path:
    """Genera un archivo PDF sintético con texto vectorial."""
    pdf = fitz.open()
    page = pdf.new_page()
    text = (
        "ANA SOFIA GOMEZ\n"
        "Lead Data Engineer | ana.gomez@example.com\n\n"
        "EXPERIENCIA LABORAL\n"
        "Company: DataTech Solutions\n"
        "Position: Staff Data Engineer\n"
        "Period: 2019-03 - 2022-12\n"
        "- Arquitectura de pipelines analíticos\n"
        "Achievement: Reducción del 60% en tiempo de procesamiento ETL\n\n"
        "EDUCACIÓN\n"
        "Institution: Universidad Politecnica\n"
        "Degree: Ingenieria de Datos\n"
        "Period: 2013 - 2018\n\n"
        "HABILIDADES\n"
        "- Apache Spark\n"
        "- Docker\n"
    )
    page.insert_text((50, 50), text)
    pdf.save(file_path)
    pdf.close()
    return file_path


# ============================================================================
# Suite de Pruebas E2E
# ============================================================================

class TestMasterDossierE2E:
    """Pruebas integrales de flujo completo del expediente profesional maestro."""

    def test_e2e_docx_ingestion_and_extraction(self, isolated_pipeline_env):
        """1, 3, 4, 5: Ingesta de DOCX sintético, extracción y candidatos en pending_confirmation."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        docx_file = create_synthetic_docx(tmp_dir / "cv_carlos.docx")

        source, candidates = pipeline.ingest_and_process_document(dossier, docx_file)

        # 1. Ingesta validada
        assert source.filename == "cv_carlos.docx"
        assert source.mime_type.startswith("application/vnd.openxmlformats")
        assert (repo.documents_dir / "cv_carlos.docx").is_file()

        # 3. Candidatos extraídos
        assert candidates["identity"] is not None
        assert "CARLOS MENDEZ" in candidates["identity"].full_name
        assert len(candidates["experiences"]) >= 1
        assert len(candidates["skills"]) >= 3
        assert len(candidates["certifications"]) >= 1

        # 4 & 5. Trazabilidad y estado inicial obligatorio: pending_confirmation
        exp = candidates["experiences"][0]
        assert exp.company == "Globex Corporation"
        assert exp.traceability.status == VerificationState.PENDING_CONFIRMATION
        assert len(exp.traceability.evidences) >= 1
        assert exp.traceability.evidences[0].document_id == source.document_id

        for sk in candidates["skills"]:
            assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION
            assert sk.traceability.evidences[0].document_id == source.document_id

    def test_e2e_pdf_ingestion_and_extraction(self, isolated_pipeline_env):
        """2, 3, 4, 5: Ingesta de PDF sintético con educación y logros verificables."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        pdf_file = create_synthetic_pdf(tmp_dir / "cv_ana.pdf")

        source, candidates = pipeline.ingest_and_process_document(dossier, pdf_file)

        assert source.filename == "cv_ana.pdf"
        assert source.page_count == 1
        assert (repo.documents_dir / "cv_ana.pdf").is_file()

        assert len(candidates["education"]) >= 1
        edu = candidates["education"][0]
        assert edu.institution == "Universidad Politecnica"
        assert edu.traceability.status == VerificationState.PENDING_CONFIRMATION
        assert edu.traceability.evidences[0].document_id == source.document_id

    def test_e2e_reconciliation_is_strictly_read_only(self, isolated_pipeline_env):
        """6: Ejecución del reconciliador sin mutación de entidades ni estados."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        docx_file = create_synthetic_docx(tmp_dir / "cv_carlos.docx")
        pipeline.ingest_and_process_document(dossier, docx_file)

        # Agregar intencionalmente una habilidad alias para provocar propuesta (k8s vs Kubernetes)
        src = dossier.sources[0]
        sk_k8s = Skill(skill_id="sk_k8s", name="k8s")
        sk_k8s.traceability.add_evidence(Evidence(document_id=src.document_id, excerpt="k8s"))
        dossier.add_skill(sk_k8s)

        # Snapshot previo del estado
        json_before = dossier.model_dump_json(indent=2)
        count_before = len(dossier.skills)

        report = pipeline.run_reconciliation(dossier)

        # Validar informe
        assert report.total_proposals >= 1
        # Validar invariante read-only
        assert dossier.model_dump_json(indent=2) == json_before
        assert len(dossier.skills) == count_before
        for p in report.proposals:
            assert p.requires_user_confirmation is True

    def test_e2e_human_review_workflow_and_audit_history(self, isolated_pipeline_env):
        """7, 8: Aceptación, rechazo y solicitud de cambios con auditoría inmutable."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        docx_file = create_synthetic_docx(tmp_dir / "cv_carlos.docx")
        pipeline.ingest_and_process_document(dossier, docx_file)

        target_skill = dossier.skills[0]
        assert target_skill.traceability.status == VerificationState.PENDING_CONFIRMATION

        # Aceptar con evidencia -> VERIFIED
        dec_accept = pipeline.review_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id=target_skill.skill_id,
            action="accept",
            reviewer="Líder Evaluador",
            notes="Certificado y prueba técnica aprobadas",
            verify_with_evidence=True,
        )
        assert dec_accept.action == ReviewAction.ACCEPT
        assert dec_accept.new_status == VerificationState.VERIFIED
        assert target_skill.traceability.status == VerificationState.VERIFIED

        # Rechazar segunda habilidad -> NOT_DEMONSTRATED
        skill_2 = dossier.skills[1]
        dec_reject = pipeline.review_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id=skill_2.skill_id,
            action="reject",
            reviewer="Líder Evaluador",
            notes="No respaldada en entrevista",
        )
        assert dec_reject.action == ReviewAction.REJECT
        assert skill_2.traceability.status == VerificationState.NOT_DEMONSTRATED

        # Solicitar aclaración sobre tercera habilidad -> PENDING_CONFIRMATION
        skill_3 = dossier.skills[2]
        dec_req = pipeline.review_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id=skill_3.skill_id,
            action="request_changes",
            reviewer="Reclutador",
            notes="Solicitar certificados complementarios",
        )
        assert dec_req.action == ReviewAction.REQUEST_CHANGES
        assert skill_3.traceability.status == VerificationState.PENDING_CONFIRMATION

        # 8. Historial de decisiones conservado en metadata
        history = pipeline.review_service.get_history()
        assert len(history) == 3
        audit_log = dossier.metadata["review_audit_log"]
        assert len(audit_log) == 3
        assert audit_log[0]["reviewer"] == "Líder Evaluador"
        assert audit_log[0]["action"] == "accept"

    def test_e2e_persistence_snapshots_and_idempotence(self, isolated_pipeline_env):
        """9, 10, 11: Persistencia, snapshots, SemVer e idempotencia de guardado."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        docx_file = create_synthetic_docx(tmp_dir / "cv_carlos.docx")
        pipeline.ingest_and_process_document(dossier, docx_file)

        # 9 & 10. Guardado inicial con incremento MINOR por incorporación de entidades
        saved1, mod1 = pipeline.save_dossier(dossier, notes="Ingesta inicial DOCX")
        assert mod1 is True
        assert saved1.version == "1.1.0"
        assert repo.exists()

        # Comprobar recuperación tras recargar desde disco
        reloaded = repo.load()
        assert reloaded.version == "1.1.0"
        assert len(reloaded.sources) == 1
        assert len(reloaded.experiences) >= 1

        # 11. Idempotencia ante contenido idéntico
        saved2, mod2 = pipeline.save_dossier(reloaded)
        assert mod2 is False
        assert saved2.version == "1.1.0"
        assert len(repo.list_snapshots()) == 1

        # Modificación menor (PATCH) -> snapshot previo inmutable y version 1.1.1
        reloaded.metadata["audit_cycle"] = "2026-Q4"
        saved3, mod3 = pipeline.save_dossier(reloaded, notes="Actualización de metadatos")
        assert mod3 is True
        assert saved3.version == "1.1.1"

        # Verificar que existen 2 snapshots históricos sin sobrescrituras
        snapshots = repo.list_snapshots()
        assert len(snapshots) == 2
        assert snapshots[0]["previous_version"] == "1.0.0"
        assert snapshots[1]["previous_version"] == "1.1.0"

    def test_e2e_corrupt_recovery_and_referential_integrity(self, isolated_pipeline_env):
        """12, 13: Integridad referencial documental y recuperación defensiva ante corrupción."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env

        # 13. Integridad referencial estricta: evidencia sin DocumentSource en dossier levanta error
        ghost_ev = Evidence(document_id="doc_inexistente", excerpt="Texto fantasma")
        bad_sk = Skill(skill_id="sk_bad", name="Scala")
        bad_sk.traceability.add_evidence(ghost_ev)

        with pytest.raises(ValueError) as exc_ref:
            dossier.add_skill(bad_sk)
        assert "integridad referencial" in str(exc_ref.value).lower()

        # 12. Recuperación controlada ante archivo corrupto
        repo.initialize_storage()
        corrupt_file = repo.dossier_path
        corrupt_file.write_text("{ corrupt json data ::::", encoding="utf-8")

        with pytest.raises(DossierCorruptedError):
            repo.load()

        # El archivo corrupto no fue destruido
        assert corrupt_file.read_text(encoding="utf-8") == "{ corrupt json data ::::"

    def test_e2e_query_adapter_facts_and_provenance(self, isolated_pipeline_env):
        """Adaptador de consulta recupera datos por estado de verificación y trazabilidad."""
        pipeline, repo, dossier, tmp_dir = isolated_pipeline_env
        pdf_file = create_synthetic_pdf(tmp_dir / "cv_ana.pdf")
        pipeline.ingest_and_process_document(dossier, pdf_file)

        # Auditar una habilidad
        sk = dossier.skills[0]
        pipeline.review_candidate(dossier, "skill", sk.skill_id, action="accept", reviewer="Evaluador Senior")

        query = pipeline.query(dossier)
        verified_skills = query.get_verified_skills()
        assert len(verified_skills) == 1
        assert verified_skills[0].skill_id == sk.skill_id

        # Trazabilidad completa resuelta
        prov = query.get_entity_provenance("skill", sk.skill_id)
        assert prov is not None
        assert prov["status"] == "verified"
        assert prov["evidences"][0]["source_filename"] == "cv_ana.pdf"

        summary = query.get_verification_summary()
        assert summary["skills"]["verified"] == 1
        assert summary["skills"]["pending_confirmation"] >= 1
