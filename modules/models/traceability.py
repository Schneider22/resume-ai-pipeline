"""Modelos de trazabilidad, evidencia y control de verificación documental."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class VerificationState(str, Enum):
    """Estados estrictos de verificación para entidades del expediente."""

    VERIFIED = "verified"
    DECLARED = "declared"
    PENDING_CONFIRMATION = "pending_confirmation"
    NOT_DEMONSTRATED = "not_demonstrated"


class DocumentSource(BaseModel):
    """Fuente documental física o digital incorporada al expediente maestro."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    document_id: str = Field(description="Identificador único del documento")
    filename: str = Field(description="Nombre original del archivo")
    file_hash_sha256: str = Field(description="Hash criptográfico SHA-256 del contenido")
    mime_type: Optional[str] = Field(default=None, description="Tipo MIME del documento")
    document_type: str = Field(
        default="resume",
        description="Tipo de documento (resume, certificate, contract, portfolio, other)",
    )
    uploaded_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de ingesta del documento",
    )
    page_count: Optional[int] = Field(default=None, description="Número de páginas detectadas")
    metadata: Dict[str, Any] = Field(
        default_factory=dict, description="Metadatos técnicos y contextuales adicionales"
    )

    @model_validator(mode="after")
    def validate_non_empty_ids(self) -> "DocumentSource":
        if not self.document_id or not self.document_id.strip():
            raise ValueError("document_id no puede ser una cadena vacía.")
        if not self.file_hash_sha256 or not self.file_hash_sha256.strip():
            raise ValueError("file_hash_sha256 no puede ser una cadena vacía.")
        return self


class Evidence(BaseModel):
    """Fragmento o soporte documental específico que respalda una afirmación."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    document_id: str = Field(description="Referencia al document_id de DocumentSource")
    excerpt: str = Field(description="Cita textual o extracto que sustenta el dato")
    page_number: Optional[int] = Field(
        default=None, description="Número de página donde se localiza el extracto"
    )
    section: Optional[str] = Field(
        default=None, description="Sección o encabezado donde se extrajo"
    )
    extraction_method: str = Field(
        default="rule_based",
        description="Método de extracción (ocr, rule_based, llm_extraction, manual)",
    )
    extracted_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Momento en que se capturó la evidencia",
    )
    confidence_score: Optional[float] = Field(
        default=None, ge=0.0, le=1.0, description="Nivel de certeza de la extracción (0.0 a 1.0)"
    )

    @model_validator(mode="after")
    def validate_non_empty(self) -> "Evidence":
        if not self.document_id or not self.document_id.strip():
            raise ValueError("document_id no puede ser vacío en Evidence.")
        if not self.excerpt or not self.excerpt.strip():
            raise ValueError("excerpt no puede ser vacío en Evidence.")
        return self


class TraceabilityRecord(BaseModel):
    """Historial de trazabilidad, estado y auditoría asociado a cualquier dato profesional."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    status: VerificationState = Field(
        default=VerificationState.PENDING_CONFIRMATION,
        description="Estado de verificación actual (por defecto pending_confirmation)",
    )
    evidences: List[Evidence] = Field(
        default_factory=list,
        description="Lista de evidencias documentales que respaldan este registro",
    )
    validated_by: Optional[str] = Field(
        default=None,
        description="Identificador del revisor humano o proceso autorizado que validó el dato",
    )
    validated_at: Optional[datetime] = Field(
        default=None, description="Fecha y hora de la validación"
    )
    last_updated: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Última modificación del estado de trazabilidad",
    )
    validation_notes: Optional[str] = Field(
        default=None, description="Observaciones o justificativo de la validación"
    )

    @model_validator(mode="after")
    def validate_consistency(self) -> "TraceabilityRecord":
        """Garantiza que el estado verificado cuente obligatoriamente con evidencia y validador."""
        if self.status == VerificationState.VERIFIED:
            if not self.evidences:
                raise ValueError(
                    "Un registro no puede tener estado 'verified' sin al menos una evidencia documental."
                )
            if not self.validated_by or not self.validated_by.strip():
                raise ValueError(
                    "Un registro no puede tener estado 'verified' sin identificar al validador (validated_by)."
                )
        return self

    def add_evidence(self, evidence: Evidence) -> None:
        """Agrega una nueva evidencia documental y actualiza la marca temporal."""
        self.evidences.append(evidence)
        self.last_updated = datetime.now(timezone.utc)

    def verify(
        self,
        validated_by: str,
        notes: Optional[str] = None,
        when: Optional[datetime] = None,
    ) -> None:
        """Transiciona el estado a 'verified' exigiendo validador y evidencias existentes."""
        if not self.evidences:
            raise ValueError(
                "No se puede transicionar a 'verified' sin al menos una evidencia documental asociada."
            )
        if not validated_by or not validated_by.strip():
            raise ValueError(
                "Se requiere identificar al validador (validated_by) para verificar el registro."
            )

        now = when or datetime.now(timezone.utc)
        self.validated_by = validated_by.strip()
        self.status = VerificationState.VERIFIED
        self.validated_at = now
        self.last_updated = now
        if notes:
            self.validation_notes = notes

    def declare(
        self,
        declared_by: Optional[str] = None,
        notes: Optional[str] = None,
        when: Optional[datetime] = None,
    ) -> None:
        """Transiciona el estado a 'declared' (afirmado por el usuario sin soporte documental)."""
        now = when or datetime.now(timezone.utc)
        if declared_by:
            self.validated_by = declared_by.strip()
        self.status = VerificationState.DECLARED
        self.last_updated = now
        if notes:
            self.validation_notes = notes

    def mark_not_demonstrated(
        self,
        notes: Optional[str] = None,
        when: Optional[datetime] = None,
    ) -> None:
        """Transiciona el estado a 'not_demonstrated'."""
        now = when or datetime.now(timezone.utc)
        self.status = VerificationState.NOT_DEMONSTRATED
        self.last_updated = now
        if notes:
            self.validation_notes = notes

    def mark_pending(
        self,
        notes: Optional[str] = None,
        when: Optional[datetime] = None,
    ) -> None:
        """Restablece el estado a 'pending_confirmation'."""
        now = when or datetime.now(timezone.utc)
        self.status = VerificationState.PENDING_CONFIRMATION
        self.last_updated = now
        if notes:
            self.validation_notes = notes
