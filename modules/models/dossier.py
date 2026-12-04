"""Modelo del Expediente Profesional Maestro (MasterDossier) e integridad referencial."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set
import uuid
from pydantic import BaseModel, ConfigDict, Field, model_validator

from modules.models.entities import (
    Certification,
    Education,
    ProfessionalIdentity,
    Project,
    Skill,
    WorkExperience,
)
from modules.models.traceability import DocumentSource, VerificationState


class MasterDossier(BaseModel):
    """Expediente Profesional Maestro: Fuente canónica y estructurada del perfil profesional.
    
    Consolida identidades, experiencias, formación, certificaciones, habilidades y proyectos
    junto con sus fuentes documentales originales y trazabilidad probatoria completa.
    """

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    dossier_id: str = Field(
        default_factory=lambda: f"dossier_{uuid.uuid4().hex[:12]}",
        description="Identificador único del expediente maestro",
    )
    version: str = Field(
        default="1.0.0",
        description="Versión del esquema del expediente",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de creación del expediente",
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de la última modificación",
    )
    sources: List[DocumentSource] = Field(
        default_factory=list,
        description="Documentos originales incorporados (CVs, certificados, diplomas)",
    )
    identity: Optional[ProfessionalIdentity] = Field(
        default=None,
        description="Identidad profesional consolidada y datos de contacto",
    )
    experiences: List[WorkExperience] = Field(
        default_factory=list,
        description="Historial de experiencias laborales",
    )
    education: List[Education] = Field(
        default_factory=list,
        description="Historial de formación académica",
    )
    certifications: List[Certification] = Field(
        default_factory=list,
        description="Certificaciones y credenciales profesionales",
    )
    skills: List[Skill] = Field(
        default_factory=list,
        description="Inventario de habilidades técnicas y blandas",
    )
    projects: List[Project] = Field(
        default_factory=list,
        description="Proyectos destacados personales y profesionales",
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Metadatos operativos o técnicos adicionales",
    )

    @model_validator(mode="after")
    def validate_dossier_integrity(self) -> "MasterDossier":
        """Valida identificadores únicos por colección e integridad referencial documental."""
        if not self.dossier_id or not self.dossier_id.strip():
            raise ValueError("dossier_id no puede ser una cadena vacía.")

        # 1. Unicidad de fuentes documentales
        source_ids = [s.document_id for s in self.sources]
        if len(source_ids) != len(set(source_ids)):
            duplicates = _find_duplicates(source_ids)
            raise ValueError(f"document_id duplicado en sources del expediente: {duplicates}")

        # 2. Unicidad en colecciones de entidades
        exp_ids = [e.experience_id for e in self.experiences]
        if len(exp_ids) != len(set(exp_ids)):
            duplicates = _find_duplicates(exp_ids)
            raise ValueError(f"experience_id duplicado en experiences del expediente: {duplicates}")

        edu_ids = [e.education_id for e in self.education]
        if len(edu_ids) != len(set(edu_ids)):
            duplicates = _find_duplicates(edu_ids)
            raise ValueError(f"education_id duplicado en education del expediente: {duplicates}")

        cert_ids = [c.certification_id for c in self.certifications]
        if len(cert_ids) != len(set(cert_ids)):
            duplicates = _find_duplicates(cert_ids)
            raise ValueError(f"certification_id duplicado en certifications del expediente: {duplicates}")

        skill_ids = [s.skill_id for s in self.skills]
        if len(skill_ids) != len(set(skill_ids)):
            duplicates = _find_duplicates(skill_ids)
            raise ValueError(f"skill_id duplicado en skills del expediente: {duplicates}")

        project_ids = [p.project_id for p in self.projects]
        if len(project_ids) != len(set(project_ids)):
            duplicates = _find_duplicates(project_ids)
            raise ValueError(f"project_id duplicado en projects del expediente: {duplicates}")

        # 3. Integridad referencial: toda evidencia debe apuntar a un document_id existente en sources
        known_sources: Set[str] = set(source_ids)
        referenced_doc_ids: List[str] = []

        if self.identity:
            referenced_doc_ids.extend(e.document_id for e in self.identity.traceability.evidences)

        for exp in self.experiences:
            referenced_doc_ids.extend(e.document_id for e in exp.traceability.evidences)
            for ach in exp.achievements:
                referenced_doc_ids.extend(e.document_id for e in ach.traceability.evidences)

        for edu in self.education:
            referenced_doc_ids.extend(e.document_id for e in edu.traceability.evidences)

        for cert in self.certifications:
            referenced_doc_ids.extend(e.document_id for e in cert.traceability.evidences)

        for sk in self.skills:
            referenced_doc_ids.extend(e.document_id for e in sk.traceability.evidences)

        for prj in self.projects:
            referenced_doc_ids.extend(e.document_id for e in prj.traceability.evidences)

        missing_sources = set(referenced_doc_ids) - known_sources
        if missing_sources:
            raise ValueError(
                f"Violación de integridad referencial: las siguientes fuentes documentales referenciadas en "
                f"evidencias no existen en 'sources' del expediente: {sorted(missing_sources)}"
            )

        return self

    def add_source(self, source: DocumentSource) -> None:
        """Agrega una nueva fuente documental garantizando unicidad de document_id."""
        if any(s.document_id == source.document_id for s in self.sources):
            raise ValueError(
                f"Ya existe una fuente con el document_id '{source.document_id}' en el expediente."
            )
        self.sources.append(source)
        self.updated_at = datetime.now(timezone.utc)

    def get_source(self, document_id: str) -> Optional[DocumentSource]:
        """Obtiene la fuente documental por su document_id."""
        for s in self.sources:
            if s.document_id == document_id:
                return s
        return None

    def add_experience(self, experience: WorkExperience) -> None:
        """Agrega una experiencia laboral preservando unicidad e integridad referencial."""
        if any(e.experience_id == experience.experience_id for e in self.experiences):
            raise ValueError(
                f"Ya existe una experiencia con el experience_id '{experience.experience_id}'."
            )
        self._check_item_evidences(experience.traceability.evidences)
        for ach in experience.achievements:
            self._check_item_evidences(ach.traceability.evidences)

        self.experiences.append(experience)
        self.updated_at = datetime.now(timezone.utc)

    def add_education(self, education: Education) -> None:
        """Agrega un registro educativo preservando unicidad e integridad referencial."""
        if any(e.education_id == education.education_id for e in self.education):
            raise ValueError(
                f"Ya existe una educación con el education_id '{education.education_id}'."
            )
        self._check_item_evidences(education.traceability.evidences)
        self.education.append(education)
        self.updated_at = datetime.now(timezone.utc)

    def add_certification(self, certification: Certification) -> None:
        """Agrega una certificación preservando unicidad e integridad referencial."""
        if any(c.certification_id == certification.certification_id for c in self.certifications):
            raise ValueError(
                f"Ya existe una certificación con el certification_id '{certification.certification_id}'."
            )
        self._check_item_evidences(certification.traceability.evidences)
        self.certifications.append(certification)
        self.updated_at = datetime.now(timezone.utc)

    def add_skill(self, skill: Skill) -> None:
        """Agrega una habilidad preservando unicidad e integridad referencial."""
        if any(s.skill_id == skill.skill_id for s in self.skills):
            raise ValueError(f"Ya existe una habilidad con el skill_id '{skill.skill_id}'.")
        self._check_item_evidences(skill.traceability.evidences)
        self.skills.append(skill)
        self.updated_at = datetime.now(timezone.utc)

    def add_project(self, project: Project) -> None:
        """Agrega un proyecto preservando unicidad e integridad referencial."""
        if any(p.project_id == project.project_id for p in self.projects):
            raise ValueError(f"Ya existe un proyecto con el project_id '{project.project_id}'.")
        self._check_item_evidences(project.traceability.evidences)
        self.projects.append(project)
        self.updated_at = datetime.now(timezone.utc)

    def set_identity(self, identity: ProfessionalIdentity) -> None:
        """Establece la identidad profesional verificando integridad referencial."""
        self._check_item_evidences(identity.traceability.evidences)
        self.identity = identity
        self.updated_at = datetime.now(timezone.utc)

    def get_verified_skills(self) -> List[Skill]:
        """Retorna exclusivamente las habilidades con estado 'verified'."""
        return [s for s in self.skills if s.traceability.status == VerificationState.VERIFIED]

    def get_verified_experiences(self) -> List[WorkExperience]:
        """Retorna exclusivamente las experiencias con estado 'verified'."""
        return [e for e in self.experiences if e.traceability.status == VerificationState.VERIFIED]

    def _check_item_evidences(self, evidences: list) -> None:
        """Verifica que las evidencias pertenezcan a fuentes registradas en el expediente."""
        known_sources = {s.document_id for s in self.sources}
        for ev in evidences:
            if ev.document_id not in known_sources:
                raise ValueError(
                    f"Violación de integridad referencial: la evidencia hace referencia a document_id "
                    f"'{ev.document_id}', el cual no existe en 'sources' del expediente."
                )


def _find_duplicates(items: List[str]) -> Set[str]:
    seen: Set[str] = set()
    return {x for x in items if x in seen or seen.add(x)}
