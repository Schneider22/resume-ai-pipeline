"""Pruebas unitarias para FactChecker (modules.fact_checker)."""

from __future__ import annotations

from pathlib import Path
import pytest

from modules.fact_checker import (
    FactAuditStatus,
    FactCheckReport,
    FactChecker,
)
from modules.matching_engine import MatchingEngine
from modules.models import (
    Achievement,
    Certification,
    DocumentSource,
    Education,
    Evidence,
    JobRequirement,
    MasterDossier,
    RequirementCategory,
    RequirementPriority,
    Skill,
    VerificationState,
    WorkExperience,
)
from modules.resume_tailor import (
    ClaimCategory,
    ResumeTailor,
    TailoredClaim,
    TailoredSkillItem,
)


def _create_audit_dossier() -> MasterDossier:
    dossier = MasterDossier(dossier_id="dossier_fc_01", version="1.0.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="cv_base.pdf",
            file_hash_sha256="hash_cv_base",
            page_count=1,
        )
    )

    ach = Achievement(
        achievement_id="ach_1",
        description="Optimized SQL batch job reducing runtime by 35%",
        quantifiable_result="35% faster",
        technologies=["SQL"],
    )
    ach.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="reducing runtime by 35%"))
    ach.traceability.verify(validated_by="Auditor")

    exp = WorkExperience(
        experience_id="exp_1",
        company="DataCorp",
        position="Data Engineer",
        start_date="2021-01",
        end_date="2024-06",
        responsibilities=["Build Python ETL jobs"],
        achievements=[ach],
        technologies_used=["Python", "SQL"],
    )
    exp.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Data Engineer at DataCorp"))
    exp.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp)

    sk_v = Skill(skill_id="sk_py", name="Python", years_of_experience=4.0)
    sk_v.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Python 4 years"))
    sk_v.traceability.verify(validated_by="Auditor")
    dossier.add_skill(sk_v)

    sk_d = Skill(skill_id="sk_k8s", name="Kubernetes")
    sk_d.traceability.declare(declared_by="Candidato")
    dossier.add_skill(sk_d)

    sk_p = Skill(skill_id="sk_tf", name="Terraform")
    sk_p.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Terraform basics"))
    dossier.add_skill(sk_p)

    cert = Certification(
        certification_id="cert_1",
        name="AWS Certified Cloud Practitioner",
        issuing_organization="AWS",
        issue_date="2022-08",
    )
    cert.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="AWS Cloud Practitioner"))
    cert.traceability.verify(validated_by="Auditor")
    dossier.add_certification(cert)

    edu = Education(
        education_id="edu_1",
        institution="Tech Institute",
        degree="B.S. Software Engineering",
        end_date="2020-12",
    )
    edu.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="B.S. Software Engineering"))
    edu.traceability.verify(validated_by="Auditor")
    dossier.add_education(edu)

    return dossier


def _build_proposal(dossier: MasterDossier):
    reqs = [
        JobRequirement(
            requirement_id="r1",
            raw_text="Python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
        ),
        JobRequirement(
            requirement_id="r2",
            raw_text="Kubernetes",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.PREFERRED,
        ),
        JobRequirement(
            requirement_id="r3",
            raw_text="Terraform",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.PREFERRED,
        ),
    ]
    report = MatchingEngine().match(reqs, dossier, job_identifier="Data Engineer")
    return ResumeTailor().tailor(report, dossier)


@pytest.mark.unit
class TestFactChecker:
    """Pruebas unitarias del auditor factual de propuestas curriculares."""

    def test_clean_proposal_distinguishes_supported_and_pending_without_mutation(
        self, tmp_path: Path
    ) -> None:
        dossier = _create_audit_dossier()
        before_json = dossier.model_dump_json()
        proposal = _build_proposal(dossier)

        audit = FactChecker().audit(proposal, dossier)

        assert isinstance(audit, FactCheckReport)
        assert dossier.model_dump_json() == before_json
        assert audit.is_factually_clean is True
        assert audit.unsupported_count == 0
        assert audit.supported_count >= 4
        # DECLARED (sk_k8s) y PENDING_CONFIRMATION (sk_tf) no deben promocionarse a respaldado
        assert audit.pending_count >= 2

        by_id = {r.claim_id: r for r in audit.claim_results}
        assert by_id["clm_skill_sk_py"].audit_status == FactAuditStatus.SUPPORTED
        assert by_id["clm_skill_sk_py"].evidences[0].document_id == "doc_cv"
        assert by_id["clm_skill_sk_k8s"].audit_status == FactAuditStatus.PENDING_CONFIRMATION
        assert by_id["clm_skill_sk_tf"].audit_status == FactAuditStatus.PENDING_CONFIRMATION

        md_text = audit.to_markdown()
        json_path = audit.save_json(tmp_path / "fact_audit.json")
        assert json_path.is_file() and json_path.is_relative_to(tmp_path)
        assert "respaldado" in md_text
        assert "pendiente_de_confirmacion" in md_text

    def test_detects_claims_without_evidence_and_status_escalation(self) -> None:
        dossier = _create_audit_dossier()
        proposal = _build_proposal(dossier)

        # Caso 1: afirmación inventada sin entidad en dossier
        fabricated_claim = TailoredClaim(
            claim_id="clm_fabricated",
            category=ClaimCategory.SKILL,
            text="Expert in Rust Systems",
            source_entity_type=None,
            source_entity_id=None,
            verification_status=VerificationState.VERIFIED,
        )
        # Caso 2: intento de escalar sk_tf (PENDING_CONFIRMATION en dossier) a VERIFIED en propuesta
        tampered_skills = [
            s.model_copy(update={"verification_status": VerificationState.VERIFIED})
            if s.skill_id == "sk_tf"
            else s
            for s in proposal.skills
        ]
        # Caso 3: skill inexistente agregada directamente
        ghost_skill = TailoredSkillItem(
            skill_id="sk_ghost",
            original_name="GraphQL",
            ats_display_name="GraphQL",
            verification_status=VerificationState.VERIFIED,
        )

        tampered = proposal.model_copy(
            update={
                "skills": [*tampered_skills, ghost_skill],
                "claims_index": [*proposal.claims_index, fabricated_claim],
            }
        )

        audit = FactChecker().audit(tampered, dossier)
        by_id = {r.claim_id: r for r in audit.claim_results}

        assert audit.is_factually_clean is False
        assert audit.unsupported_count >= 3
        assert audit.status_escalation_attempts >= 1
        assert by_id["clm_fabricated"].audit_status == FactAuditStatus.UNSUPPORTED
        assert by_id["clm_skill_sk_tf"].audit_status == FactAuditStatus.UNSUPPORTED
        assert by_id["clm_skill_sk_ghost"].audit_status == FactAuditStatus.UNSUPPORTED

    def test_detects_alterations_in_dates_position_certifications_and_metrics(self) -> None:
        dossier = _create_audit_dossier()
        proposal = _build_proposal(dossier)

        # Alterar fechas, cargo, logro numérico, certificación y titular
        tampered_exp = proposal.experiences[0].model_copy(
            update={
                "start_date": "2018-01",  # alteración de fecha real 2021-01
                "position": "VP of Engineering",  # alteración de cargo real Data Engineer
                "achievements": [
                    proposal.experiences[0].achievements[0].model_copy(
                        update={"text": "Optimized SQL batch job reducing runtime by 99%"}
                    )
                ],
            }
        )
        tampered_cert = proposal.certifications[0].model_copy(
            update={"name": "AWS Certified Solutions Architect Professional"}
        )
        tampered_skills = [
            s.model_copy(update={"ats_display_name": "k8s (Rust)"}) if s.skill_id == "sk_k8s" else s
            for s in proposal.skills
        ]

        tampered = proposal.model_copy(
            update={
                "headline": "Chief AI Architect",
                "experiences": [tampered_exp],
                "certifications": [tampered_cert],
                "skills": tampered_skills,
            }
        )

        audit = FactChecker().audit(tampered, dossier)
        assert audit.is_factually_clean is False
        assert len(audit.alterations_detected) >= 6

        altered_fields = {a.field_name for a in audit.alterations_detected}
        assert "headline" in altered_fields
        assert "start_date" in altered_fields
        assert "position" in altered_fields
        assert "numeric_metrics" in altered_fields
        assert "name" in altered_fields
        assert "ats_display_name" in altered_fields

    def test_invalid_inputs_raise_value_error(self) -> None:
        dossier = _create_audit_dossier()
        proposal = _build_proposal(dossier)
        other_dossier = MasterDossier(dossier_id="other_fc")
        checker = FactChecker()

        with pytest.raises(ValueError):
            checker.audit(None, dossier)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            checker.audit(proposal, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            checker.audit(proposal, other_dossier)
