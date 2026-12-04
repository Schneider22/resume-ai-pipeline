"""Paquete de modelos de dominio para el Expediente Profesional Maestro y Trazabilidad."""

from modules.models.dossier import MasterDossier
from modules.models.entities import (
    Achievement,
    Certification,
    Education,
    ProfessionalIdentity,
    Project,
    Skill,
    WorkExperience,
)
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
from modules.models.reconciliation import (
    ReconciliationIssueType,
    ReconciliationProposal,
    ReconciliationReport,
)
from modules.models.traceability import (
    DocumentSource,
    Evidence,
    TraceabilityRecord,
    VerificationState,
)

__all__ = [
    "VerificationState",
    "DocumentSource",
    "Evidence",
    "TraceabilityRecord",
    "ProfessionalIdentity",
    "WorkExperience",
    "Achievement",
    "Education",
    "Certification",
    "Skill",
    "Project",
    "MasterDossier",
    "ReconciliationIssueType",
    "ReconciliationProposal",
    "ReconciliationReport",
    "RequirementCategory",
    "RequirementPriority",
    "MatchType",
    "GapSeverity",
    "JobRequirement",
    "EvidenceReference",
    "MatchedEntityReference",
    "RequirementMatchResult",
    "IdentifiedGap",
    "ScoringBreakdown",
    "MatchingReport",
]
