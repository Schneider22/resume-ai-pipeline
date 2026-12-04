"""Recuperador de hechos y evidencias desde el Expediente Profesional Maestro.

Consulta el expediente exclusivamente mediante DossierQueryAdapter (solo lectura),
conserva el estado de verificación real de cada hecho y resuelve sus referencias
documentales completas sin modificar ni promover evidencias pendientes.
"""

from __future__ import annotations

from datetime import date
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from modules.models.dates import is_current_indicator, parse_flexible_date
from modules.models.dossier import MasterDossier
from modules.models.entities import (
    Achievement,
    Certification,
    Education,
    Project,
    Skill,
    WorkExperience,
)
from modules.models.matching import EvidenceReference
from modules.models.traceability import Evidence, VerificationState
from modules.query_adapter import DossierQueryAdapter
from modules.reconciler import KNOWN_TECH_ALIASES, normalize_skill_name


MATCHING_TECH_ALIASES: Dict[str, str] = {
    **KNOWN_TECH_ALIASES,
    "spark": "apache spark",
    "apache spark": "apache spark",
    "airflow": "apache airflow",
    "apache airflow": "apache airflow",
    "kafka": "apache kafka",
    "apache kafka": "apache kafka",
    "s3": "amazon s3",
    "amazon s3": "amazon s3",
    "aws s3": "amazon s3",
    "redshift": "amazon redshift",
    "amazon redshift": "amazon redshift",
    "glue": "aws glue",
    "aws glue": "aws glue",
    "lambda": "aws lambda",
    "aws lambda": "aws lambda",
    "ms sql": "sql server",
    "mssql": "sql server",
    "cicd": "ci/cd",
    "ci/cd": "ci/cd",
    "k8": "kubernetes",
    "ml": "machine learning",
    "rest api": "rest apis",
    "rest apis": "rest apis",
}

_VERIFICATION_RANK: Dict[VerificationState, int] = {
    VerificationState.VERIFIED: 3,
    VerificationState.DECLARED: 2,
    VerificationState.PENDING_CONFIRMATION: 1,
    VerificationState.NOT_DEMONSTRATED: 0,
}


def strip_accents(text: str) -> str:
    """Elimina signos diacríticos manteniendo texto ASCII/UTF-8 comparable."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_matching_term(text: str) -> str:
    """Normaliza un término técnico o descriptivo reutilizando normalize_skill_name."""
    base = strip_accents(text).strip().lower()
    if base in MATCHING_TECH_ALIASES:
        return MATCHING_TECH_ALIASES[base]
    compact = re.sub(r"[\._\-\s]+", "", base)
    if compact in MATCHING_TECH_ALIASES:
        return MATCHING_TECH_ALIASES[compact]
    reconciled = normalize_skill_name(base)
    return MATCHING_TECH_ALIASES.get(reconciled, base)


def tokenize_terms(text: str) -> List[str]:
    """Tokeniza texto normalizado preservando palabras alfanuméricas significativas."""
    cleaned = strip_accents(text).lower()
    return re.findall(r"[a-z0-9\+\#/]+", cleaned)


def calculate_interval_years(
    start_date: Optional[str],
    end_date: Optional[str],
    is_current: bool = False,
    reference_date: Optional[date] = None,
) -> Optional[float]:
    """Calcula la duración en años de un rango de fechas sin alterar el modelo fuente."""
    if not start_date:
        return None
    ref = reference_date or date.today()
    try:
        d_start = parse_flexible_date(start_date, is_end=False)
    except ValueError:
        return None
    if d_start is None:
        return None

    if is_current or is_current_indicator(end_date):
        d_end = ref
    elif end_date:
        try:
            d_end = parse_flexible_date(end_date, is_end=True)
        except ValueError:
            return None
        if d_end is None:
            d_end = ref
    else:
        # Sin fecha fin explícita y sin indicador de vigencia actual, no asumir años completos
        return None

    if d_end < d_start:
        return 0.0
    days = (d_end - d_start).days + 1
    return round(days / 365.25, 2)


def merge_non_overlapping_years(
    intervals: Sequence[Tuple[date, date]],
) -> float:
    """Fusiona intervalos solapados y retorna la duración total neta en años."""
    if not intervals:
        return 0.0
    sorted_intervals = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: List[Tuple[date, date]] = [sorted_intervals[0]]
    for cur_start, cur_end in sorted_intervals[1:]:
        last_start, last_end = merged[-1]
        if cur_start <= last_end:
            merged[-1] = (last_start, max(last_end, cur_end))
        else:
            merged.append((cur_start, cur_end))

    total_days = sum((end - start).days + 1 for start, end in merged if end >= start)
    return round(total_days / 365.25, 2)


class RetrievedFact(BaseModel):
    """Representación inmutable de un hecho profesional recuperado con su procedencia."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_type: str = Field(
        description="Tipo de entidad origen (skill, experience, achievement, education, certification, project)"
    )
    entity_id: str = Field(description="Identificador único de la entidad en el expediente")
    display_label: str = Field(description="Etiqueta principal legible del hecho")
    searchable_terms: Tuple[str, ...] = Field(
        default_factory=tuple,
        description="Términos o frases directamente representativos del hecho",
    )
    context_texts: Tuple[str, ...] = Field(
        default_factory=tuple,
        description="Textos descriptivos adicionales asociados al hecho",
    )
    verification_status: VerificationState = Field(
        description="Estado de verificación original en el expediente"
    )
    validated_by: Optional[str] = Field(
        default=None, description="Validador humano si existe"
    )
    evidences: Tuple[EvidenceReference, ...] = Field(
        default_factory=tuple,
        description="Referencias documentales inmutables resueltas desde DocumentSource",
    )
    years_of_experience: Optional[float] = Field(
        default=None, ge=0.0, description="Duración demostrable en años si aplica"
    )
    start_date_parsed: Optional[date] = Field(default=None)
    end_date_parsed: Optional[date] = Field(default=None)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MatchingRetriever:
    """Recuperador de solo lectura sobre MasterDossier vía DossierQueryAdapter."""

    def __init__(self, reference_date: Optional[date] = None) -> None:
        self.reference_date = reference_date

    def retrieve_facts(
        self,
        dossier: MasterDossier,
        *,
        include_declared: bool = True,
        include_pending: bool = True,
    ) -> List[RetrievedFact]:
        """Recupera hechos admisibles desde el dossier sin modificar su estado.

        Excluye siempre entidades marcadas como VerificationState.NOT_DEMONSTRATED
        y nunca promueve hechos pendientes o declarados a verificados.
        """
        if not isinstance(dossier, MasterDossier):
            raise ValueError("Se requiere una instancia válida de MasterDossier.")

        adapter = DossierQueryAdapter(dossier)
        allowed_states: List[VerificationState] = [VerificationState.VERIFIED]
        if include_declared:
            allowed_states.append(VerificationState.DECLARED)
        if include_pending:
            allowed_states.append(VerificationState.PENDING_CONFIRMATION)

        facts: List[RetrievedFact] = []
        for state in allowed_states:
            grouped = adapter.get_facts_by_status(state)
            for skill in grouped["skills"]:
                facts.append(self._from_skill(adapter, skill))
            for exp in grouped["experiences"]:
                facts.append(self._from_experience(adapter, exp))
            for edu in grouped["education"]:
                facts.append(self._from_education(adapter, edu))
            for cert in grouped["certifications"]:
                facts.append(self._from_certification(adapter, cert))
            for proj in grouped["projects"]:
                facts.append(self._from_project(adapter, proj))

        # Los logros tienen su propio TraceabilityRecord independiente de la experiencia contenedora
        for exp in dossier.experiences:
            for ach in exp.achievements:
                ach_status = ach.traceability.status
                if ach_status in allowed_states:
                    facts.append(self._from_achievement(dossier, exp, ach))

        return sorted(
            facts,
            key=lambda f: (-_VERIFICATION_RANK[f.verification_status], f.entity_type, f.entity_id),
        )

    def _resolve_evidence_from_adapter(
        self,
        adapter: DossierQueryAdapter,
        entity_type: str,
        entity_id: str,
    ) -> Tuple[EvidenceReference, ...]:
        provenance = adapter.get_entity_provenance(entity_type, entity_id)
        if not provenance:
            return tuple()

        refs: List[EvidenceReference] = []
        for item in provenance.get("evidences", []):
            refs.append(
                EvidenceReference(
                    document_id=item["document_id"],
                    source_filename=item.get("source_filename"),
                    source_hash_sha256=item.get("source_hash"),
                    page_number=item.get("page_number"),
                    excerpt=item["excerpt"],
                    extraction_method=item.get("extraction_method") or "rule_based",
                )
            )
        return tuple(refs)

    def _resolve_evidence_direct(
        self,
        dossier: MasterDossier,
        evidences: Sequence[Evidence],
    ) -> Tuple[EvidenceReference, ...]:
        refs: List[EvidenceReference] = []
        for ev in evidences:
            doc_source = dossier.get_source(ev.document_id)
            refs.append(
                EvidenceReference(
                    document_id=ev.document_id,
                    source_filename=doc_source.filename if doc_source else None,
                    source_hash_sha256=doc_source.file_hash_sha256 if doc_source else None,
                    page_number=ev.page_number,
                    excerpt=ev.excerpt,
                    extraction_method=ev.extraction_method,
                )
            )
        return tuple(refs)

    def _parse_experience_interval(
        self,
        exp: WorkExperience,
    ) -> Tuple[Optional[date], Optional[date], Optional[float]]:
        ref = self.reference_date or date.today()
        d_start: Optional[date] = None
        d_end: Optional[date] = None
        try:
            d_start = parse_flexible_date(exp.start_date, is_end=False)
        except ValueError:
            d_start = None

        if exp.is_current or is_current_indicator(exp.end_date):
            d_end = ref
        elif exp.end_date:
            try:
                d_end = parse_flexible_date(exp.end_date, is_end=True)
            except ValueError:
                d_end = None

        years = calculate_interval_years(
            exp.start_date,
            exp.end_date,
            is_current=exp.is_current,
            reference_date=ref,
        )
        return d_start, d_end, years

    def _from_skill(self, adapter: DossierQueryAdapter, skill: Skill) -> RetrievedFact:
        evidences = self._resolve_evidence_from_adapter(adapter, "skill", skill.skill_id)
        terms = [skill.name]
        context = [c for c in (skill.category, skill.proficiency_level) if c]
        return RetrievedFact(
            entity_type="skill",
            entity_id=skill.skill_id,
            display_label=skill.name,
            searchable_terms=tuple(terms),
            context_texts=tuple(context),
            verification_status=skill.traceability.status,
            validated_by=skill.traceability.validated_by,
            evidences=evidences,
            years_of_experience=skill.years_of_experience,
            metadata={
                "category": skill.category,
                "proficiency_level": skill.proficiency_level,
            },
        )

    def _from_experience(self, adapter: DossierQueryAdapter, exp: WorkExperience) -> RetrievedFact:
        evidences = self._resolve_evidence_from_adapter(adapter, "experience", exp.experience_id)
        d_start, d_end, years = self._parse_experience_interval(exp)
        terms = [exp.position, *exp.technologies_used]
        context = [exp.company, *exp.responsibilities]
        return RetrievedFact(
            entity_type="experience",
            entity_id=exp.experience_id,
            display_label=f"{exp.position} @ {exp.company}",
            searchable_terms=tuple(t for t in terms if t and t.strip()),
            context_texts=tuple(c for c in context if c and c.strip()),
            verification_status=exp.traceability.status,
            validated_by=exp.traceability.validated_by,
            evidences=evidences,
            years_of_experience=years,
            start_date_parsed=d_start,
            end_date_parsed=d_end,
            metadata={
                "company": exp.company,
                "position": exp.position,
                "start_date": exp.start_date,
                "end_date": exp.end_date,
                "is_current": exp.is_current,
                "technologies_used": list(exp.technologies_used),
            },
        )

    def _from_achievement(
        self,
        dossier: MasterDossier,
        parent_exp: WorkExperience,
        ach: Achievement,
    ) -> RetrievedFact:
        evidences = self._resolve_evidence_direct(dossier, ach.traceability.evidences)
        terms = [*ach.technologies, ach.description]
        context = [c for c in (ach.context, ach.quantifiable_result, ach.kpi_metric, parent_exp.position, parent_exp.company) if c]
        return RetrievedFact(
            entity_type="achievement",
            entity_id=ach.achievement_id,
            display_label=ach.description,
            searchable_terms=tuple(t for t in terms if t and t.strip()),
            context_texts=tuple(context),
            verification_status=ach.traceability.status,
            validated_by=ach.traceability.validated_by,
            evidences=evidences,
            metadata={"parent_experience_id": parent_exp.experience_id},
        )

    def _from_education(self, adapter: DossierQueryAdapter, edu: Education) -> RetrievedFact:
        evidences = self._resolve_evidence_from_adapter(adapter, "education", edu.education_id)
        terms = [t for t in (edu.degree, edu.field_of_study) if t]
        if edu.degree and edu.field_of_study:
            terms.insert(0, f"{edu.degree} in {edu.field_of_study}")
        context = [edu.institution, *edu.honors]
        return RetrievedFact(
            entity_type="education",
            entity_id=edu.education_id,
            display_label=f"{edu.degree} — {edu.institution}",
            searchable_terms=tuple(terms),
            context_texts=tuple(c for c in context if c and c.strip()),
            verification_status=edu.traceability.status,
            validated_by=edu.traceability.validated_by,
            evidences=evidences,
            metadata={"is_completed": edu.is_completed, "field_of_study": edu.field_of_study},
        )

    def _from_certification(self, adapter: DossierQueryAdapter, cert: Certification) -> RetrievedFact:
        evidences = self._resolve_evidence_from_adapter(adapter, "certification", cert.certification_id)
        terms = [cert.name]
        context = [c for c in (cert.issuing_organization, cert.credential_id) if c]
        return RetrievedFact(
            entity_type="certification",
            entity_id=cert.certification_id,
            display_label=f"{cert.name} ({cert.issuing_organization})",
            searchable_terms=tuple(terms),
            context_texts=tuple(context),
            verification_status=cert.traceability.status,
            validated_by=cert.traceability.validated_by,
            evidences=evidences,
            metadata={"issuing_organization": cert.issuing_organization},
        )

    def _from_project(self, adapter: DossierQueryAdapter, proj: Project) -> RetrievedFact:
        evidences = self._resolve_evidence_from_adapter(adapter, "project", proj.project_id)
        terms = [proj.name, *proj.technologies]
        context = [c for c in (proj.description, proj.role, proj.architecture_summary, proj.results) if c]
        return RetrievedFact(
            entity_type="project",
            entity_id=proj.project_id,
            display_label=proj.name,
            searchable_terms=tuple(t for t in terms if t and t.strip()),
            context_texts=tuple(context),
            verification_status=proj.traceability.status,
            validated_by=proj.traceability.validated_by,
            evidences=evidences,
            metadata={"technologies": list(proj.technologies)},
        )
