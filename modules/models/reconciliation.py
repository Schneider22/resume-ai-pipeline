"""Modelos Pydantic para el sistema de conciliación de información profesional y resolución de conflictos."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List
import uuid
from pydantic import BaseModel, ConfigDict, Field


class ReconciliationIssueType(str, Enum):
    """Tipos de observaciones y propuestas de conciliación identificadas en el expediente."""

    EXACT_DUPLICATE = "exact_duplicate"
    SEMANTIC_DUPLICATE = "semantic_duplicate"
    CROSS_ENTITY_DUPLICATE = "cross_entity_duplicate"
    CHRONOLOGICAL_INCONSISTENCY = "chronological_inconsistency"
    SOURCE_DISCREPANCY = "source_discrepancy"
    EVIDENCE_MERGE_PROPOSAL = "evidence_merge_proposal"


class ReconciliationProposal(BaseModel):
    """Propuesta estructurada de conciliación para revisión y resolución humana.
    
    El conciliador NO aplica estas propuestas automáticamente; las expone para
    auditoría o validación del usuario.
    """

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    proposal_id: str = Field(
        default_factory=lambda: f"prop_{uuid.uuid4().hex[:10]}",
        description="Identificador único de la propuesta",
    )
    issue_type: ReconciliationIssueType = Field(
        description="Tipo de conflicto o mejora detectada",
    )
    entity_type: str = Field(
        description="Tipo de entidad involucrada (skill, work_experience, certification, education, project, cross_entity)",
    )
    entity_ids: List[str] = Field(
        default_factory=list,
        description="Identificadores de las entidades involucradas en la propuesta",
    )
    summary: str = Field(
        description="Explicación descriptiva del hallazgo o discrepancia detectada",
    )
    suggested_action: str = Field(
        description="Acción sugerida (merge_skills, merge_evidences, review_chronology, clarify_source_dates, etc.)",
    )
    confidence_score: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Nivel de certeza de la detección (0.0 a 1.0)",
    )
    source_document_ids: List[str] = Field(
        default_factory=list,
        description="Documentos de origen vinculados a las entidades examinadas",
    )
    proposed_resolution: Dict[str, Any] = Field(
        default_factory=dict,
        description="Detalle o borrador de cómo se resolvería la propuesta sin aplicarla",
    )
    requires_user_confirmation: bool = Field(
        default=True,
        description="Garantía de que la acción requiere confirmación humana obligatoria",
    )


class ReconciliationReport(BaseModel):
    """Informe consolidado de conciliación generado a partir de un MasterDossier."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    report_id: str = Field(
        default_factory=lambda: f"rec_rep_{uuid.uuid4().hex[:10]}",
        description="Identificador único del reporte",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de generación del reporte",
    )
    dossier_id: str = Field(
        description="Identificador del expediente analizado",
    )
    dossier_version: str = Field(
        description="Versión del expediente en el momento del análisis",
    )
    total_proposals: int = Field(
        default=0,
        ge=0,
        description="Cantidad total de propuestas de conciliación generadas",
    )
    proposals: List[ReconciliationProposal] = Field(
        default_factory=list,
        description="Listado exhaustivo de propuestas",
    )
    summary_by_type: Dict[str, int] = Field(
        default_factory=dict,
        description="Desglose numérico de propuestas agrupadas por issue_type",
    )
