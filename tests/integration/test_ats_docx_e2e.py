"""Pruebas de integración E2E desde MasterDossier + Matching + Tailor + FactChecker hasta DOCX ATS."""

from __future__ import annotations

import json
from pathlib import Path
from docx import Document
import pytest

from modules.ats_docx_builder import AtsDocxBuilder, DocxDeliveryStatus
from modules.dossier_pipeline import MasterDossierPipeline
from modules.dossier_repository import MasterDossierRepository
from modules.extractor import TextExtractor
from modules.matching_engine import MatchingEngine
from modules.requirement_extractor import RequirementExtractor
from modules.resume_tailor import ResumeTailor


def _create_synthetic_source_cv(file_path: Path) -> Path:
    doc = Document()
    doc.add_heading("SOPHIA REYES", level=1)
    doc.add_paragraph("Senior Python Engineer")
    doc.add_paragraph("sophia.reyes@example.com")

    doc.add_heading("EXPERIENCIA LABORAL", level=2)
    doc.add_paragraph("Position: Senior Python Engineer")
    doc.add_paragraph("Company: Atlas Systems")
    doc.add_paragraph("Period: 2020-01 - 2024-10")
    doc.add_paragraph("- Design and implement scalable backend microservices using Python and FastAPI")
    doc.add_paragraph("- Build reliable data processing pipelines on PostgreSQL")
    doc.add_paragraph("Achievement: Reduced API p95 latency by 35% in Python services")

    doc.add_heading("HABILIDADES", level=2)
    doc.add_paragraph("- Python")
    doc.add_paragraph("- FastAPI")
    doc.add_paragraph("- PostgreSQL")
    doc.add_paragraph("- Docker")

    doc.save(file_path)
    return file_path


@pytest.mark.integration
class TestAtsDocxBuilderE2E:
    """Integración completa de extremo a extremo aislada en tmp_path."""

    def test_e2e_pipeline_to_verified_ats_docx_generation(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        data_dir = tmp_path / "data"
        out_dir = tmp_path / "output"
        source_cv = _create_synthetic_source_cv(tmp_path / "sophia_cv.docx")

        repo = MasterDossierRepository(data_dir=data_dir)
        pipeline = MasterDossierPipeline(repository=repo)
        dossier = repo.create_dossier(dossier_id="dossier_inc5_e2e")
        pipeline.ingest_and_process_document(dossier, source_cv, document_type="resume")

        if dossier.identity is not None:
            pipeline.review_candidate(
                dossier,
                entity_type="identity",
                entity_id=dossier.dossier_id,
                action="accept",
                reviewer="qa_auditor",
                verify_with_evidence=True,
            )
        for sk in dossier.skills:
            pipeline.review_candidate(
                dossier,
                entity_type="skill",
                entity_id=sk.skill_id,
                action="accept",
                reviewer="qa_auditor",
                verify_with_evidence=True,
            )
        for exp in dossier.experiences:
            pipeline.review_candidate(
                dossier,
                entity_type="experience",
                entity_id=exp.experience_id,
                action="accept",
                reviewer="qa_auditor",
                verify_with_evidence=True,
            )
            for ach in exp.achievements:
                pipeline.review_candidate(
                    dossier,
                    entity_type="experience",
                    entity_id=ach.achievement_id,
                    action="accept",
                    reviewer="qa_auditor",
                    verify_with_evidence=True,
                )

        dossier, _ = pipeline.save_dossier(dossier, bump="minor", notes="Validación Inc 5 E2E")
        dossier_before = repo.dossier_path.read_text(encoding="utf-8")

        # Incremento 3.1 + 3.2 + 4 + 5
        job_dict = json.loads(sample_job_response_path.read_text(encoding="utf-8"))
        requirements = RequirementExtractor().extract(job_dict)
        loaded_dossier = repo.load()

        matching_report = MatchingEngine().match(
            requirements,
            loaded_dossier,
            job_identifier=job_dict["job_title"],
            company_name=job_dict["company"],
        )
        proposal = ResumeTailor().tailor(matching_report, loaded_dossier, only_verified=True)

        builder = AtsDocxBuilder(output_dir=out_dir)
        build_result = builder.build(proposal, loaded_dossier, save_audit_report=True)

        assert build_result.is_deliverable is True
        assert build_result.delivery_status == DocxDeliveryStatus.APPROVED
        assert build_result.output_path is not None
        assert build_result.output_path.is_relative_to(tmp_path)
        assert build_result.output_path.is_file()
        assert build_result.fact_check_report.is_factually_clean is True
        assert build_result.fact_check_report.unsupported_count == 0
        assert build_result.unresolved_gaps_count >= 1

        # Re-lectura completa desde disco verificando legibilidad ATS
        extracted_text = TextExtractor().extract(build_result.output_path)
        assert "Senior Python Engineer" in extracted_text
        assert "Atlas Systems" in extracted_text
        assert "2020-01 - 2024-10" in extracted_text
        assert "Python" in extracted_text
        assert "FastAPI" in extracted_text
        assert "PostgreSQL" in extracted_text

        # Verificar que el dossier original permanece intacto en disco
        assert repo.dossier_path.read_text(encoding="utf-8") == dossier_before
