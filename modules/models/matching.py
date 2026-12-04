"""Modelos de dominio Pydantic para el motor de matching laboral y evaluación de evidencias."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from modules.models.traceability import VerificationState


class RequirementCategory(str, Enum):
    """Categorías funcionales de requisitos laborales."""

    TECHNICAL_SKILL = "technical_skill"
    TOOL_OR_FRAMEWORK = "tool_or_framework"
    ROLE_RESPONSIBILITY = "role_responsibility"
    EXPERIENCE_YEARS = "experience_years"
    EDUCATION_DEGREE = "education_degree"
    CERTIFICATION = "certification"
    LANGUAGE = "language"
    SOFT_SKILL = "soft_skill"


class RequirementPriority(str, Enum):
    """Nivel de obligatoriedad del requisito."""

    MANDATORY = "mandatory"      # Exigido ("required")
    PREFERRED = "preferred"      # Deseable ("preferred" / "nice to have")


class MatchType(str, Enum):
    """Tipo y grado de correspondencia técnica alcanzada."""

    EXACT = "exact"                          # Coincidencia idéntica o alias directo normalizado
    ALIAS_EQUIVALENT = "alias_equivalent"    # Coincidencia mediante alias tecnológico oficial (ej. k8s -> kubernetes)
    SEMANTIC_SIMILAR = "semantic_similar"    # Similitud difusa alta (>= 0.85)
    TRANSFERABLE = "transferable"            # Competencia transferible conceptualmente pero no idéntica
    NOT_DEMONSTRATED = "not_demonstrated"    # Ausencia de soporte documental en el expediente


class GapSeverity(str, Enum):
    """Severidad de la brecha o riesgo detectado."""

    CRITICAL = "critical"                    # Requisito obligatorio ausente o not_demonstrated
    SECONDARY = "secondary"                  # Requisito preferido no demostrado
    EVIDENTIAL_RISK = "evidential_risk"      # Requisito presente pero solo declared o pending_confirmation


class JobRequirement(BaseModel):
    """Requisito atómico estructurado extraído de la oferta laboral."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    requirement_id: str = Field(description="Identificador único del requisito (ej. req_skill_01)")
    raw_text: str = Field(description="Texto original del requisito tal como figura en la oferta")
    normalized_term: Optional[str] = Field(default=None, description="Término canónico normalizado si aplica")
    category: RequirementCategory = Field(description="Categoría funcional del requisito")
    priority: RequirementPriority = Field(description="Prioridad (mandatory vs preferred)")
    min_years_experience: Optional[float] = Field(
        default=None, ge=0.0, description="Años mínimos de experiencia requeridos explícitamente"
    )
    context: Optional[str] = Field(default=None, description="Contexto adicional o detalle del requisito")

    @model_validator(mode="after")
    def validate_non_empty(self) -> "JobRequirement":
        if not self.requirement_id or not self.requirement_id.strip():
            raise ValueError("requirement_id no puede ser vacío.")
        if not self.raw_text or not self.raw_text.strip():
            raise ValueError("raw_text no puede ser vacío.")
        return self


class EvidenceReference(BaseModel):
    """Referencia inmutable al soporte documental original de una coincidencia."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: str = Field(description="ID de la fuente documental en el expediente")
    source_filename: Optional[str] = Field(default=None, description="Nombre físico original del documento")
    source_hash_sha256: Optional[str] = Field(default=None, description="Hash SHA-256 del documento fuente")
    page_number: Optional[int] = Field(default=None, description="Página donde figura el extracto")
    excerpt: str = Field(description="Cita textual extraída del documento que sustenta la coincidencia")
    extraction_method: str = Field(default="rule_based", description="Método de extracción (ocr, rule_based, manual)")

    @model_validator(mode="after")
    def validate_non_empty(self) -> "EvidenceReference":
        if not self.document_id or not self.document_id.strip():
            raise ValueError("document_id no puede ser vacío.")
        if not self.excerpt or not self.excerpt.strip():
            raise ValueError("excerpt no puede ser vacío.")
        return self


class MatchedEntityReference(BaseModel):
    """Hecho profesional del expediente que respalda el requisito."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_type: str = Field(description="Tipo de entidad (skill, experience, education, certification, project)")
    entity_id: str = Field(description="Identificador único en el MasterDossier")
    matched_term: str = Field(description="Término o valor concreto coincidente")
    verification_status: VerificationState = Field(description="Estado de verificación en el expediente")
    validated_by: Optional[str] = Field(default=None, description="Validador humano si está verificado")
    evidences: List[EvidenceReference] = Field(default_factory=list, description="Lista de soportes probatorios")

    @model_validator(mode="after")
    def validate_non_empty(self) -> "MatchedEntityReference":
        if not self.entity_type or not self.entity_type.strip():
            raise ValueError("entity_type no puede ser vacío.")
        if not self.entity_id or not self.entity_id.strip():
            raise ValueError("entity_id no puede ser vacío.")
        if not self.matched_term or not self.matched_term.strip():
            raise ValueError("matched_term no puede ser vacío.")
        return self


class RequirementMatchResult(BaseModel):
    """Evaluación individual y explicable de un requisito laboral."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    requirement_id: str = Field(description="Identificador único del requisito evaluado")
    raw_requirement_text: str = Field(description="Texto original del requisito en la oferta")
    normalized_term: str = Field(description="Término canónico utilizado en la comparación")
    category: RequirementCategory = Field(description="Categoría del requisito")
    priority: RequirementPriority = Field(description="Prioridad (mandatory vs preferred)")

    match_type: MatchType = Field(description="Tipo de correspondencia determinada")
    similarity_score: float = Field(ge=0.0, le=1.0, description="Puntuación técnica conceptual (0.0 a 1.0)")

    matched_entities: List[MatchedEntityReference] = Field(
        default_factory=list, description="Hechos del expediente que respaldan el requisito"
    )
    effective_verification_state: VerificationState = Field(
        description="Estado probatorio consolidado (peor estado de las evidencias clave o not_demonstrated)"
    )
    evidence_score: float = Field(ge=0.0, le=1.0, description="Calificación probatoria (1.0 verificado, 0.5 declarado, etc.)")

    explanation: str = Field(description="Justificación detallada y transparente del dictamen")


class IdentifiedGap(BaseModel):
    """Descripción formal de una brecha profesional o probatoria."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    gap_id: str = Field(
        default_factory=lambda: f"gap_{uuid.uuid4().hex[:8]}",
        description="Identificador de la brecha",
    )
    requirement_id: str = Field(description="ID del requisito afectado")
    severity: GapSeverity = Field(description="Nivel de severidad de la brecha")
    title: str = Field(description="Título sintético de la observación")
    description: str = Field(description="Detalle explicativo de la discrepancia")
    mitigation_suggestion: Optional[str] = Field(
        default=None, description="Recomendación para subsanar la brecha"
    )


class ScoringBreakdown(BaseModel):
    """Desglose matemático y explicable de las puntuaciones."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    technical_compatibility_score: float = Field(
        ge=0.0, le=100.0, description="Compatibilidad conceptual entre perfil y requisitos (0-100)"
    )
    documentary_evidence_score: float = Field(
        ge=0.0, le=100.0, description="Nivel de respaldo probatorio de los hechos coincidentes (0-100)"
    )
    requirement_coverage_score: float = Field(
        ge=0.0, le=100.0, description="Porcentaje de requisitos que presentan algún grado de coincidencia (0-100)"
    )
    mandatory_coverage_ratio: float = Field(
        ge=0.0, le=1.0, description="Proporción de requisitos obligatorios cubiertos (0.0 a 1.0)"
    )
    preferred_coverage_ratio: float = Field(
        ge=0.0, le=1.0, description="Proporción de requisitos preferidos cubiertos (0.0 a 1.0)"
    )
    overall_match_score: float = Field(
        ge=0.0, le=100.0, description="Puntaje compuesto ponderado final (0-100)"
    )


class MatchingReport(BaseModel):
    """Reporte formal, inmutable y auditable del matching laboral."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    report_id: str = Field(
        default_factory=lambda: f"match_rep_{uuid.uuid4().hex[:10]}",
        description="Identificador único del reporte",
    )
    job_identifier: str = Field(description="Identificador o título de la oferta analizada")
    company_name: Optional[str] = Field(default=None, description="Compañía oferente")
    dossier_id: str = Field(description="Identificador del MasterDossier evaluado")
    dossier_version: str = Field(description="Versión semántica del expediente evaluado")
    dossier_content_hash: Optional[str] = Field(
        default=None, description="Hash SHA-256 del contenido del expediente para reproducibilidad"
    )

    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de generación",
    )

    total_requirements_count: int = Field(ge=0, description="Cantidad total de requisitos evaluados")
    mandatory_count: int = Field(ge=0, description="Total de requisitos obligatorios")
    preferred_count: int = Field(ge=0, description="Total de requisitos deseables")

    requirement_matches: List[RequirementMatchResult] = Field(
        default_factory=list, description="Evaluación individual por requisito"
    )
    scoring: ScoringBreakdown = Field(description="Puntuaciones explicables")
    gaps: List[IdentifiedGap] = Field(default_factory=list, description="Catálogo de brechas y riesgos identificados")

    limitations: List[str] = Field(
        default_factory=list, description="Limitaciones metodológicas del análisis"
    )
    executive_summary: str = Field(description="Narrativa explicativa de ajuste general")
