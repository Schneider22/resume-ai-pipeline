"""Pruebas de integración E2E entre Incremento 2, 3.1, 3.2 y 4 (Tailor + FactChecker)."""

from __future__ import annotations

import json
from pathlib import Path
from docx import Document
import pytest

from modules.dossier_pipeline import MasterDossierPipeline
from modules.dossier_repository import MasterDossierRepository
from modules.fact_checker import FactAuditStatus, FactChecker
from modules.matching_engine import MatchingEngine
from modules.models import VerificationState
from modules.requirement_extractor import RequirementExtractor
from modules.resume_tailor import ResumeTailor


def _create_synthetic_cv(file_path: Path) -> Path:
    doc = Document()
    doc.add_heading("MAYA LIN", level=1)
    doc.add_paragraph("Senior Python Engineer | maya.lin@example.com")

    doc.add_heading("EXPERIENCIA LABORAL", level=2)
    doc.add_paragraph("Position: Senior Python Engineer")
    doc.add_paragraph("Company: Nebula Software")
    doc.add_paragraph("Start: 2020-03")
    doc.add_paragraph("End: 2024-12")
    doc.add_paragraph(
        "Responsibilities: Design and implement scalable backend microservices using Python and FastAPI; "
        "build reliable data processing pipelines on PostgreSQL."
    )

    doc.add_heading("HABILIDADES", level=2)
    doc.add_paragraph("- Python")
    doc.add_paragraph("- FastAPI")
    doc.add_paragraph("- PostgreSQL")
    doc.add_paragraph("- Docker")
    doc.add_paragraph("- Kubernetes")

    doc.save(file_path)
    return file_path


@pytest.mark.integration
class TestTailorAndFactCheckerE2E:
    """Integración completa de Matching -> ResumeTailor -> FactChecker aislada en tmp_path."""

    def test_e2e_matching_to_tailored_resume_and_fact_audit(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        data_dir = tmp_path / "data"
        out_dir = tmp_path / "output"
        cv_path = _create_synthetic_cv(tmp_path / "maya_cv.docx")

        repo = MasterDossierRepository(data_dir=data_dir)
        pipeline = MasterDossierPipeline(repository=repo)
        dossier = repo.create_dossier(dossier_id="dossier_inc4_e2e")
        source, _ = pipeline.ingest_and_process_document(dossier, cv_path, document_type="resume")

        # Verificar Python, FastAPI, PostgreSQL y experiencia; dejar Kubernetes pendiente; declarar Docker
        for sk in dossier.skills:
            lower = sk.name.lower()
            if lower in {"python", "fastapi", "postgresql"}:
                pipeline.review_candidate(
                    dossier,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    action="accept",
                    reviewer="qa_reviewer",
                    verify_with_evidence=True,
                )
            elif lower == "docker":
                pipeline.review_candidate(
                    dossier,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    action="accept",
                    reviewer="qa_reviewer",
                    verify_with_evidence=False,
                )

        for exp in dossier.experiences:
            pipeline.review_candidate(
                dossier,
                entity_type="experience",
                entity_id=exp.experience_id,
                action="accept",
                reviewer="qa_reviewer",
                verify_with_evidence=True,
            )

        dossier, _ = pipeline.save_dossier(dossier, bump="minor", notes="Estado controlado Inc 4")
        persisted_before = repo.dossier_path.read_text(encoding="utf-8")

        # Etapa 3.1 + 3.2
        job_dict = json.loads(sample_job_response_path.read_text(encoding="utf-8"))
        requirements = RequirementExtractor().extract(job_dict)
        loaded_dossier = repo.load()
        matching_report = MatchingEngine().match(
            requirements,
            loaded_dossier,
            job_identifier=job_dict["job_title"],
            company_name=job_dict["company"],
        )

        # Incremento 4: Tailor + FactChecker
        proposal = ResumeTailor().tailor(matching_report, loaded_dossier)
        audit_report = FactChecker().audit(proposal, loaded_dossier)

        assert audit_report.is_factually_clean is True
        assert audit_report.unsupported_count == 0
        assert audit_report.supported_count >= 4
        assert audit_report.pending_count >= 2  # Docker (DECLARED) + Kubernetes (PENDING_CONFIRMATION)

        by_skill = {
            r.claim_text.lower(): r
            for r in audit_report.claim_results
            if r.source_entity_type == "skill"
        }
        assert by_skill["python"].audit_status == FactAuditStatus.SUPPORTED
        assert by_skill["python"].evidences[0].source_hash_sha256 == source.file_hash_sha256
        assert by_skill["docker"].audit_status == FactAuditStatus.PENDING_CONFIRMATION
        assert by_skill["docker"].dossier_verification_state == VerificationState.DECLARED
        assert by_skill["kubernetes"].audit_status == FactAuditStatus.PENDING_CONFIRMATION
        assert by_skill["kubernetes"].dossier_verification_state == VerificationState.PENDING_CONFIRMATION

        # Brechas no cubiertas siguen reportadas
        assert any("redis" in g.title.lower() for g in proposal.unresolved_gaps)

        # Exportar auditoría dentro de tmp_path y confirmar inmutabilidad total del dossier
        audit_file = audit_report.save_json(out_dir / "fact_check_audit.json")
        assert audit_file.is_file() and audit_file.is_relative_to(tmp_path)
        assert repo.dossier_path.read_text(encoding="utf-8") == persisted_before
