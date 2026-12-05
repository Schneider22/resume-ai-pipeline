"""Pruebas unitarias para ResumeTailor (modules.resume_tailor)."""

from __future__ import annotations

import pytest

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
    VerificationState,
    WorkExperience,
)
from modules.resume_tailor import ResumeTailor, TailoredResumeProposal


def _build_synthetic_dossier() -> MasterDossier:
    dossier = MasterDossier(dossier_id="dossier_tailor_01", version="1.0.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="cv_alex.pdf",
            file_hash_sha256="sha256_alex_cv",
            page_count=2,
        )
    )
    dossier.add_source(
        DocumentSource(
            document_id="doc_cert",
            filename="aws_cert.pdf",
            file_hash_sha256="sha256_aws_cert",
            page_count=1,
            document_type="certificate",
        )
    )

    ident = ProfessionalIdentity(
        full_name="Alex Mercer",
        professional_headline="Senior Data Engineer",
        primary_summary="Data Engineer specialized in distributed ETL pipelines.",
    )
    ident.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Alex Mercer - Senior Data Engineer"))
    ident.traceability.verify(validated_by="Auditor")
    dossier.set_identity(ident)

    # Experiencia 1 (menos relevante, más antigua, VERIFIED)
    exp_old = WorkExperience(
        experience_id="exp_old",
        company="Legacy Retail Co",
        position="IT Support Analyst",
        start_date="2018-01",
        end_date="2019-12",
        responsibilities=["Maintain internal helpdesk tickets"],
        technologies_used=["Bash"],
    )
    exp_old.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="IT Support Analyst 2018-2019"))
    exp_old.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp_old)

    # Experiencia 2 (alta relevancia para vacante, VERIFIED)
    ach_etl = Achievement(
        achievement_id="ach_etl",
        description="Reduced pipeline latency by 40% using PySpark",
        quantifiable_result="40% latency reduction",
        technologies=["Python", "Apache Spark"],
    )
    ach_etl.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Reduced pipeline latency by 40%"))
    ach_etl.traceability.verify(validated_by="Auditor")

    exp_data = WorkExperience(
        experience_id="exp_data",
        company="Acme Cloud Corp",
        position="Senior Data Engineer",
        start_date="2020-02",
        end_date="2024-11",
        responsibilities=[
            "Document internal wiki pages",
            "Design scalable Python ETL pipelines on AWS",
        ],
        achievements=[ach_etl],
        technologies_used=["Bash", "Python", "AWS Glue"],
    )
    exp_data.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Senior Data Engineer at Acme Cloud Corp"))
    exp_data.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp_data)

    # Habilidades con estados mixtos
    sk_py = Skill(skill_id="sk_py", name="Python", years_of_experience=5.0)
    sk_py.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python 5 years"))
    sk_py.traceability.verify(validated_by="Auditor")
    dossier.add_skill(sk_py)

    sk_k8s = Skill(skill_id="sk_k8s", name="k8s")
    sk_k8s.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="k8s deployments"))
    sk_k8s.traceability.verify(validated_by="Auditor")
    dossier.add_skill(sk_k8s)

    sk_decl = Skill(skill_id="sk_sql", name="SQL")
    sk_decl.traceability.declare(declared_by="Candidato")
    dossier.add_skill(sk_decl)

    sk_pend = Skill(skill_id="sk_tf", name="Terraform")
    sk_pend.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Terraform basics"))
    dossier.add_skill(sk_pend)

    sk_rej = Skill(skill_id="sk_go", name="Go")
    sk_rej.traceability.mark_not_demonstrated(notes="Rechazado")
    dossier.add_skill(sk_rej)

    cert = Certification(
        certification_id="cert_aws",
        name="AWS Certified Data Engineer",
        issuing_organization="Amazon Web Services",
        issue_date="2023-05",
    )
    cert.traceability.add_evidence(Evidence(document_id="doc_cert", excerpt="AWS Certified Data Engineer"))
    cert.traceability.verify(validated_by="Auditor")
    dossier.add_certification(cert)

    edu = Education(
        education_id="edu_cs",
        institution="Central University",
        degree="B.S. in Computer Science",
        start_date="2013-01",
        end_date="2017-12",
    )
    edu.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="B.S. Computer Science"))
    edu.traceability.verify(validated_by="Auditor")
    dossier.add_education(edu)

    prj = Project(
        project_id="prj_lake",
        name="Cloud Data Lakehouse",
        description="Built Lakehouse ingestion workflows with Python",
        technologies=["Bash", "Python"],
    )
    prj.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Cloud Data Lakehouse"))
    prj.traceability.verify(validated_by="Auditor")
    dossier.add_project(prj)

    return dossier


def _build_requirements() -> list[JobRequirement]:
    return [
        JobRequirement(
            requirement_id="req_py",
            raw_text="Python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="req_k8s",
            raw_text="Kubernetes",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="req_resp",
            raw_text="Design scalable Python ETL pipelines on AWS",
            category=RequirementCategory.ROLE_RESPONSIBILITY,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="req_cert",
            raw_text="AWS Certified Data Engineer",
            category=RequirementCategory.CERTIFICATION,
            priority=RequirementPriority.PREFERRED,
        ),
        JobRequirement(
            requirement_id="req_missing",
            raw_text="Snowflake",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.MANDATORY,
        ),
    ]


@pytest.mark.unit
class TestResumeTailor:
    """Pruebas unitarias para adaptación curricular trazable y optimización ATS."""

    def test_tailor_prioritizes_relevant_facts_preserves_dates_and_optimizes_ats(self) -> None:
        dossier = _build_synthetic_dossier()
        before_json = dossier.model_dump_json()
        reqs = _build_requirements()

        report = MatchingEngine().match(
            reqs, dossier, job_identifier="Senior Data Engineer", company_name="Globant"
        )
        proposal = ResumeTailor().tailor(report, dossier)

        assert isinstance(proposal, TailoredResumeProposal)
        # No muta el dossier
        assert dossier.model_dump_json() == before_json

        # Priorización: exp_data (relevante) aparece antes que exp_old
        assert [e.experience_id for e in proposal.experiences] == ["exp_data", "exp_old"]
        top_exp = proposal.experiences[0]
        assert top_exp.company == "Acme Cloud Corp"
        assert top_exp.position == "Senior Data Engineer"
        assert top_exp.start_date == "2020-02"
        assert top_exp.end_date == "2024-11"

        # Responsabilidad relevante priorizada al inicio dentro de exp_data
        assert "Python ETL pipelines" in top_exp.responsibilities[0].text
        # Tecnologías relevantes primero
        assert top_exp.technologies_used[0] == "Python"

        # Optimización ATS en alias sin alterar el hecho original ni inventar competencias
        skill_by_id = {s.skill_id: s for s in proposal.skills}
        assert skill_by_id["sk_k8s"].original_name == "k8s"
        assert skill_by_id["sk_k8s"].ats_display_name == "k8s (Kubernetes)"
        assert "sk_go" not in skill_by_id  # NOT_DEMONSTRATED excluido

        # Estados de verificación no promovidos automáticamente
        assert skill_by_id["sk_sql"].verification_status == VerificationState.DECLARED
        assert skill_by_id["sk_tf"].verification_status == VerificationState.PENDING_CONFIRMATION

        # Brechas conservadas sin ocultarse y ausencia de Snowflake en ATS keywords
        assert any(g.requirement_id == "req_missing" for g in proposal.unresolved_gaps)
        assert "Snowflake" not in proposal.ats_keywords_included
        assert "Python" in proposal.ats_keywords_included

        # Trazabilidad documental en afirmaciones
        assert top_exp.evidences[0].source_filename == "cv_alex.pdf"
        assert proposal.claims_index

    def test_tailor_only_verified_excludes_declared_and_pending(self) -> None:
        dossier = _build_synthetic_dossier()
        reqs = _build_requirements()
        report = MatchingEngine().match(reqs, dossier, job_identifier="Senior Data Engineer")

        strict_proposal = ResumeTailor().tailor(report, dossier, only_verified=True)
        skill_ids = {s.skill_id for s in strict_proposal.skills}

        assert "sk_py" in skill_ids
        assert "sk_k8s" in skill_ids
        assert "sk_sql" not in skill_ids
        assert "sk_tf" not in skill_ids
        assert all(s.verification_status == VerificationState.VERIFIED for s in strict_proposal.skills)

    def test_tailor_invalid_inputs_raise_value_error(self) -> None:
        dossier = _build_synthetic_dossier()
        other_dossier = MasterDossier(dossier_id="other_dossier")
        report = MatchingEngine().match(_build_requirements(), dossier, job_identifier="Engineer")
        tailor = ResumeTailor()

        with pytest.raises(ValueError):
            tailor.tailor(None, dossier)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            tailor.tailor(report, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            tailor.tailor(report, other_dossier)
        with pytest.raises(ValueError):
            tailor.tailor(report, dossier, max_experiences=0)
