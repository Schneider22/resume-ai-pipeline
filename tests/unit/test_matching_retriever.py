"""Pruebas unitarias para MatchingRetriever (modules.matching_retriever)."""

from __future__ import annotations

from datetime import date
import pytest

from modules.matching_retriever import (
    MatchingRetriever,
    calculate_interval_years,
    merge_non_overlapping_years,
    normalize_matching_term,
)
from modules.models import (
    Achievement,
    Certification,
    DocumentSource,
    Education,
    Evidence,
    MasterDossier,
    Project,
    Skill,
    VerificationState,
    WorkExperience,
)


def _build_rich_dossier() -> MasterDossier:
    dossier = MasterDossier(dossier_id="dossier_ret_01", version="1.2.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="cv_carlos.pdf",
            file_hash_sha256="hash_cv_123456",
            page_count=2,
            document_type="resume",
        )
    )
    dossier.add_source(
        DocumentSource(
            document_id="doc_cert",
            filename="aws_cert.pdf",
            file_hash_sha256="hash_cert_654321",
            page_count=1,
            document_type="certificate",
        )
    )

    sk_verified = Skill(skill_id="sk_py", name="Python", years_of_experience=5.0)
    sk_verified.traceability.add_evidence(
        Evidence(document_id="doc_cv", excerpt="5 years building Python ETL", page_number=1)
    )
    sk_verified.traceability.verify(validated_by="Auditor")
    dossier.add_skill(sk_verified)

    sk_declared = Skill(skill_id="sk_k8s", name="Kubernetes")
    sk_declared.traceability.declare(declared_by="Candidato", notes="Autodeclarado")
    dossier.add_skill(sk_declared)

    sk_pending = Skill(skill_id="sk_tf", name="Terraform")
    sk_pending.traceability.add_evidence(
        Evidence(document_id="doc_cv", excerpt="Terraform IaC mention", page_number=2)
    )
    dossier.add_skill(sk_pending)

    sk_rejected = Skill(skill_id="sk_go", name="Go")
    sk_rejected.traceability.mark_not_demonstrated(notes="Rechazado en revisión")
    dossier.add_skill(sk_rejected)

    ach_pending = Achievement(
        achievement_id="ach_01",
        description="Redujo latencia en 35%",
        technologies=["Python"],
    )
    ach_pending.traceability.add_evidence(
        Evidence(document_id="doc_cv", excerpt="Redujo latencia en 35%", page_number=1)
    )

    exp = WorkExperience(
        experience_id="exp_01",
        company="Acme Data",
        position="Senior Data Engineer",
        start_date="2021-01",
        end_date="2024-12",
        technologies_used=["Python", "Apache Spark"],
        responsibilities=["Design scalable ETL pipelines"],
        achievements=[ach_pending],
    )
    exp.traceability.add_evidence(
        Evidence(document_id="doc_cv", excerpt="Senior Data Engineer at Acme Data (2021-2024)", page_number=1)
    )
    exp.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp)

    cert = Certification(
        certification_id="cert_aws",
        name="AWS Certified Data Engineer",
        issuing_organization="Amazon Web Services",
    )
    cert.traceability.add_evidence(
        Evidence(document_id="doc_cert", excerpt="AWS Certified Data Engineer Credential", page_number=1)
    )
    cert.traceability.verify(validated_by="Auditor")
    dossier.add_certification(cert)

    edu = Education(
        education_id="edu_01",
        institution="Universidad Nacional",
        degree="Bachelor's degree in Computer Science",
        field_of_study="Computer Science",
    )
    edu.traceability.add_evidence(
        Evidence(document_id="doc_cv", excerpt="B.S. Computer Science", page_number=2)
    )
    edu.traceability.verify(validated_by="Auditor")
    dossier.add_education(edu)

    proj = Project(
        project_id="proj_01",
        name="Streaming Lakehouse",
        description="Real-time analytics platform",
        technologies=["Apache Kafka", "Docker"],
    )
    proj.traceability.declare(declared_by="Candidato")
    dossier.add_project(proj)

    return dossier


@pytest.mark.unit
class TestMatchingRetriever:
    """Pruebas unitarias de recuperación y resolución documental."""

    def test_retrieve_preserves_states_and_excludes_not_demonstrated(self) -> None:
        dossier = _build_rich_dossier()
        before_json = dossier.model_dump_json()

        retriever = MatchingRetriever(reference_date=date(2025, 1, 1))
        facts = retriever.retrieve_facts(dossier)

        # No debe incluir la habilidad rechazada (NOT_DEMONSTRATED)
        ids = {f.entity_id for f in facts}
        assert "sk_go" not in ids
        assert {"sk_py", "sk_k8s", "sk_tf", "exp_01", "ach_01", "cert_aws", "edu_01", "proj_01"} <= ids

        # Verificar que PENDING_CONFIRMATION nunca fue promovido a VERIFIED
        by_id = {f.entity_id: f for f in facts}
        assert by_id["sk_tf"].verification_status == VerificationState.PENDING_CONFIRMATION
        assert by_id["ach_01"].verification_status == VerificationState.PENDING_CONFIRMATION
        assert by_id["sk_k8s"].verification_status == VerificationState.DECLARED
        assert by_id["sk_py"].verification_status == VerificationState.VERIFIED

        # Verificar orden prioritario: VERIFIED primero
        assert facts[0].verification_status == VerificationState.VERIFIED

        # Integridad: dossier inalterado
        assert dossier.model_dump_json() == before_json

    def test_retrieve_resolves_full_document_provenance(self) -> None:
        dossier = _build_rich_dossier()
        retriever = MatchingRetriever()
        facts = retriever.retrieve_facts(dossier)
        by_id = {f.entity_id: f for f in facts}

        cert_fact = by_id["cert_aws"]
        assert len(cert_fact.evidences) == 1
        ev = cert_fact.evidences[0]
        assert ev.document_id == "doc_cert"
        assert ev.source_filename == "aws_cert.pdf"
        assert ev.source_hash_sha256 == "hash_cert_654321"
        assert ev.page_number == 1
        assert "AWS Certified Data Engineer" in ev.excerpt

        ach_fact = by_id["ach_01"]
        assert len(ach_fact.evidences) == 1
        assert ach_fact.evidences[0].source_filename == "cv_carlos.pdf"

    def test_retrieve_respects_include_flags(self) -> None:
        dossier = _build_rich_dossier()
        retriever = MatchingRetriever()

        verified_only = retriever.retrieve_facts(
            dossier, include_declared=False, include_pending=False
        )
        assert all(f.verification_status == VerificationState.VERIFIED for f in verified_only)
        assert {f.entity_id for f in verified_only} == {"sk_py", "exp_01", "cert_aws", "edu_01"}

    def test_retrieve_invalid_dossier_raises_value_error(self) -> None:
        retriever = MatchingRetriever()
        with pytest.raises(ValueError):
            retriever.retrieve_facts(None)  # type: ignore[arg-type]

    def test_alias_and_non_overlapping_years_helpers(self) -> None:
        assert normalize_matching_term("k8s") == "kubernetes"
        assert normalize_matching_term("Spark") == "apache spark"
        assert normalize_matching_term("  AWS S3 ") == "amazon s3"

        yrs = calculate_interval_years("2020-01", "2022-12", reference_date=date(2025, 1, 1))
        assert yrs is not None and 2.95 <= yrs <= 3.05

        merged = merge_non_overlapping_years(
            [
                (date(2020, 1, 1), date(2022, 12, 31)),
                (date(2021, 6, 1), date(2023, 12, 31)),
            ]
        )
        # Unión 2020-01-01 a 2023-12-31 = 4 años, no 3 + 2.5 = 5.5
        assert 3.95 <= merged <= 4.05
