"""Pruebas de integración E2E para el flujo Incremento 2 + 3.1 + 3.2."""

from __future__ import annotations

import json
from pathlib import Path
from docx import Document
import pytest

from modules.compatibility_report import CompatibilityReportGenerator
from modules.dossier_pipeline import MasterDossierPipeline
from modules.dossier_repository import MasterDossierRepository
from modules.matching_engine import FulfillmentStatus, MatchingEngine, classify_fulfillment
from modules.models import VerificationState
from modules.requirement_extractor import RequirementExtractor


def _build_synthetic_cv_docx(file_path: Path) -> Path:
    doc = Document()
    doc.add_heading("LAURA MARTINEZ", level=1)
    doc.add_paragraph("Senior Python & Data Engineer | laura@example.com")

    doc.add_heading("EXPERIENCIA LABORAL", level=2)
    doc.add_paragraph("Position: Senior Python Engineer")
    doc.add_paragraph("Company: Acme Cloud Systems")
    doc.add_paragraph("Start: 2020-01")
    doc.add_paragraph("End: 2024-12")
    doc.add_paragraph(
        "Responsibilities: Build scalable REST APIs, distributed backends with Python, FastAPI and PostgreSQL; "
        "containerize workloads using Docker."
    )

    doc.add_heading("HABILIDADES", level=2)
    doc.add_paragraph("- Python")
    doc.add_paragraph("- PostgreSQL")
    doc.add_paragraph("- FastAPI")
    doc.add_paragraph("- Docker")
    doc.add_paragraph("- Kubernetes")
    doc.add_paragraph("- GraphQL")

    doc.add_heading("CERTIFICACIONES", level=2)
    doc.add_paragraph("Name: AWS Certified Developer Associate")
    doc.add_paragraph("Organization: Amazon Web Services")
    doc.add_paragraph("Date: 2023-06")

    doc.save(file_path)
    return file_path


@pytest.mark.integration
class TestMatchingRetrievalE2E:
    """Pruebas de integración desde ingesta/revisión hasta matching e informe trazable."""

    def test_e2e_dossier_pipeline_to_matching_and_traceable_reports(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        data_dir = tmp_path / "data"
        out_dir = tmp_path / "output"
        cv_path = _build_synthetic_cv_docx(tmp_path / "laura_cv.docx")

        repo = MasterDossierRepository(data_dir=data_dir)
        pipeline = MasterDossierPipeline(repository=repo)
        dossier = repo.create_dossier(dossier_id="dossier_inc32_e2e")

        source, _ = pipeline.ingest_and_process_document(dossier, cv_path, document_type="resume")

        # Confirmar humanamente habilidades clave como VERIFIED, dejar al menos una PENDING y rechazar otra
        for sk in dossier.skills:
            if sk.name.lower() in {"python", "postgresql", "fastapi", "docker"}:
                pipeline.review_candidate(
                    dossier,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    action="accept",
                    reviewer="qa_human",
                    verify_with_evidence=True,
                )
            elif sk.name.lower() == "kubernetes":
                # Dejar Kubernetes en PENDING_CONFIRMATION explícitamente
                assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION
            elif sk.name.lower() == "graphql":
                pipeline.review_candidate(
                    dossier,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    action="reject",
                    reviewer="qa_human",
                    notes="Sin evidencia demostrable",
                )

        for exp in dossier.experiences:
            pipeline.review_candidate(
                dossier,
                entity_type="experience",
                entity_id=exp.experience_id,
                action="accept",
                reviewer="qa_human",
                verify_with_evidence=True,
            )

        dossier, _ = pipeline.save_dossier(dossier, bump="minor", notes="Aprobación parcial para matching")
        dossier_json_before = repo.dossier_path.read_text(encoding="utf-8")

        # Extraer requisitos desde el fixture real de JobParser (Etapa 3.1)
        job_dict = json.loads(sample_job_response_path.read_text(encoding="utf-8"))
        requirements = RequirementExtractor().extract(job_dict)

        # Ejecutar Etapa 3.2 (Matching & Retrieval)
        reloaded_dossier = repo.load()
        engine = MatchingEngine()
        report = engine.match(
            requirements,
            reloaded_dossier,
            job_identifier=job_dict["job_title"],
            company_name=job_dict["company"],
        )

        # Verificar que el dossier persistido y en memoria NO fue mutado ni promovido automáticamente
        assert repo.dossier_path.read_text(encoding="utf-8") == dossier_json_before
        k8s_skill = next(s for s in repo.load().skills if s.name.lower() == "kubernetes")
        assert k8s_skill.traceability.status == VerificationState.PENDING_CONFIRMATION

        # Verificar resultados esperados sobre sample_job_response.json
        by_raw = {m.raw_requirement_text.lower(): m for m in report.requirement_matches}
        assert classify_fulfillment(by_raw["python"]) == FulfillmentStatus.FULFILLED
        assert classify_fulfillment(by_raw["postgresql"]) == FulfillmentStatus.FULFILLED
        assert by_raw["python"].matched_entities[0].evidences[0].document_id == source.document_id
        assert by_raw["python"].matched_entities[0].evidences[0].source_hash_sha256 == source.file_hash_sha256
        assert by_raw["kubernetes"].effective_verification_state == VerificationState.PENDING_CONFIRMATION
        assert classify_fulfillment(by_raw["kubernetes"]) == FulfillmentStatus.PARTIAL
        assert classify_fulfillment(by_raw["graphql"]) == FulfillmentStatus.NOT_DEMONSTRATED
        assert classify_fulfillment(by_raw["redis"]) == FulfillmentStatus.NOT_DEMONSTRATED

        # Exportar informes JSON y Markdown trazables dentro de tmp_path
        reporter = CompatibilityReportGenerator()
        json_out = reporter.save_json(report, out_dir / "matching_report.json")
        md_out = reporter.save_markdown(report, out_dir / "compatibility_report.md")

        assert json_out.is_file() and json_out.is_relative_to(tmp_path)
        assert md_out.is_file() and md_out.is_relative_to(tmp_path)

        exported = json.loads(json_out.read_text(encoding="utf-8"))
        assert exported["summary"]["fulfillment_counts"]["Cumplido"] >= 2
        assert exported["summary"]["fulfillment_counts"]["Parcialmente cumplido"] >= 1
        assert "laura_cv.docx" in md_out.read_text(encoding="utf-8")
