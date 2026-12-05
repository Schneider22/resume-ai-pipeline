"""Pruebas de integración E2E del MVP completo de ResumeAI Pipeline (Incremento 6)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from docx import Document
import pytest

from config import Settings
from modules.ats_docx_builder import DocxDeliveryStatus, UnsupportedClaimsError
from modules.dossier_pipeline import MasterDossierPipeline
from modules.dossier_repository import MasterDossierRepository
from modules.extractor import TextExtractor
from modules.job_parser import JobParser
from modules.models import MasterDossier, VerificationState
from modules.orchestrator import ResumePipelineOrchestrator
from modules.resume_tailor import ClaimCategory, ResumeTailor, TailoredClaim, TailoredResumeProposal


def _create_synthetic_cv_docx(path: Path) -> Path:
    """Genera un CV sintético en DOCX compatible con CandidateExtractor."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_paragraph("Alex Mercer")
    doc.add_paragraph("Senior Python Engineer")
    doc.add_paragraph("alex.mercer@example.com")
    doc.add_paragraph("")

    doc.add_paragraph("EXPERIENCE")
    doc.add_paragraph("Company: CloudScale Tech")
    doc.add_paragraph("Position: Senior Python Engineer")
    doc.add_paragraph("Period: 2020-02 - 2024-11")
    doc.add_paragraph("- Design and implement scalable backend microservices using Python and FastAPI")
    doc.add_paragraph("- Build reliable PostgreSQL and SQL data pipelines on AWS infrastructure")
    doc.add_paragraph("Achievement: Reduced API latency by 45% across distributed Python microservices")
    doc.add_paragraph("")

    doc.add_paragraph("EDUCATION")
    doc.add_paragraph("Institution: Universidad Nacional de Ingenieria")
    doc.add_paragraph("Degree: Bachelor of Science in Computer Science")
    doc.add_paragraph("Period: 2013 - 2018")
    doc.add_paragraph("")

    doc.add_paragraph("CERTIFICATIONS")
    doc.add_paragraph("Name: AWS Certified Developer")
    doc.add_paragraph("Organization: Amazon Web Services")
    doc.add_paragraph("Date: 2023-05")
    doc.add_paragraph("")

    doc.add_paragraph("SKILLS")
    for skill_name in [
        "Python",
        "FastAPI",
        "PostgreSQL",
        "SQL",
        "Docker",
        "AWS",
        "REST APIs",
        "Microservices",
        "Git",
        "Redis",
    ]:
        doc.add_paragraph(f"- {skill_name}")

    doc.save(str(path))
    return path


def _build_ingested_and_reviewed_dossier(
    base_dir: Path,
    *,
    keep_redis_pending: bool = True,
) -> tuple[Path, MasterDossier]:
    """Ejecuta el flujo del Incremento 2 sobre un CV DOCX sintético con HITL."""
    cv_docx = _create_synthetic_cv_docx(base_dir / "synthetic_cv.docx")
    repo = MasterDossierRepository(data_dir=base_dir / "dossier_store")
    pipeline = MasterDossierPipeline(repository=repo)
    dossier = MasterDossier(dossier_id="dossier_e2e_alex", version="1.0.0")

    pipeline.ingest_and_process_document(dossier, cv_docx, document_type="resume")
    reconciliation = pipeline.run_reconciliation(dossier)
    assert reconciliation is not None

    if dossier.identity is not None:
        pipeline.review_candidate(dossier, "identity", "identity", "accept", "AuditorE2E")

    for exp in dossier.experiences:
        pipeline.review_candidate(dossier, "experience", exp.experience_id, "accept", "AuditorE2E")
        for ach in exp.achievements:
            pipeline.review_candidate(dossier, "experience", ach.achievement_id, "accept", "AuditorE2E")

    for edu in dossier.education:
        pipeline.review_candidate(dossier, "education", edu.education_id, "accept", "AuditorE2E")

    for cert in dossier.certifications:
        pipeline.review_candidate(dossier, "certification", cert.certification_id, "accept", "AuditorE2E")

    for sk in dossier.skills:
        if keep_redis_pending and sk.name == "Redis":
            assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION
            continue
        pipeline.review_candidate(dossier, "skill", sk.skill_id, "accept", "AuditorE2E")

    pipeline.save_dossier(dossier, bump="minor", notes="Revisión HITL sintética E2E")
    return repo.dossier_path, repo.load()


def _dir_snapshot(path: Path) -> list[str]:
    if not path.exists():
        return []
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


@pytest.mark.integration
class TestMvpEndToEnd:
    def test_e2e_from_docx_dossier_and_text_job_with_mocked_llm(
        self,
        tmp_path: Path,
        sample_job_path: Path,
        mock_llm_client: MagicMock,
        mock_env_vars: None,
    ) -> None:
        dossier_file, _ = _build_ingested_and_reviewed_dossier(tmp_path / "inc2")
        before_bytes = dossier_file.read_bytes()
        before_sha = hashlib.sha256(before_bytes).hexdigest()

        settings = Settings()
        settings.output_dir = tmp_path / "job_out"
        settings.logs_dir = tmp_path / "logs"
        settings.create_directories()
        mocked_job_parser = JobParser(settings=settings)
        mocked_job_parser.llm_client = mock_llm_client

        out_dir = tmp_path / "e2e_out"
        orchestrator = ResumePipelineOrchestrator(
            settings=settings,
            logs_dir=tmp_path / "logs",
            job_parser=mocked_job_parser,
        )

        result = orchestrator.run(
            job_path=sample_job_path,
            dossier_path=dossier_file,
            output_dir=out_dir,
            docx_filename="alex_mercer_tailored.docx",
        )

        assert mock_llm_client.generate.call_count == 1
        assert result.status == "success"
        assert result.is_deliverable is True
        assert result.docx_delivery_status == DocxDeliveryStatus.APPROVED_WITH_PENDING
        assert result.requirements_count > 0
        assert result.overall_match_score is not None and result.overall_match_score > 0
        assert result.unsupported_claims_count == 0
        assert result.pending_claims_count >= 1  # Redis conservado como pending_confirmation

        # Todos los artefactos generados en output_dir
        assert result.job_description_path and result.job_description_path.is_file()
        assert result.matching_report_json_path and result.matching_report_json_path.is_file()
        assert result.compatibility_report_md_path and result.compatibility_report_md_path.is_file()
        assert result.tailored_proposal_json_path and result.tailored_proposal_json_path.is_file()
        assert result.fact_check_audit_json_path and result.fact_check_audit_json_path.is_file()
        assert result.docx_path and result.docx_path.is_file()
        assert result.summary_path and result.summary_path.is_file()

        # Re-extracción real del DOCX ATS entregado
        extracted_docx = TextExtractor().extract(result.docx_path)
        assert "Alex Mercer" in extracted_docx
        assert "CloudScale Tech" in extracted_docx
        assert "Reduced API latency by 45%" in extracted_docx
        assert "Python" in extracted_docx

        # El informe de compatibilidad mantiene referencias trazables
        compat_md = result.compatibility_report_md_path.read_text(encoding="utf-8")
        assert "Senior Python Engineer" in compat_md
        assert "synthetic_cv.docx" in compat_md

        # El dossier permaneció estrictamente inmutable byte a byte
        after_bytes = dossier_file.read_bytes()
        assert hashlib.sha256(after_bytes).hexdigest() == before_sha
        assert result.dossier_hash_before == result.dossier_hash_after

    def test_e2e_offline_json_job_zero_match_gap_job(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        dossier_file, _ = _build_ingested_and_reviewed_dossier(tmp_path / "inc2_zero", keep_redis_pending=False)
        zero_match_job = tmp_path / "cobol_job.json"
        zero_match_job.write_text(
            json.dumps(
                {
                    "job_title": "Mainframe COBOL Architect",
                    "company": "LegacyBank Corp",
                    "location": "On-site",
                    "employment_type": "Full-Time",
                    "experience_level": "",
                    "industry": "Banking",
                    "summary": "Maintain critical mainframe COBOL batch systems and DB2 z/OS workloads.",
                    "responsibilities": [],
                    "required_skills": ["COBOL", "JCL", "CICS", "Mainframe"],
                    "preferred_skills": ["Assembler"],
                    "required_tools": ["IBM z/OS", "DB2"],
                    "soft_skills": [],
                    "education": [],
                    "languages": [],
                    "certifications": [],
                    "keywords": ["COBOL", "JCL", "CICS", "Mainframe", "IBM z/OS", "DB2"],
                }
            ),
            encoding="utf-8",
        )

        orchestrator = ResumePipelineOrchestrator(logs_dir=tmp_path / "logs")
        out_dir = tmp_path / "out_zero_match"
        result = orchestrator.run(
            job_path=zero_match_job,
            dossier_path=dossier_file,
            output_dir=out_dir,
        )

        assert result.status == "success"
        assert result.overall_match_score == 0.0
        assert result.fulfillment_summary.get("No demostrado", 0) == result.requirements_count
        assert result.is_deliverable is True
        assert result.docx_delivery_status == DocxDeliveryStatus.APPROVED

        # Brechas explícitas y cero alucinaciones de habilidades no poseídas
        compat_md = result.compatibility_report_md_path.read_text(encoding="utf-8")
        assert "COBOL" in compat_md
        extracted_docx = TextExtractor().extract(result.docx_path)
        assert "COBOL" not in extracted_docx
        assert "CICS" not in extracted_docx

    def test_e2e_pending_filtering_only_verified_produces_strict_approved_docx(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        dossier_file, _ = _build_ingested_and_reviewed_dossier(tmp_path / "inc2_pending", keep_redis_pending=True)
        orchestrator = ResumePipelineOrchestrator(logs_dir=tmp_path / "logs")

        # 1) Modo estricto sin filtrar pendientes -> bloqueado limpiamente
        blocked = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=dossier_file,
            output_dir=tmp_path / "out_strict_blocked",
            require_all_verified=True,
            raise_on_error=False,
        )
        assert blocked.status == "blocked_fact_check"
        assert blocked.is_deliverable is False
        assert blocked.pending_claims_count >= 1
        assert list((tmp_path / "out_strict_blocked").glob("*.docx")) == []

        # 2) Filtrando only_verified + require_all_verified -> entrega limpia APPROVED
        strict_ok = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=dossier_file,
            output_dir=tmp_path / "out_strict_only_verified",
            only_verified=True,
            require_all_verified=True,
        )
        assert strict_ok.status == "success"
        assert strict_ok.is_deliverable is True
        assert strict_ok.pending_claims_count == 0
        assert strict_ok.docx_delivery_status == DocxDeliveryStatus.APPROVED

    def test_e2e_blocks_unsupported_altered_claim_before_docx_emission(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        dossier_file, _ = _build_ingested_and_reviewed_dossier(tmp_path / "inc2_tamper", keep_redis_pending=False)

        class TamperedTailor(ResumeTailor):
            def tailor(self, *args: Any, **kwargs: Any) -> TailoredResumeProposal:
                proposal = super().tailor(*args, **kwargs)
                claims = list(proposal.claims_index)
                claims.append(
                    TailoredClaim(
                        claim_id="claim_hallucinated",
                        category=ClaimCategory.SKILL,
                        text="Quantum Kubernetes Architect",
                        source_entity_id="sk_nonexistent_999",
                        source_entity_type="skill",
                    )
                )
                return proposal.model_copy(
                    update={
                        "claims_index": claims,
                    }
                )

        out_dir = tmp_path / "out_tampered"
        orchestrator = ResumePipelineOrchestrator(
            logs_dir=tmp_path / "logs",
            resume_tailor=TamperedTailor(),
        )

        with pytest.raises(UnsupportedClaimsError):
            orchestrator.run(
                job_path=sample_job_response_path,
                dossier_path=dossier_file,
                output_dir=out_dir,
                docx_filename="never_delivered.docx",
                raise_on_error=True,
            )

        assert list(out_dir.glob("*.docx")) == []
        summary = ResumePipelineOrchestrator.load_summary(out_dir)
        assert summary.status == "blocked_fact_check"
        assert summary.is_deliverable is False
        assert summary.unsupported_claims_count == 1
        assert summary.fact_check_audit_json_path and summary.fact_check_audit_json_path.is_file()

    def test_e2e_idempotent_repeated_runs_and_repo_isolation(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        repo_root = Path(__file__).resolve().parent.parent.parent
        snap_data_before = _dir_snapshot(repo_root / "data")
        snap_output_before = _dir_snapshot(repo_root / "output")
        snap_logs_before = _dir_snapshot(repo_root / "logs")

        dossier_file, _ = _build_ingested_and_reviewed_dossier(tmp_path / "inc2_idem", keep_redis_pending=True)
        orchestrator = ResumePipelineOrchestrator(logs_dir=tmp_path / "logs")

        run1 = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=dossier_file,
            output_dir=tmp_path / "run_1",
            docx_filename="cv_out.docx",
        )
        run2 = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=dossier_file,
            output_dir=tmp_path / "run_2",
            docx_filename="cv_out.docx",
        )

        assert run1.status == "success" and run2.status == "success"
        assert run1.overall_match_score == run2.overall_match_score
        assert run1.fulfillment_summary == run2.fulfillment_summary
        assert run1.supported_claims_count == run2.supported_claims_count
        assert run1.pending_claims_count == run2.pending_claims_count
        assert run1.dossier_hash_before == run1.dossier_hash_after == run2.dossier_hash_after

        # Aislamiento estricto respecto al repositorio
        assert _dir_snapshot(repo_root / "data") == snap_data_before
        assert _dir_snapshot(repo_root / "output") == snap_output_before
        assert _dir_snapshot(repo_root / "logs") == snap_logs_before
