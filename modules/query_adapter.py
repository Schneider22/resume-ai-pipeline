"""Adaptador de consulta para el Expediente Profesional Maestro.

Proporciona consultas de solo lectura orientadas a estados de verificación,
trazabilidad y procedencia documental de los hechos profesionales consolidados.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from modules.models.dossier import MasterDossier
from modules.models.entities import (
    Certification,
    Education,
    Project,
    Skill,
    WorkExperience,
)
from modules.models.traceability import VerificationState


class DossierQueryAdapter:
    """Interfaz de consulta e inspección de hechos profesionales y estados de verificación."""

    def __init__(self, dossier: MasterDossier) -> None:
        self.dossier = dossier

    def get_verified_experiences(self) -> List[WorkExperience]:
        """Retorna exclusivamente las experiencias laborales con estado 'verified'."""
        return [e for e in self.dossier.experiences if e.traceability.status == VerificationState.VERIFIED]

    def get_verified_skills(self) -> List[Skill]:
        """Retorna exclusivamente las habilidades con estado 'verified'."""
        return [s for s in self.dossier.skills if s.traceability.status == VerificationState.VERIFIED]

    def get_verified_education(self) -> List[Education]:
        """Retorna exclusivamente los títulos educativos con estado 'verified'."""
        return [e for e in self.dossier.education if e.traceability.status == VerificationState.VERIFIED]

    def get_verified_certifications(self) -> List[Certification]:
        """Retorna exclusivamente las certificaciones con estado 'verified'."""
        return [c for c in self.dossier.certifications if c.traceability.status == VerificationState.VERIFIED]

    def get_verified_projects(self) -> List[Project]:
        """Retorna exclusivamente los proyectos con estado 'verified'."""
        return [p for p in self.dossier.projects if p.traceability.status == VerificationState.VERIFIED]

    def get_facts_by_status(self, status: VerificationState) -> Dict[str, List[Any]]:
        """Retorna todos los hechos agrupados por tipo que coincidan con el estado solicitado."""
        return {
            "experiences": [e for e in self.dossier.experiences if e.traceability.status == status],
            "education": [e for e in self.dossier.education if e.traceability.status == status],
            "certifications": [c for c in self.dossier.certifications if c.traceability.status == status],
            "skills": [s for s in self.dossier.skills if s.traceability.status == status],
            "projects": [p for p in self.dossier.projects if p.traceability.status == status],
        }

    def get_pending_facts(self) -> Dict[str, List[Any]]:
        """Retorna todos los hechos pendientes de confirmación."""
        return self.get_facts_by_status(VerificationState.PENDING_CONFIRMATION)

    def get_declared_facts(self) -> Dict[str, List[Any]]:
        """Retorna todos los hechos afirmados en estado declared."""
        return self.get_facts_by_status(VerificationState.DECLARED)

    def get_entity_provenance(self, entity_type: str, entity_id: str) -> Optional[Dict[str, Any]]:
        """Retorna el detalle de una entidad junto con sus fuentes documentales y citas exactas."""
        entity = None
        e_type = entity_type.lower().strip()

        if e_type in ("experience", "work_experience"):
            for exp in self.dossier.experiences:
                if exp.experience_id == entity_id:
                    entity = exp
                    break
        elif e_type in ("skill", "skills"):
            for sk in self.dossier.skills:
                if sk.skill_id == entity_id:
                    entity = sk
                    break
        elif e_type == "education":
            for edu in self.dossier.education:
                if edu.education_id == entity_id:
                    entity = edu
                    break
        elif e_type in ("certification", "certifications"):
            for cert in self.dossier.certifications:
                if cert.certification_id == entity_id:
                    entity = cert
                    break
        elif e_type in ("project", "projects"):
            for prj in self.dossier.projects:
                if prj.project_id == entity_id:
                    entity = prj
                    break

        if entity is None:
            return None

        # Resolver cada evidencia contra su DocumentSource en el dossier
        provenance_sources = []
        for ev in entity.traceability.evidences:
            doc_source = self.dossier.get_source(ev.document_id)
            provenance_sources.append({
                "document_id": ev.document_id,
                "excerpt": ev.excerpt,
                "page_number": ev.page_number,
                "extraction_method": ev.extraction_method,
                "source_filename": doc_source.filename if doc_source else None,
                "source_hash": doc_source.file_hash_sha256 if doc_source else None,
                "source_type": doc_source.document_type if doc_source else None,
            })

        return {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "status": entity.traceability.status.value,
            "validated_by": entity.traceability.validated_by,
            "validated_at": entity.traceability.validated_at,
            "validation_notes": entity.traceability.validation_notes,
            "evidences": provenance_sources,
            "entity_data": entity.model_dump(mode="json"),
        }

    def get_verification_summary(self) -> Dict[str, Dict[str, int]]:
        """Genera un resumen estadístico de la cantidad de hechos por tipo y estado de verificación."""
        summary: Dict[str, Dict[str, int]] = {}
        collections = {
            "experiences": self.dossier.experiences,
            "education": self.dossier.education,
            "certifications": self.dossier.certifications,
            "skills": self.dossier.skills,
            "projects": self.dossier.projects,
        }

        for col_name, items in collections.items():
            col_stats = {state.value: 0 for state in VerificationState}
            for item in items:
                col_stats[item.traceability.status.value] += 1
            summary[col_name] = col_stats

        return summary
