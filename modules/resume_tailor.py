"""Optimizador curricular adaptativo y trazable (Incremento 4).

Construye una propuesta estructurada (TailoredResumeProposal) adaptada a los
requisitos de una vacante a partir de MatchingReport y MasterDossier,
priorizando hechos pertinentes, optimizando terminología ATS sin alterar hechos
documentados y conservando intactas brechas y referencias de origen.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from modules.matching_engine import (
    FulfillmentStatus,
    classify_fulfillment,
    clean_requirement_phrase,
)
from modules.matching_retriever import (
    MATCHING_TECH_ALIASES,
    MatchingRetriever,
    normalize_matching_term,
    strip_accents,
)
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
    IdentifiedGap,
    MatchingReport,
    MatchType,
    RequirementMatchResult,
    RequirementPriority,
)
from modules.models.traceability import Evidence, VerificationState


class ClaimCategory(str, Enum):
    """Categorías de afirmaciones emitidas dentro de la propuesta curricular."""

    IDENTITY = "identity"
    SUMMARY = "summary"
    EXPERIENCE = "experience"
    ACHIEVEMENT = "achievement"
    SKILL = "skill"
    EDUCATION = "education"
    CERTIFICATION = "certification"
    PROJECT = "project"


_STATE_PRIORITY: Dict[VerificationState, int] = {
    VerificationState.VERIFIED: 3,
    VerificationState.DECLARED: 2,
    VerificationState.PENDING_CONFIRMATION: 1,
    VerificationState.NOT_DEMONSTRATED: 0,
}


class TailoredClaim(BaseModel):
    """Afirmación atómica y trazable incluida en la propuesta de hoja de vida."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str = Field(description="Identificador único de la afirmación en la propuesta")
    category: ClaimCategory = Field(description="Categoría de la afirmación")
    text: str = Field(description="Texto de la afirmación presentada en el CV adaptado")
    source_entity_type: Optional[str] = Field(
        default=None,
        description="Tipo de entidad origen en MasterDossier (experience, achievement, skill, etc.)",
    )
    source_entity_id: Optional[str] = Field(
        default=None,
        description="Identificador exacto de la entidad en MasterDossier",
    )
    parent_entity_id: Optional[str] = Field(
        default=None,
        description="Identificador padre si es subentidad (ej. experience_id de un logro)",
    )
    verification_status: VerificationState = Field(
        default=VerificationState.PENDING_CONFIRMATION,
        description="Estado probatorio real en MasterDossier (nunca promovido automáticamente)",
    )
    evidences: List[EvidenceReference] = Field(
        default_factory=list,
        description="Referencias documentales originales que respaldan la afirmación",
    )
    matched_requirement_ids: List[str] = Field(
        default_factory=list,
        description="Requisitos de la vacante relacionados con esta afirmación",
    )
    ats_keywords_matched: List[str] = Field(
        default_factory=list,
        description="Palabras clave ATS cubiertas por este hecho",
    )
    relevance_score: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def validate_claim_text(self) -> "TailoredClaim":
        if not self.claim_id or not self.claim_id.strip():
            raise ValueError("claim_id no puede ser vacío.")
        if not self.text or not self.text.strip():
            raise ValueError("text no puede ser vacío.")
        return self


class TailoredExperienceItem(BaseModel):
    """Experiencia laboral priorizada preservando datos históricos exactos."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    experience_id: str
    company: str
    position: str
    start_date: str
    end_date: Optional[str] = None
    is_current: bool = False
    location: Optional[str] = None
    verification_status: VerificationState
    evidences: List[EvidenceReference] = Field(default_factory=list)
    responsibilities: List[TailoredClaim] = Field(default_factory=list)
    achievements: List[TailoredClaim] = Field(default_factory=list)
    technologies_used: List[str] = Field(default_factory=list)
    matched_requirement_ids: List[str] = Field(default_factory=list)
    relevance_score: float = Field(default=0.0, ge=0.0)


class TailoredSkillItem(BaseModel):
    """Habilidad priorizada con etiqueta ATS trazable al nombre original."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    skill_id: str
    original_name: str
    ats_display_name: str
    category: Optional[str] = None
    proficiency_level: Optional[str] = None
    years_of_experience: Optional[float] = None
    verification_status: VerificationState
    evidences: List[EvidenceReference] = Field(default_factory=list)
    matched_requirement_ids: List[str] = Field(default_factory=list)
    relevance_score: float = Field(default=0.0, ge=0.0)


class TailoredEducationItem(BaseModel):
    """Formación académica preservada sin alteración de títulos ni fechas."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    education_id: str
    institution: str
    degree: str
    field_of_study: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    is_completed: bool = True
    verification_status: VerificationState
    evidences: List[EvidenceReference] = Field(default_factory=list)
    matched_requirement_ids: List[str] = Field(default_factory=list)
    relevance_score: float = Field(default=0.0, ge=0.0)


class TailoredCertificationItem(BaseModel):
    """Certificación preservada exactamente como consta en el expediente."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    certification_id: str
    name: str
    issuing_organization: str
    issue_date: Optional[str] = None
    expiration_date: Optional[str] = None
    credential_id: Optional[str] = None
    does_not_expire: bool = False
    verification_status: VerificationState
    evidences: List[EvidenceReference] = Field(default_factory=list)
    matched_requirement_ids: List[str] = Field(default_factory=list)
    relevance_score: float = Field(default=0.0, ge=0.0)


class TailoredProjectItem(BaseModel):
    """Proyecto relevante preservando descripción, rol, resultados y stack real."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project_id: str
    name: str
    description: str
    role: Optional[str] = None
    technologies: List[str] = Field(default_factory=list)
    results: Optional[str] = None
    url: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    verification_status: VerificationState
    evidences: List[EvidenceReference] = Field(default_factory=list)
    matched_requirement_ids: List[str] = Field(default_factory=list)
    relevance_score: float = Field(default=0.0, ge=0.0)


class TailoredResumeProposal(BaseModel):
    """Propuesta estructurada, validable y trazable de hoja de vida adaptada."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal_id: str = Field(
        default_factory=lambda: f"tailor_{uuid.uuid4().hex[:10]}",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )
    target_job_identifier: str
    target_company: Optional[str] = None
    dossier_id: str
    dossier_version: str
    dossier_content_hash: str
    matching_report_id: str

    identity: Optional[ProfessionalIdentity] = None
    headline: str
    professional_summary: str
    summary_claims: List[TailoredClaim] = Field(default_factory=list)

    experiences: List[TailoredExperienceItem] = Field(default_factory=list)
    skills: List[TailoredSkillItem] = Field(default_factory=list)
    education: List[TailoredEducationItem] = Field(default_factory=list)
    certifications: List[TailoredCertificationItem] = Field(default_factory=list)
    projects: List[TailoredProjectItem] = Field(default_factory=list)

    ats_keywords_included: List[str] = Field(default_factory=list)
    unresolved_gaps: List[IdentifiedGap] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)
    claims_index: List[TailoredClaim] = Field(default_factory=list)


class ResumeTailor:
    """Genera propuestas curriculares adaptadas sin mutar el dossier ni inventar hechos."""

    def __init__(self, retriever: Optional[MatchingRetriever] = None) -> None:
        self.retriever = retriever or MatchingRetriever()
        self.logger = logging.getLogger("ResumeAI")

    def tailor(
        self,
        matching_report: MatchingReport,
        dossier: MasterDossier,
        *,
        include_declared: bool = True,
        include_pending: bool = True,
        only_verified: bool = False,
        max_experiences: int = 6,
        max_skills: int = 25,
        max_projects: int = 4,
    ) -> TailoredResumeProposal:
        """Construye una propuesta estructurada priorizada según MatchingReport."""
        if not isinstance(matching_report, MatchingReport):
            raise ValueError("Se requiere una instancia válida de MatchingReport.")
        if not isinstance(dossier, MasterDossier):
            raise ValueError("Se requiere una instancia válida de MasterDossier.")
        if max_experiences < 1 or max_skills < 1 or max_projects < 0:
            raise ValueError("Los límites de selección deben ser válidos (max_experiences>=1, max_skills>=1, max_projects>=0).")

        if matching_report.dossier_id != dossier.dossier_id:
            raise ValueError(
                f"Inconsistencia entre expediente del reporte ('{matching_report.dossier_id}') "
                f"y dossier recibido ('{dossier.dossier_id}')."
            )

        allowed_states: Set[VerificationState] = {VerificationState.VERIFIED}
        if not only_verified:
            if include_declared:
                allowed_states.add(VerificationState.DECLARED)
            if include_pending:
                allowed_states.add(VerificationState.PENDING_CONFIRMATION)

        dossier_hash = hashlib.sha256(dossier.model_dump_json().encode("utf-8")).hexdigest()
        entity_matches = self._index_entity_matches(matching_report)
        target_terms = self._extract_target_terms(matching_report)

        experiences = self._build_experiences(
            dossier, entity_matches, target_terms, allowed_states, max_experiences
        )
        skills = self._build_skills(
            dossier, entity_matches, target_terms, allowed_states, max_skills
        )
        education = self._build_education(dossier, entity_matches, allowed_states)
        certifications = self._build_certifications(dossier, entity_matches, allowed_states)
        projects = self._build_projects(
            dossier, entity_matches, target_terms, allowed_states, max_projects
        )

        headline = self._build_headline(dossier, experiences)
        summary_text, summary_claims = self._build_grounded_summary(
            dossier=dossier,
            matching_report=matching_report,
            experiences=experiences,
            skills=skills,
            certifications=certifications,
            allowed_states=allowed_states,
        )

        ats_keywords = self._collect_ats_keywords(matching_report, skills, experiences, projects, certifications)
        limitations = self._build_limitations(
            matching_report, experiences, skills, education, certifications, projects, only_verified
        )
        claims_index = self._compile_claims_index(
            summary_claims=summary_claims,
            experiences=experiences,
            skills=skills,
            education=education,
            certifications=certifications,
            projects=projects,
        )

        return TailoredResumeProposal(
            target_job_identifier=matching_report.job_identifier,
            target_company=matching_report.company_name,
            dossier_id=dossier.dossier_id,
            dossier_version=dossier.version,
            dossier_content_hash=dossier_hash,
            matching_report_id=matching_report.report_id,
            identity=dossier.identity.model_copy(deep=True) if dossier.identity else None,
            headline=headline,
            professional_summary=summary_text,
            summary_claims=summary_claims,
            experiences=experiences,
            skills=skills,
            education=education,
            certifications=certifications,
            projects=projects,
            ats_keywords_included=ats_keywords,
            unresolved_gaps=list(matching_report.gaps),
            limitations=limitations,
            claims_index=claims_index,
        )

    # ------------------------------------------------------------------
    # Indexación desde MatchingReport (sin inventar pesos ni relaciones)
    # ------------------------------------------------------------------

    def _index_entity_matches(
        self,
        report: MatchingReport,
    ) -> Dict[Tuple[str, str], List[RequirementMatchResult]]:
        mapping: Dict[Tuple[str, str], List[RequirementMatchResult]] = {}
        for res in report.requirement_matches:
            if res.match_type == MatchType.NOT_DEMONSTRATED:
                continue
            for ref in res.matched_entities:
                key = (ref.entity_type, ref.entity_id)
                mapping.setdefault(key, []).append(res)
        return mapping

    def _extract_target_terms(self, report: MatchingReport) -> Dict[str, RequirementPriority]:
        terms: Dict[str, RequirementPriority] = {}
        for res in report.requirement_matches:
            clean = clean_requirement_phrase(res.raw_requirement_text)
            if clean:
                norm = normalize_matching_term(clean)
                prev = terms.get(norm)
                if prev is None or res.priority == RequirementPriority.MANDATORY:
                    terms[norm] = res.priority
        return terms

    def _entity_relevance_score(
        self,
        entity_type: str,
        entity_id: str,
        status: VerificationState,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
    ) -> Tuple[float, List[str]]:
        matched = entity_matches.get((entity_type, entity_id), [])
        score = float(_STATE_PRIORITY[status]) * 2.0
        req_ids: List[str] = []
        for m in matched:
            req_ids.append(m.requirement_id)
            weight = 4.0 if m.priority == RequirementPriority.MANDATORY else 2.0
            score += weight * m.similarity_score
        return round(score, 4), sorted(set(req_ids))

    def _resolve_evidences(
        self,
        dossier: MasterDossier,
        evidences: Sequence[Evidence],
    ) -> List[EvidenceReference]:
        refs: List[EvidenceReference] = []
        for ev in evidences:
            src = dossier.get_source(ev.document_id)
            refs.append(
                EvidenceReference(
                    document_id=ev.document_id,
                    source_filename=src.filename if src else None,
                    source_hash_sha256=src.file_hash_sha256 if src else None,
                    page_number=ev.page_number,
                    excerpt=ev.excerpt,
                    extraction_method=ev.extraction_method,
                )
            )
        return refs

    # ------------------------------------------------------------------
    # Construcción por sección preservando datos exactos
    # ------------------------------------------------------------------

    def _build_experiences(
        self,
        dossier: MasterDossier,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        target_terms: Dict[str, RequirementPriority],
        allowed_states: Set[VerificationState],
        max_experiences: int,
    ) -> List[TailoredExperienceItem]:
        items: List[TailoredExperienceItem] = []
        for exp in dossier.experiences:
            exp_status = exp.traceability.status
            if exp_status not in allowed_states:
                continue

            base_score, exp_reqs = self._entity_relevance_score(
                "experience", exp.experience_id, exp_status, entity_matches
            )
            exp_evs = self._resolve_evidences(dossier, exp.traceability.evidences)

            resp_claims = self._build_responsibility_claims(exp, exp_evs, exp_reqs, target_terms)
            ach_claims, ach_bonus, ach_reqs = self._build_achievement_claims(
                dossier, exp, entity_matches, target_terms, allowed_states
            )
            ordered_techs = self._order_terms_for_ats(exp.technologies_used, target_terms)
            tech_bonus = sum(
                1.0 for t in exp.technologies_used if normalize_matching_term(t) in target_terms
            )

            all_reqs = sorted(set(exp_reqs) | ach_reqs)
            total_score = round(base_score + ach_bonus + tech_bonus, 4)

            items.append(
                TailoredExperienceItem(
                    experience_id=exp.experience_id,
                    company=exp.company,
                    position=exp.position,
                    start_date=exp.start_date,
                    end_date=exp.end_date,
                    is_current=exp.is_current,
                    location=exp.location,
                    verification_status=exp_status,
                    evidences=exp_evs,
                    responsibilities=resp_claims,
                    achievements=ach_claims,
                    technologies_used=ordered_techs,
                    matched_requirement_ids=all_reqs,
                    relevance_score=total_score,
                )
            )

        items.sort(
            key=lambda it: (
                -_STATE_PRIORITY[it.verification_status],
                -it.relevance_score,
                it.start_date,
            )
        )
        return items[:max_experiences]

    def _build_responsibility_claims(
        self,
        exp: WorkExperience,
        exp_evs: List[EvidenceReference],
        exp_reqs: List[str],
        target_terms: Dict[str, RequirementPriority],
    ) -> List[TailoredClaim]:
        scored: List[Tuple[float, int, TailoredClaim]] = []
        for idx, resp in enumerate(exp.responsibilities):
            text = resp.strip()
            if not text:
                continue
            matched_kws = self._find_keywords_in_text(text, target_terms)
            score = sum(
                3.0 if target_terms[k] == RequirementPriority.MANDATORY else 1.5
                for k in matched_kws
            ) + float(_STATE_PRIORITY[exp.traceability.status])
            claim = TailoredClaim(
                claim_id=f"clm_{exp.experience_id}_resp_{idx:02d}",
                category=ClaimCategory.EXPERIENCE,
                text=text,
                source_entity_type="experience",
                source_entity_id=exp.experience_id,
                verification_status=exp.traceability.status,
                evidences=exp_evs,
                matched_requirement_ids=exp_reqs,
                ats_keywords_matched=matched_kws,
                relevance_score=round(score, 4),
            )
            scored.append((score, idx, claim))

        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [pair[2] for pair in scored]

    def _build_achievement_claims(
        self,
        dossier: MasterDossier,
        exp: WorkExperience,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        target_terms: Dict[str, RequirementPriority],
        allowed_states: Set[VerificationState],
    ) -> Tuple[List[TailoredClaim], float, Set[str]]:
        scored: List[Tuple[float, TailoredClaim]] = []
        total_bonus = 0.0
        reqs_acc: Set[str] = set()

        for ach in exp.achievements:
            ach_status = ach.traceability.status
            if ach_status not in allowed_states:
                continue

            ach_score, ach_reqs = self._entity_relevance_score(
                "achievement", ach.achievement_id, ach_status, entity_matches
            )
            reqs_acc.update(ach_reqs)
            text = self._format_achievement_text(ach)
            matched_kws = self._find_keywords_in_text(
                f"{text} {' '.join(ach.technologies)}", target_terms
            )
            ach_score += len(matched_kws) * 1.5
            total_bonus += ach_score * 0.25

            ach_evs = self._resolve_evidences(dossier, ach.traceability.evidences)
            claim = TailoredClaim(
                claim_id=f"clm_{ach.achievement_id}",
                category=ClaimCategory.ACHIEVEMENT,
                text=text,
                source_entity_type="achievement",
                source_entity_id=ach.achievement_id,
                parent_entity_id=exp.experience_id,
                verification_status=ach_status,
                evidences=ach_evs,
                matched_requirement_ids=ach_reqs,
                ats_keywords_matched=matched_kws,
                relevance_score=round(ach_score, 4),
            )
            scored.append((ach_score, claim))

        scored.sort(key=lambda pair: (-_STATE_PRIORITY[pair[1].verification_status], -pair[0]))
        return [pair[1] for pair in scored], total_bonus, reqs_acc

    def _format_achievement_text(self, ach: Achievement) -> str:
        parts = [ach.description.strip()]
        if ach.quantifiable_result and ach.quantifiable_result.strip():
            qr = ach.quantifiable_result.strip()
            if qr.lower() not in ach.description.lower():
                parts.append(f"Resultado: {qr}")
        if ach.kpi_metric and ach.kpi_metric.strip():
            kpi = ach.kpi_metric.strip()
            if kpi.lower() not in ach.description.lower():
                parts.append(f"Métrica: {kpi}")
        return " | ".join(parts)

    def _build_skills(
        self,
        dossier: MasterDossier,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        target_terms: Dict[str, RequirementPriority],
        allowed_states: Set[VerificationState],
        max_skills: int,
    ) -> List[TailoredSkillItem]:
        items: List[TailoredSkillItem] = []
        # Mapear términos exactos de la oferta por término normalizado para enriquecer etiqueta ATS fielmente
        norm_to_offer_term: Dict[str, str] = {}
        for matches in entity_matches.values():
            for m in matches:
                clean = clean_requirement_phrase(m.raw_requirement_text)
                if clean:
                    norm_to_offer_term.setdefault(normalize_matching_term(clean), clean)

        for sk in dossier.skills:
            status = sk.traceability.status
            if status not in allowed_states:
                continue

            score, req_ids = self._entity_relevance_score("skill", sk.skill_id, status, entity_matches)
            norm_sk = normalize_matching_term(sk.name)
            if norm_sk in target_terms:
                score += 3.0 if target_terms[norm_sk] == RequirementPriority.MANDATORY else 1.5

            ats_label = self._format_ats_skill_name(sk.name, norm_to_offer_term)
            evs = self._resolve_evidences(dossier, sk.traceability.evidences)

            items.append(
                TailoredSkillItem(
                    skill_id=sk.skill_id,
                    original_name=sk.name,
                    ats_display_name=ats_label,
                    category=sk.category,
                    proficiency_level=sk.proficiency_level,
                    years_of_experience=sk.years_of_experience,
                    verification_status=status,
                    evidences=evs,
                    matched_requirement_ids=req_ids,
                    relevance_score=round(score, 4),
                )
            )

        items.sort(
            key=lambda s: (
                -_STATE_PRIORITY[s.verification_status],
                -s.relevance_score,
                s.original_name.lower(),
            )
        )
        return items[:max_skills]

    def _format_ats_skill_name(
        self,
        original_name: str,
        norm_to_offer_term: Dict[str, str],
    ) -> str:
        norm = normalize_matching_term(original_name)
        offer_term = norm_to_offer_term.get(norm)
        if offer_term and strip_accents(offer_term).lower() != strip_accents(original_name).lower():
            return f"{original_name} ({offer_term})"
        canonical = MATCHING_TECH_ALIASES.get(original_name.strip().lower())
        if canonical and canonical != original_name.strip().lower():
            return f"{original_name} ({canonical})"
        return original_name

    def _build_education(
        self,
        dossier: MasterDossier,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        allowed_states: Set[VerificationState],
    ) -> List[TailoredEducationItem]:
        items: List[TailoredEducationItem] = []
        for edu in dossier.education:
            status = edu.traceability.status
            if status not in allowed_states:
                continue
            score, req_ids = self._entity_relevance_score("education", edu.education_id, status, entity_matches)
            evs = self._resolve_evidences(dossier, edu.traceability.evidences)
            items.append(
                TailoredEducationItem(
                    education_id=edu.education_id,
                    institution=edu.institution,
                    degree=edu.degree,
                    field_of_study=edu.field_of_study,
                    start_date=edu.start_date,
                    end_date=edu.end_date,
                    is_completed=edu.is_completed,
                    verification_status=status,
                    evidences=evs,
                    matched_requirement_ids=req_ids,
                    relevance_score=score,
                )
            )
        items.sort(key=lambda e: (-_STATE_PRIORITY[e.verification_status], -e.relevance_score))
        return items

    def _build_certifications(
        self,
        dossier: MasterDossier,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        allowed_states: Set[VerificationState],
    ) -> List[TailoredCertificationItem]:
        items: List[TailoredCertificationItem] = []
        for cert in dossier.certifications:
            status = cert.traceability.status
            if status not in allowed_states:
                continue
            score, req_ids = self._entity_relevance_score(
                "certification", cert.certification_id, status, entity_matches
            )
            evs = self._resolve_evidences(dossier, cert.traceability.evidences)
            items.append(
                TailoredCertificationItem(
                    certification_id=cert.certification_id,
                    name=cert.name,
                    issuing_organization=cert.issuing_organization,
                    issue_date=cert.issue_date,
                    expiration_date=cert.expiration_date,
                    credential_id=cert.credential_id,
                    does_not_expire=cert.does_not_expire,
                    verification_status=status,
                    evidences=evs,
                    matched_requirement_ids=req_ids,
                    relevance_score=score,
                )
            )
        items.sort(key=lambda c: (-_STATE_PRIORITY[c.verification_status], -c.relevance_score))
        return items

    def _build_projects(
        self,
        dossier: MasterDossier,
        entity_matches: Dict[Tuple[str, str], List[RequirementMatchResult]],
        target_terms: Dict[str, RequirementPriority],
        allowed_states: Set[VerificationState],
        max_projects: int,
    ) -> List[TailoredProjectItem]:
        if max_projects == 0:
            return []
        items: List[TailoredProjectItem] = []
        for proj in dossier.projects:
            status = proj.traceability.status
            if status not in allowed_states:
                continue
            score, req_ids = self._entity_relevance_score("project", proj.project_id, status, entity_matches)
            ordered_techs = self._order_terms_for_ats(proj.technologies, target_terms)
            tech_bonus = sum(1.0 for t in proj.technologies if normalize_matching_term(t) in target_terms)
            evs = self._resolve_evidences(dossier, proj.traceability.evidences)
            items.append(
                TailoredProjectItem(
                    project_id=proj.project_id,
                    name=proj.name,
                    description=proj.description,
                    role=proj.role,
                    technologies=ordered_techs,
                    results=proj.results,
                    url=proj.url,
                    start_date=proj.start_date,
                    end_date=proj.end_date,
                    verification_status=status,
                    evidences=evs,
                    matched_requirement_ids=req_ids,
                    relevance_score=round(score + tech_bonus, 4),
                )
            )
        items.sort(key=lambda p: (-_STATE_PRIORITY[p.verification_status], -p.relevance_score))
        return items[:max_projects]

    def _build_headline(
        self,
        dossier: MasterDossier,
        experiences: Sequence[TailoredExperienceItem],
    ) -> str:
        if dossier.identity and dossier.identity.professional_headline:
            return dossier.identity.professional_headline.strip()
        if experiences:
            return experiences[0].position
        if dossier.identity:
            return dossier.identity.full_name
        return "Perfil Profesional"

    def _build_grounded_summary(
        self,
        *,
        dossier: MasterDossier,
        matching_report: MatchingReport,
        experiences: Sequence[TailoredExperienceItem],
        skills: Sequence[TailoredSkillItem],
        certifications: Sequence[TailoredCertificationItem],
        allowed_states: Set[VerificationState],
    ) -> Tuple[str, List[TailoredClaim]]:
        claims: List[TailoredClaim] = []
        parts: List[str] = []

        if dossier.identity and dossier.identity.primary_summary and dossier.identity.traceability.status in allowed_states:
            id_evs = self._resolve_evidences(dossier, dossier.identity.traceability.evidences)
            text = dossier.identity.primary_summary.strip()
            parts.append(text)
            claims.append(
                TailoredClaim(
                    claim_id="clm_summary_identity",
                    category=ClaimCategory.SUMMARY,
                    text=text,
                    source_entity_type="identity",
                    source_entity_id=dossier.dossier_id,
                    verification_status=dossier.identity.traceability.status,
                    evidences=id_evs,
                    relevance_score=5.0,
                )
            )

        if experiences:
            top_exp = experiences[0]
            exp_sentence = (
                f"Experiencia documentada como {top_exp.position} en {top_exp.company} "
                f"({top_exp.start_date} - {top_exp.end_date or 'Presente'})."
            )
            parts.append(exp_sentence)
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_summary_{top_exp.experience_id}",
                    category=ClaimCategory.SUMMARY,
                    text=exp_sentence,
                    source_entity_type="experience",
                    source_entity_id=top_exp.experience_id,
                    verification_status=top_exp.verification_status,
                    evidences=top_exp.evidences,
                    matched_requirement_ids=top_exp.matched_requirement_ids,
                    relevance_score=top_exp.relevance_score,
                )
            )

        matched_skills = [s for s in skills if s.matched_requirement_ids][:5]
        for idx, sk in enumerate(matched_skills):
            sk_sentence = f"Competencia aplicada en {sk.ats_display_name}."
            parts.append(sk_sentence)
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_summary_skill_{idx:02d}_{sk.skill_id}",
                    category=ClaimCategory.SUMMARY,
                    text=sk_sentence,
                    source_entity_type="skill",
                    source_entity_id=sk.skill_id,
                    verification_status=sk.verification_status,
                    evidences=sk.evidences,
                    matched_requirement_ids=sk.matched_requirement_ids,
                    relevance_score=sk.relevance_score,
                )
            )

        for cert in certifications[:2]:
            if cert.matched_requirement_ids:
                cert_sentence = f"Certificación vigente/registrada: {cert.name} ({cert.issuing_organization})."
                parts.append(cert_sentence)
                claims.append(
                    TailoredClaim(
                        claim_id=f"clm_summary_{cert.certification_id}",
                        category=ClaimCategory.SUMMARY,
                        text=cert_sentence,
                        source_entity_type="certification",
                        source_entity_id=cert.certification_id,
                        verification_status=cert.verification_status,
                        evidences=cert.evidences,
                        matched_requirement_ids=cert.matched_requirement_ids,
                        relevance_score=cert.relevance_score,
                    )
                )

        if not parts:
            parts.append(
                f"Propuesta generada para '{matching_report.job_identifier}' sin hechos admisibles suficientes en el expediente."
            )

        return " ".join(parts), claims

    def _order_terms_for_ats(
        self,
        terms: Sequence[str],
        target_terms: Dict[str, RequirementPriority],
    ) -> List[str]:
        def sort_key(term: str) -> Tuple[int, str]:
            norm = normalize_matching_term(term)
            prio = target_terms.get(norm)
            rank = 2 if prio == RequirementPriority.MANDATORY else (1 if prio == RequirementPriority.PREFERRED else 0)
            return (-rank, term.lower())

        seen: Set[str] = set()
        deduped = [t for t in terms if t and not (t.lower() in seen or seen.add(t.lower()))]
        return sorted(deduped, key=sort_key)

    def _find_keywords_in_text(
        self,
        text: str,
        target_terms: Dict[str, RequirementPriority],
    ) -> List[str]:
        norm_text = strip_accents(text).lower()
        found: List[str] = []
        for term in sorted(target_terms.keys()):
            if term in norm_text:
                found.append(term)
        return found

    def _collect_ats_keywords(
        self,
        matching_report: MatchingReport,
        skills: Sequence[TailoredSkillItem],
        experiences: Sequence[TailoredExperienceItem],
        projects: Sequence[TailoredProjectItem],
        certifications: Sequence[TailoredCertificationItem],
    ) -> List[str]:
        keywords: Set[str] = set()
        included_ids: Set[str] = set()

        for sk in skills:
            included_ids.add(sk.skill_id)
            if sk.matched_requirement_ids:
                keywords.add(sk.ats_display_name)
        for exp in experiences:
            included_ids.add(exp.experience_id)
            keywords.update(exp.technologies_used)
            for ach in exp.achievements:
                if ach.source_entity_id:
                    included_ids.add(ach.source_entity_id)
        for prj in projects:
            included_ids.add(prj.project_id)
            keywords.update(prj.technologies)
        for cert in certifications:
            included_ids.add(cert.certification_id)
            if cert.matched_requirement_ids:
                keywords.add(cert.name)

        # Incluir término de vacante solo si existe equivalencia EXACT/ALIAS en entidades efectivamente seleccionadas
        for m in matching_report.requirement_matches:
            if (
                m.match_type in (MatchType.EXACT, MatchType.ALIAS_EQUIVALENT)
                and any(ref.entity_id in included_ids for ref in m.matched_entities)
            ):
                clean = clean_requirement_phrase(m.raw_requirement_text)
                if clean and len(clean) <= 50:
                    keywords.add(clean)

        return sorted(keywords)

    def _build_limitations(
        self,
        matching_report: MatchingReport,
        experiences: Sequence[TailoredExperienceItem],
        skills: Sequence[TailoredSkillItem],
        education: Sequence[TailoredEducationItem],
        certifications: Sequence[TailoredCertificationItem],
        projects: Sequence[TailoredProjectItem],
        only_verified: bool,
    ) -> List[str]:
        limitations = list(matching_report.limitations)
        all_statuses = (
            [e.verification_status for e in experiences]
            + [s.verification_status for s in skills]
            + [e.verification_status for e in education]
            + [c.verification_status for c in certifications]
            + [p.verification_status for p in projects]
        )
        if VerificationState.PENDING_CONFIRMATION in all_statuses:
            limitations.append(
                "La propuesta incluye hechos en estado 'pending_confirmation' pendientes de validación humana antes de envío oficial."
            )
        if VerificationState.DECLARED in all_statuses:
            limitations.append(
                "La propuesta incluye hechos en estado 'declared' sin respaldo documental externo adjunto."
            )
        if only_verified:
            limitations.append("Modo estricto activado: solo se incluyeron hechos previamente verificados.")
        if matching_report.gaps:
            limitations.append(
                f"Se mantienen {len(matching_report.gaps)} brecha(s) o riesgo(s) probatorio(s) identificados sin ocultar ni inventar competencias."
            )
        return limitations

    def _compile_claims_index(
        self,
        *,
        summary_claims: Sequence[TailoredClaim],
        experiences: Sequence[TailoredExperienceItem],
        skills: Sequence[TailoredSkillItem],
        education: Sequence[TailoredEducationItem],
        certifications: Sequence[TailoredCertificationItem],
        projects: Sequence[TailoredProjectItem],
    ) -> List[TailoredClaim]:
        claims: List[TailoredClaim] = list(summary_claims)

        for exp in experiences:
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_exp_{exp.experience_id}",
                    category=ClaimCategory.EXPERIENCE,
                    text=f"{exp.position} @ {exp.company} ({exp.start_date} - {exp.end_date or 'Present'})",
                    source_entity_type="experience",
                    source_entity_id=exp.experience_id,
                    verification_status=exp.verification_status,
                    evidences=exp.evidences,
                    matched_requirement_ids=exp.matched_requirement_ids,
                    relevance_score=exp.relevance_score,
                )
            )
            claims.extend(exp.responsibilities)
            claims.extend(exp.achievements)

        for sk in skills:
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_skill_{sk.skill_id}",
                    category=ClaimCategory.SKILL,
                    text=sk.ats_display_name,
                    source_entity_type="skill",
                    source_entity_id=sk.skill_id,
                    verification_status=sk.verification_status,
                    evidences=sk.evidences,
                    matched_requirement_ids=sk.matched_requirement_ids,
                    relevance_score=sk.relevance_score,
                )
            )

        for edu in education:
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_edu_{edu.education_id}",
                    category=ClaimCategory.EDUCATION,
                    text=f"{edu.degree} — {edu.institution}",
                    source_entity_type="education",
                    source_entity_id=edu.education_id,
                    verification_status=edu.verification_status,
                    evidences=edu.evidences,
                    matched_requirement_ids=edu.matched_requirement_ids,
                    relevance_score=edu.relevance_score,
                )
            )

        for cert in certifications:
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_cert_{cert.certification_id}",
                    category=ClaimCategory.CERTIFICATION,
                    text=f"{cert.name} ({cert.issuing_organization})",
                    source_entity_type="certification",
                    source_entity_id=cert.certification_id,
                    verification_status=cert.verification_status,
                    evidences=cert.evidences,
                    matched_requirement_ids=cert.matched_requirement_ids,
                    relevance_score=cert.relevance_score,
                )
            )

        for prj in projects:
            claims.append(
                TailoredClaim(
                    claim_id=f"clm_proj_{prj.project_id}",
                    category=ClaimCategory.PROJECT,
                    text=f"{prj.name}: {prj.description}",
                    source_entity_type="project",
                    source_entity_id=prj.project_id,
                    verification_status=prj.verification_status,
                    evidences=prj.evidences,
                    matched_requirement_ids=prj.matched_requirement_ids,
                    relevance_score=prj.relevance_score,
                )
            )

        return claims
