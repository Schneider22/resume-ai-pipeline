"""Pruebas unitarias para los modelos de dominio Pydantic del motor de matching (modules.models.matching)."""

from datetime import datetime, timezone
import pytest
from pydantic import ValidationError

from modules.models.matching import (
    EvidenceReference,
    GapSeverity,
    IdentifiedGap,
    JobRequirement,
    MatchedEntityReference,
    MatchingReport,
    MatchType,
    RequirementCategory,
    RequirementMatchResult,
    RequirementPriority,
    ScoringBreakdown,
)
from modules.models.traceability import VerificationState


class TestJobRequirementModel:
    """Pruebas del modelo JobRequirement."""

    def test_valid_job_requirement_creation(self):
        req = JobRequirement(
            requirement_id="req_skill_01",
            raw_text="Python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
            min_years_experience=3.0,
        )
        assert req.requirement_id == "req_skill_01"
        assert req.raw_text == "Python"
        assert req.category == RequirementCategory.TECHNICAL_SKILL
        assert req.priority == RequirementPriority.MANDATORY
        assert req.min_years_experience == 3.0

    def test_job_requirement_immutability(self):
        req = JobRequirement(
            requirement_id="req_tool_01",
            raw_text="Docker",
            category=RequirementCategory.TOOL_OR_FRAMEWORK,
            priority=RequirementPriority.MANDATORY,
        )
        with pytest.raises(ValidationError):
            req.raw_text = "Kubernetes"

    def test_job_requirement_empty_id_or_text_raises_validation_error(self):
        with pytest.raises(ValidationError):
            JobRequirement(
                requirement_id="",
                raw_text="Valid",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            )
        with pytest.raises(ValidationError):
            JobRequirement(
                requirement_id="req_01",
                raw_text="   ",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            )


class TestEvidenceReferenceModel:
    """Pruebas del modelo EvidenceReference."""

    def test_valid_evidence_reference(self):
        ref = EvidenceReference(
            document_id="doc_123",
            source_filename="cv.pdf",
            source_hash_sha256="abc123hash",
            page_number=1,
            excerpt="Senior Python Developer at Acme",
            extraction_method="rule_based",
        )
        assert ref.document_id == "doc_123"
        assert ref.page_number == 1
        assert ref.extraction_method == "rule_based"

    def test_evidence_reference_immutability(self):
        ref = EvidenceReference(
            document_id="doc_1",
            excerpt="Excerpt text",
        )
        with pytest.raises(ValidationError):
            ref.excerpt = "Changed text"

    def test_evidence_reference_empty_document_or_excerpt_raises_error(self):
        with pytest.raises(ValidationError):
            EvidenceReference(document_id="", excerpt="Text")
        with pytest.raises(ValidationError):
            EvidenceReference(document_id="doc_1", excerpt="")


class TestMatchedEntityReferenceModel:
    """Pruebas del modelo MatchedEntityReference."""

    def test_valid_matched_entity(self):
        entity = MatchedEntityReference(
            entity_type="skill",
            entity_id="sk_01",
            matched_term="Python",
            verification_status=VerificationState.VERIFIED,
            validated_by="Auditor",
            evidences=[
                EvidenceReference(document_id="doc_1", excerpt="Python Dev"),
            ],
        )
        assert entity.entity_type == "skill"
        assert entity.verification_status == VerificationState.VERIFIED
        assert len(entity.evidences) == 1

    def test_matched_entity_immutability(self):
        entity = MatchedEntityReference(
            entity_type="skill",
            entity_id="sk_01",
            matched_term="Python",
            verification_status=VerificationState.VERIFIED,
        )
        with pytest.raises(ValidationError):
            entity.verification_status = VerificationState.DECLARED


class TestRequirementMatchResultModel:
    """Pruebas del modelo RequirementMatchResult."""

    def test_valid_match_result(self):
        res = RequirementMatchResult(
            requirement_id="req_01",
            raw_requirement_text="Python",
            normalized_term="python",
            category=RequirementCategory.TECHNICAL_SKILL,
            priority=RequirementPriority.MANDATORY,
            match_type=MatchType.EXACT,
            similarity_score=1.0,
            effective_verification_state=VerificationState.VERIFIED,
            evidence_score=1.0,
            explanation="Coincidencia exacta con evidencia verificada",
        )
        assert res.match_type == MatchType.EXACT
        assert res.similarity_score == 1.0
        assert res.evidence_score == 1.0


class TestScoringBreakdownAndReportModel:
    """Pruebas de ScoringBreakdown y MatchingReport."""

    def test_valid_scoring_breakdown(self):
        scoring = ScoringBreakdown(
            technical_compatibility_score=92.5,
            documentary_evidence_score=85.0,
            requirement_coverage_score=90.0,
            mandatory_coverage_ratio=1.0,
            preferred_coverage_ratio=0.75,
            overall_match_score=89.2,
        )
        assert scoring.overall_match_score == 89.2
        assert scoring.mandatory_coverage_ratio == 1.0

    def test_valid_matching_report(self):
        scoring = ScoringBreakdown(
            technical_compatibility_score=90.0,
            documentary_evidence_score=80.0,
            requirement_coverage_score=85.0,
            mandatory_coverage_ratio=1.0,
            preferred_coverage_ratio=0.5,
            overall_match_score=85.0,
        )
        gap = IdentifiedGap(
            requirement_id="req_02",
            severity=GapSeverity.SECONDARY,
            title="GraphQL no demostrado",
            description="La oferta solicita GraphQL como preferred.",
        )
        report = MatchingReport(
            job_identifier="Senior Backend Dev",
            company_name="Tech Corp",
            dossier_id="dossier_001",
            dossier_version="1.0.0",
            total_requirements_count=10,
            mandatory_count=7,
            preferred_count=3,
            scoring=scoring,
            gaps=[gap],
            executive_summary="Perfil altamente compatible.",
        )
        assert report.total_requirements_count == 10
        assert len(report.gaps) == 1
        assert report.gaps[0].severity == GapSeverity.SECONDARY

        # Immutabilidad del reporte
        with pytest.raises(ValidationError):
            report.total_requirements_count = 11
