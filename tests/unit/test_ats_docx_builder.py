"""Pruebas unitarias para AtsDocxBuilder (modules.ats_docx_builder)."""

from __future__ import annotations

from pathlib import Path
from docx import Document
import pytest

from config import Settings
from modules.ats_docx_builder import (
    AtsDocxBuilder,
    DocxBuildResult,
    DocxDeliveryStatus,
    UnsupportedClaimsError,
    build_safe_docx_filename,
)
from modules.extractor import TextExtractor
from modules.matching_engine import MatchingEngine
from modules.models import (
    Achievement,
    Certification,
    DocumentSource,
    Education,
    Evidence,
    JobRequirement,
    MasterDossier,
    ProfessionalIdentity,
    Project,
    RequirementCategory,
    RequirementPriority,
    Skill,
    WorkExperience,
)
from modules.resume_tailor import ClaimCategory, ResumeTailor, TailoredClaim


def _build_verified_dossier(*, with_pending_skill: bool = False) -> MasterDossier:
    dossier = MasterDossier(dossier_id="dossier_docx_01", version="1.0.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="cv_alex.pdf",
            file_hash_sha256="hash_cv_alex_01",
            page_count=2,
        )
    )
    dossier.add_source(
        DocumentSource(
            document_id="doc_cert",
            filename="aws_cert.pdf",
            file_hash_sha256="hash_aws_cert_02",
            page_count=1,
            document_type="certificate",
        )
    )

    ident = ProfessionalIdentity(
        full_name="Alex Mercer",
        professional_headline="Senior Data Engineer",
        primary_summary="Data Engineer specialized in ETL pipelines and AWS.",
        email="alex.mercer@example.com",
        phone="+1 555-0199",
        location="Bogotá, Colombia",
        linkedin="linkedin.com/in/alexmercer",
    )
    ident.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Alex Mercer Senior Data Engineer"))
    ident.traceability.verify(validated_by="Auditor")
    dossier.set_identity(ident)

    ach = Achievement(
        achievement_id="ach_1",
        description="Reduced Spark batch latency by 40%",
        quantifiable_result="40% faster",
        technologies=["Python", "Apache Spark"],
    )
    ach.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Reduced Spark batch latency by 40%"))
    ach.traceability.verify(validated_by="Auditor")

    exp = WorkExperience(
        experience_id="exp_1",
        company="Acme Cloud Corp",
        position="Senior Data Engineer",
        start_date="2020-02",
        end_date="2024-11",
        location="Remote",
        responsibilities=["Design scalable Python ETL pipelines"],
        achievements=[ach],
        technologies_used=["Python", "AWS Glue"],
    )
    exp.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Senior Data Engineer at Acme Cloud Corp"))
    exp.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp)

    sk_py = Skill(skill_id="sk_py", name="Python", years_of_experience=5.0)
    sk_py.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python 5 years"))
    sk_py.traceability.verify(validated_by="Auditor")
    dossier.add_skill(sk_py)

    if with_pending_skill:
        sk_tf = Skill(skill_id="sk_tf", name="Terraform")
        sk_tf.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Terraform mention"))
        dossier.add_skill(sk_tf)

    edu = Education(
        education_id="edu_1",
        institution="Central University",
        degree="B.S. in Computer Science",
        start_date="2013-01",
        end_date="2017-12",
    )
    edu.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="B.S. in Computer Science"))
    edu.traceability.verify(validated_by="Auditor")
    dossier.add_education(edu)

    cert = Certification(
        certification_id="cert_1",
        name="AWS Certified Data Engineer",
        issuing_organization="Amazon Web Services",
        issue_date="2023-05",
        credential_id="AWS-DE-9981",
    )
    cert.traceability.add_evidence(Evidence(document_id="doc_cert", excerpt="AWS Certified Data Engineer"))
    cert.traceability.verify(validated_by="Auditor")
    dossier.add_certification(cert)

    prj = Project(
        project_id="prj_1",
        name="Lakehouse Streaming Platform",
        description="Real-time ingestion workflow built on AWS",
        role="Lead Engineer",
        technologies=["Python"],
        results="Processed 2M events/day",
    )
    prj.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Lakehouse Streaming Platform"))
    prj.traceability.verify(validated_by="Auditor")
    dossier.add_project(prj)

    return dossier


def _build_proposal(dossier: MasterDossier):
    reqs = [
        JobRequirement(
            requirement_id="req_py",
            raw_text="Python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="req_etl",
            raw_text="Design scalable Python ETL pipelines",
            category=RequirementCategory.ROLE_RESPONSIBILITY,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="req_missing",
            raw_text="Snowflake",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.PREFERRED,
        ),
    ]
    report = MatchingEngine().match(reqs, dossier, job_identifier="Senior Data Engineer")
    return ResumeTailor().tailor(report, dossier)


@pytest.mark.unit
class TestAtsDocxBuilder:
    """Pruebas unitarias de generación ATS, auditoría y seguridad de salida."""

    def test_build_generates_ats_friendly_docx_and_preserves_facts(self, tmp_path: Path) -> None:
        dossier = _build_verified_dossier()
        proposal = _build_proposal(dossier)
        out_dir = tmp_path / "custom_out"

        builder = AtsDocxBuilder(output_dir=out_dir)
        result = builder.build(proposal, dossier, save_audit_report=True)

        assert isinstance(result, DocxBuildResult)
        assert result.is_deliverable is True
        assert result.delivery_status == DocxDeliveryStatus.APPROVED
        assert result.output_path is not None and result.output_path.is_file()
        assert result.output_path.parent == out_dir
        assert result.output_path.suffix == ".docx"
        assert result.content_sha256 is not None
        assert result.unresolved_gaps_count == len(proposal.unresolved_gaps)
        assert (out_dir / f"{result.output_path.stem}_fact_audit.json").is_file()

        # Verificar estructura interna ATS del DOCX
        doc = Document(str(result.output_path))
        assert len(doc.tables) == 0
        assert len(doc.inline_shapes) == 0
        assert "txbxContent" not in doc.element.body.xml
        style_names = {p.style.name for p in doc.paragraphs}
        assert {"Title", "Heading 1", "Heading 2", "Normal", "List Bullet"} <= style_names

        # Verificar lectura limpia y preservación exacta mediante TextExtractor
        extracted = TextExtractor().extract(result.output_path)
        for expected_fragment in (
            "Alex Mercer",
            "Senior Data Engineer",
            "Acme Cloud Corp",
            "2020-02 - 2024-11",
            "B.S. in Computer Science",
            "2013-01 - 2017-12",
            "AWS Certified Data Engineer",
            "AWS-DE-9981",
            "Lakehouse Streaming Platform",
            "Reduced Spark batch latency by 40%",
        ):
            assert expected_fragment in extracted

    def test_safe_filenames_and_configurable_output_dir(
        self, tmp_path: Path, mock_env_vars: None
    ) -> None:
        dossier = _build_verified_dossier()
        proposal = _build_proposal(dossier)

        safe_default = build_safe_docx_filename(proposal)
        assert safe_default == "cv_alex_mercer_senior_data_engineer.docx"
        assert build_safe_docx_filename(proposal, custom_filename="CON.docx") == "resume.docx"
        assert (
            build_safe_docx_filename(proposal, custom_filename="CV Final: Data Eng!.docx")
            == "cv_final_data_eng.docx"
        )

        with pytest.raises(ValueError):
            build_safe_docx_filename(proposal, custom_filename="../evil.docx")
        with pytest.raises(ValueError):
            build_safe_docx_filename(proposal, custom_filename="   ")

        settings = Settings()
        settings.output_dir = tmp_path / "settings_out"
        override_dir = tmp_path / "override_out"

        builder = AtsDocxBuilder(settings=settings)
        res = builder.build(proposal, dossier, output_dir=override_dir, filename="Perfil Final.docx")
        assert res.output_path == override_dir / "perfil_final.docx"
        assert res.output_path.is_file()

    def test_blocks_unsupported_claims_and_does_not_write_file(self, tmp_path: Path) -> None:
        dossier = _build_verified_dossier()
        proposal = _build_proposal(dossier)
        out_dir = tmp_path / "blocked_out"

        # Inyectar afirmación inventada y alterar fecha
        tampered_exp = proposal.experiences[0].model_copy(update={"start_date": "2015-01"})
        fabricated = TailoredClaim(
            claim_id="clm_fake",
            category=ClaimCategory.SKILL,
            text="Invented Quantum Rust Framework",
            source_entity_type=None,
            source_entity_id=None,
        )
        tampered_proposal = proposal.model_copy(
            update={
                "experiences": [tampered_exp],
                "claims_index": [*proposal.claims_index, fabricated],
            }
        )

        builder = AtsDocxBuilder(output_dir=out_dir)
        with pytest.raises(UnsupportedClaimsError) as exc_info:
            builder.build(tampered_proposal, dossier)

        assert exc_info.value.audit_report.is_factually_clean is False
        assert not out_dir.exists() or list(out_dir.glob("*.docx")) == []

        # Modo sin excepción: retorna resultado BLOQUEADO_NO_APTO y tampoco escribe DOCX
        blocked_res = builder.build(tampered_proposal, dossier, raise_on_block=False)
        assert blocked_res.is_deliverable is False
        assert blocked_res.delivery_status == DocxDeliveryStatus.BLOCKED_UNFIT
        assert blocked_res.output_path is None
        assert list(out_dir.glob("*.docx")) == [] if out_dir.exists() else True

        # Modo auditoría explícita sin bloqueo: emite archivo marcado como NO APTO
        unfit_res = builder.build(
            tampered_proposal, dossier, block_on_unsupported=False, filename="unfit_preview.docx"
        )
        assert unfit_res.is_deliverable is False
        assert unfit_res.delivery_status == DocxDeliveryStatus.UNFIT_WARNING
        assert unfit_res.output_path is not None and unfit_res.output_path.is_file()

    def test_pending_claims_handling_with_require_all_verified(self, tmp_path: Path) -> None:
        dossier = _build_verified_dossier(with_pending_skill=True)
        proposal = _build_proposal(dossier)
        builder = AtsDocxBuilder(output_dir=tmp_path / "pending_out")

        # Permitido por defecto con advertencia explícita de pendientes
        res_warn = builder.build(proposal, dossier)
        assert res_warn.is_deliverable is True
        assert res_warn.delivery_status == DocxDeliveryStatus.APPROVED_WITH_PENDING
        assert any("pendiente" in w.lower() for w in res_warn.warnings)

        # Bloqueado si se exige verificación total previa
        with pytest.raises(UnsupportedClaimsError):
            builder.build(proposal, dossier, require_all_verified=True)

    def test_invalid_or_mismatched_inputs_raise_value_error(self, tmp_path: Path) -> None:
        dossier = _build_verified_dossier()
        proposal = _build_proposal(dossier)
        other_dossier = MasterDossier(dossier_id="other_id")
        builder = AtsDocxBuilder(output_dir=tmp_path / "err_out")

        with pytest.raises(ValueError):
            builder.build(None, dossier)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            builder.build(proposal, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            builder.build(proposal, other_dossier)

        # Mutar dossier tras generar propuesta invalida el hash de integridad
        stale_proposal = proposal.model_copy(update={"dossier_content_hash": "deadbeef" * 8})
        with pytest.raises(ValueError, match="hash del MasterDossier"):
            builder.build(stale_proposal, dossier)
