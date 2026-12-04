"""Pruebas unitarias para MatchingEngine (modules.matching_engine)."""

from __future__ import annotations

from datetime import date
import pytest

from modules.matching_engine import (
    FulfillmentStatus,
    MatchingEngine,
    classify_fulfillment,
)
from modules.models import (
    Certification,
    DocumentSource,
    Education,
    Evidence,
    GapSeverity,
    JobRequirement,
    MasterDossier,
    MatchType,
    RequirementCategory,
    RequirementPriority,
    Skill,
    VerificationState,
    WorkExperience,
)


def _create_base_dossier() -> MasterDossier:
    dossier = MasterDossier(dossier_id="dossier_me_01", version="1.0.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="hoja_de_vida.pdf",
            file_hash_sha256="hash_doc_cv_001",
            page_count=2,
        )
    )
    dossier.add_source(
        DocumentSource(
            document_id="doc_aws",
            filename="aws_certificate.pdf",
            file_hash_sha256="hash_doc_aws_002",
            page_count=1,
            document_type="certificate",
        )
    )
    return dossier


@pytest.mark.unit
class TestMatchingEngineCore:
    """Pruebas de evaluación, invariantes probatorios y brechas."""

    def test_verification_states_distinction_and_no_auto_promotion(self) -> None:
        dossier = _create_base_dossier()

        sk_v = Skill(skill_id="sk_py", name="Python")
        sk_v.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python Dev"))
        sk_v.traceability.verify(validated_by="Auditor")
        dossier.add_skill(sk_v)

        sk_d = Skill(skill_id="sk_k8s", name="Kubernetes")
        sk_d.traceability.declare(declared_by="Candidato")
        dossier.add_skill(sk_d)

        sk_p = Skill(skill_id="sk_tf", name="Terraform")
        sk_p.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Terraform mention"))
        dossier.add_skill(sk_p)

        sk_rej = Skill(skill_id="sk_rust", name="Rust")
        sk_rej.traceability.mark_not_demonstrated(notes="Rechazado por candidato")
        dossier.add_skill(sk_rej)

        reqs = [
            JobRequirement(
                requirement_id="r1",
                raw_text="Python",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="r2",
                raw_text="k8s",
                category=RequirementCategory.TOOL_OR_FRAMEWORK,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="r3",
                raw_text="Terraform",
                category=RequirementCategory.TOOL_OR_FRAMEWORK,
                priority=RequirementPriority.PREFERRED,
            ),
            JobRequirement(
                requirement_id="r4",
                raw_text="Rust",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
        ]

        before_snapshot = dossier.model_dump_json()
        engine = MatchingEngine()
        report = engine.match(reqs, dossier, job_identifier="Cloud Engineer")

        # El dossier original permanece intacto (sin auto-promoción ni mutación)
        assert dossier.model_dump_json() == before_snapshot
        assert sk_p.traceability.status == VerificationState.PENDING_CONFIRMATION

        by_req = {m.requirement_id: m for m in report.requirement_matches}

        # r1: VERIFIED -> Cumplido
        assert by_req["r1"].effective_verification_state == VerificationState.VERIFIED
        assert by_req["r1"].evidence_score == 1.0
        assert classify_fulfillment(by_req["r1"]) == FulfillmentStatus.FULFILLED
        assert by_req["r1"].matched_entities[0].evidences[0].source_filename == "hoja_de_vida.pdf"

        # r2: ALIAS + DECLARED -> Parcialmente cumplido + riesgo probatorio
        assert by_req["r2"].match_type == MatchType.ALIAS_EQUIVALENT
        assert by_req["r2"].effective_verification_state == VerificationState.DECLARED
        assert by_req["r2"].evidence_score == 0.5
        assert classify_fulfillment(by_req["r2"]) == FulfillmentStatus.PARTIAL

        # r3: PENDING_CONFIRMATION nunca promovido -> Parcialmente cumplido
        assert by_req["r3"].effective_verification_state == VerificationState.PENDING_CONFIRMATION
        assert by_req["r3"].evidence_score == 0.25
        assert classify_fulfillment(by_req["r3"]) == FulfillmentStatus.PARTIAL

        # r4: NOT_DEMONSTRATED excluido -> No demostrado + brecha crítica
        assert by_req["r4"].match_type == MatchType.NOT_DEMONSTRATED
        assert by_req["r4"].effective_verification_state == VerificationState.NOT_DEMONSTRATED
        assert by_req["r4"].matched_entities == []
        assert classify_fulfillment(by_req["r4"]) == FulfillmentStatus.NOT_DEMONSTRATED
        assert "no implica inexistencia" in by_req["r4"].explanation.lower()

        gap_severities = {(g.requirement_id, g.severity) for g in report.gaps}
        assert ("r2", GapSeverity.EVIDENTIAL_RISK) in gap_severities
        assert ("r3", GapSeverity.EVIDENTIAL_RISK) in gap_severities
        assert ("r4", GapSeverity.CRITICAL) in gap_severities

    def test_zero_matches_and_empty_dossier(self) -> None:
        empty_dossier = MasterDossier(dossier_id="dossier_empty")
        reqs = [
            JobRequirement(
                requirement_id="r1",
                raw_text="COBOL",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="r2",
                raw_text="Mainframe",
                category=RequirementCategory.TOOL_OR_FRAMEWORK,
                priority=RequirementPriority.PREFERRED,
            ),
        ]

        report = MatchingEngine().match(reqs, empty_dossier, job_identifier="Legacy Dev")
        assert report.scoring.overall_match_score == 0.0
        assert report.scoring.documentary_evidence_score == 0.0
        assert report.scoring.requirement_coverage_score == 0.0
        assert report.scoring.mandatory_coverage_ratio == 0.0
        assert report.scoring.preferred_coverage_ratio == 0.0
        assert all(m.match_type == MatchType.NOT_DEMONSTRATED for m in report.requirement_matches)
        assert len(report.gaps) == 2
        assert any("no contiene hechos admisibles" in lim.lower() for lim in report.limitations)
        assert any("no afirma inexistencia" in lim.lower() for lim in report.limitations)

    def test_minimum_years_experience_satisfied_vs_deficit(self) -> None:
        dossier = _create_base_dossier()

        exp1 = WorkExperience(
            experience_id="exp_1",
            company="Alpha",
            position="Data Engineer",
            start_date="2020-01",
            end_date="2022-12",
            technologies_used=["Python"],
        )
        exp1.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python 2020-2022"))
        exp1.traceability.verify(validated_by="Auditor")
        dossier.add_experience(exp1)

        exp2 = WorkExperience(
            experience_id="exp_2",
            company="Beta",
            position="Senior Data Engineer",
            start_date="2022-01",
            end_date="2024-12",
            technologies_used=["Python"],
        )
        exp2.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python 2022-2024"))
        exp2.traceability.verify(validated_by="Auditor")
        dossier.add_experience(exp2)

        # Unión real 2020-01..2024-12 = ~5.0 años (no 3 + 3 = 6 años por solapamiento)
        reqs = [
            JobRequirement(
                requirement_id="req_py_4",
                raw_text="Python (4+ years)",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
                min_years_experience=4.0,
            ),
            JobRequirement(
                requirement_id="req_py_8",
                raw_text="Python (8+ years)",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
                min_years_experience=8.0,
            ),
        ]

        engine = MatchingEngine(reference_date=date(2025, 1, 1))
        report = engine.match(reqs, dossier, job_identifier="Senior Python")
        by_req = {m.requirement_id: m for m in report.requirement_matches}

        assert classify_fulfillment(by_req["req_py_4"]) == FulfillmentStatus.FULFILLED
        assert classify_fulfillment(by_req["req_py_8"]) == FulfillmentStatus.PARTIAL
        assert any(g.requirement_id == "req_py_8" and g.severity == GapSeverity.CRITICAL for g in report.gaps)

    def test_partial_matches_across_categories_and_provenance(self) -> None:
        dossier = _create_base_dossier()

        edu = Education(
            education_id="edu_cs",
            institution="UniTech",
            degree="Ingeniero de Sistemas",
            field_of_study="Sistemas y Computación",
            is_completed=True,
        )
        edu.traceability.add_evidence(
            Evidence(document_id="doc_cv", excerpt="Ingeniero de Sistemas", page_number=2)
        )
        edu.traceability.verify(validated_by="Auditor")
        dossier.add_education(edu)

        cert = Certification(
            certification_id="cert_sa",
            name="AWS Certified Solutions Architect",
            issuing_organization="AWS",
        )
        cert.traceability.add_evidence(
            Evidence(document_id="doc_aws", excerpt="AWS Certified Solutions Architect", page_number=1)
        )
        cert.traceability.verify(validated_by="Auditor")
        dossier.add_certification(cert)

        lang = Skill(skill_id="sk_en", name="English B1", category="Languages")
        lang.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="English B1"))
        lang.traceability.verify(validated_by="Auditor")
        dossier.add_skill(lang)

        exp = WorkExperience(
            experience_id="exp_data",
            company="DataCorp",
            position="Data Engineer",
            start_date="2021-01",
            end_date="2024-01",
            responsibilities=["Build scalable ETL data pipelines and automated validation"],
            technologies_used=["Apache Spark"],
        )
        exp.traceability.add_evidence(
            Evidence(document_id="doc_cv", excerpt="ETL data pipelines", page_number=1)
        )
        exp.traceability.verify(validated_by="Auditor")
        dossier.add_experience(exp)

        reqs = [
            JobRequirement(
                requirement_id="req_edu",
                raw_text="Bachelor's degree in Computer Science",
                category=RequirementCategory.EDUCATION_DEGREE,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="req_cert",
                raw_text="AWS Certified Data Engineer",
                category=RequirementCategory.CERTIFICATION,
                priority=RequirementPriority.PREFERRED,
            ),
            JobRequirement(
                requirement_id="req_lang",
                raw_text="English B2 or above",
                category=RequirementCategory.LANGUAGE,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="req_resp",
                raw_text="Design scalable ETL pipelines",
                category=RequirementCategory.ROLE_RESPONSIBILITY,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="req_pyspark",
                raw_text="PySpark",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
        ]

        report = MatchingEngine().match(reqs, dossier, job_identifier="Data Engineer")
        by_req = {m.requirement_id: m for m in report.requirement_matches}

        assert classify_fulfillment(by_req["req_edu"]) == FulfillmentStatus.FULFILLED
        # Certificación relacionada pero distinta -> Parcialmente cumplido
        assert by_req["req_cert"].match_type == MatchType.TRANSFERABLE
        assert classify_fulfillment(by_req["req_cert"]) == FulfillmentStatus.PARTIAL
        # Idioma B1 < B2 -> Parcialmente cumplido
        assert classify_fulfillment(by_req["req_lang"]) == FulfillmentStatus.PARTIAL
        # Responsabilidad ETL cubierta
        assert by_req["req_resp"].effective_verification_state == VerificationState.VERIFIED
        # Apache Spark es transferible frente a PySpark sin inventar PySpark exacto
        assert by_req["req_pyspark"].match_type == MatchType.TRANSFERABLE
        assert classify_fulfillment(by_req["req_pyspark"]) == FulfillmentStatus.PARTIAL
        # Trazabilidad documental completa en certificación
        assert by_req["req_cert"].matched_entities[0].evidences[0].source_hash_sha256 == "hash_doc_aws_002"

    def test_invalid_inputs_raise_value_error(self) -> None:
        dossier = _create_base_dossier()
        req = JobRequirement(
            requirement_id="r1",
            raw_text="Python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
        )
        engine = MatchingEngine()

        with pytest.raises(ValueError):
            engine.match([], dossier)
        with pytest.raises(ValueError):
            engine.match([req], None)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            engine.match([req], dossier, job_identifier="   ")
        with pytest.raises(ValueError):
            engine.match(["not_a_requirement"], dossier)  # type: ignore[list-item]
        with pytest.raises(ValueError):
            engine.match_from_job_description({}, dossier)
