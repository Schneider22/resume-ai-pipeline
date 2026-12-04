"""Motor determinista de matching y análisis de brechas (Incremento 3 · Etapa 3.2).

Evalúa cada JobRequirement contra los hechos recuperados del MasterDossier mediante
MatchingRetriever / DossierQueryAdapter, produciendo un MatchingReport inmutable,
explicable y estrictamente trazable a las fuentes documentales originales.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from modules.matching_retriever import (
    MatchingRetriever,
    RetrievedFact,
    merge_non_overlapping_years,
    normalize_matching_term,
    strip_accents,
    tokenize_terms,
)
from modules.models.dossier import MasterDossier
from modules.models.matching import (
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
from modules.reconciler import normalize_job_title, string_similarity
from modules.requirement_extractor import RequirementExtractor


class FulfillmentStatus(str, Enum):
    """Clasificación funcional de cumplimiento por requisito."""

    FULFILLED = "Cumplido"
    PARTIAL = "Parcialmente cumplido"
    NOT_DEMONSTRATED = "No demostrado"


EVIDENCE_SCORE_BY_STATE: Dict[VerificationState, float] = {
    VerificationState.VERIFIED: 1.0,
    VerificationState.DECLARED: 0.5,
    VerificationState.PENDING_CONFIRMATION: 0.25,
    VerificationState.NOT_DEMONSTRATED: 0.0,
}

_STATE_RANK: Dict[VerificationState, int] = {
    VerificationState.VERIFIED: 3,
    VerificationState.DECLARED: 2,
    VerificationState.PENDING_CONFIRMATION: 1,
    VerificationState.NOT_DEMONSTRATED: 0,
}

_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "by", "de", "del", "e", "el", "en",
    "es", "for", "from", "in", "into", "is", "la", "las", "los", "o", "of", "on",
    "or", "para", "por", "su", "sus", "the", "to", "un", "una", "with", "y",
}

_DEGREE_SYNONYMS: Dict[str, str] = {
    "bachelor": "bachelor",
    "bachelors": "bachelor",
    "bs": "bachelor",
    "b.s": "bachelor",
    "bsc": "bachelor",
    "ingeniero": "bachelor",
    "ingenieria": "bachelor",
    "engineering": "bachelor",
    "licenciatura": "bachelor",
    "licenciado": "bachelor",
    "pregrado": "bachelor",
    "grado": "bachelor",
    "master": "master",
    "masters": "master",
    "ms": "master",
    "msc": "master",
    "maestria": "master",
    "magister": "master",
    "posgrado": "master",
    "phd": "phd",
    "doctor": "phd",
    "doctorado": "phd",
    "doctorate": "phd",
}

_LANGUAGE_CANONICAL: Dict[str, str] = {
    "english": "english",
    "ingles": "english",
    "spanish": "spanish",
    "espanol": "spanish",
    "french": "french",
    "frances": "french",
    "portuguese": "portuguese",
    "portugues": "portuguese",
    "german": "german",
    "aleman": "german",
}

_CEFR_LEVELS: Dict[str, int] = {
    "a1": 1,
    "a2": 2,
    "b1": 3,
    "b2": 4,
    "c1": 5,
    "c2": 6,
    "native": 6,
    "nativo": 6,
    "bilingual": 6,
    "bilingue": 6,
    "fluent": 5,
    "fluido": 5,
    "advanced": 5,
    "avanzado": 5,
    "intermediate": 3,
    "intermedio": 3,
    "basic": 2,
    "basico": 2,
}

_SENIORITY_LEVELS: Dict[str, Tuple[int, float]] = {
    "intern": (0, 0.0),
    "trainee": (0, 0.0),
    "junior": (1, 1.0),
    "jr": (1, 1.0),
    "mid": (2, 2.0),
    "midlevel": (2, 2.0),
    "semi": (2, 2.0),
    "senior": (3, 5.0),
    "sr": (3, 5.0),
    "lead": (4, 6.0),
    "staff": (4, 6.0),
    "principal": (5, 7.0),
    "manager": (4, 5.0),
    "director": (5, 8.0),
}

_RELATED_TECH_CLUSTERS: Tuple[Set[str], ...] = (
    {"apache spark", "pyspark", "spark"},
    {"python", "pyspark"},
    {"amazon web services", "amazon s3", "aws glue", "aws lambda", "amazon redshift"},
    {"google cloud platform", "bigquery", "cloud dataflow"},
    {"docker", "kubernetes"},
    {"etl", "elt", "apache airflow", "dbt"},
)

_BILINGUAL_KEYWORDS: Dict[str, str] = {
    "computacion": "computer",
    "sistemas": "systems",
    "informatica": "computer",
    "datos": "data",
    "ciencia": "science",
    "ciencias": "science",
    "liderazgo": "leadership",
    "comunicacion": "communication",
    "analisis": "analysis",
    "analitico": "analytical",
    "diseno": "design",
    "desarrollo": "development",
    "arquitectura": "architecture",
    "calidad": "quality",
    "automatizacion": "automation",
    "pruebas": "testing",
    "equipo": "teamwork",
    "resolucion": "solving",
    "problemas": "problem",
}


def classify_fulfillment(result: RequirementMatchResult) -> FulfillmentStatus:
    """Clasifica determinísticamente un RequirementMatchResult en Cumplido / Parcial / No demostrado."""
    if (
        result.match_type == MatchType.NOT_DEMONSTRATED
        or result.effective_verification_state == VerificationState.NOT_DEMONSTRATED
        or not result.matched_entities
    ):
        return FulfillmentStatus.NOT_DEMONSTRATED

    if (
        result.effective_verification_state == VerificationState.VERIFIED
        and result.match_type in (MatchType.EXACT, MatchType.ALIAS_EQUIVALENT, MatchType.SEMANTIC_SIMILAR)
        and result.similarity_score >= 0.85
    ):
        return FulfillmentStatus.FULFILLED

    return FulfillmentStatus.PARTIAL


def clean_requirement_phrase(raw_text: str) -> str:
    """Elimina anotaciones de años/preferencia para aislar el término nuclear."""
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^nivel de experiencia\s*:\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\(\s*(?:preferred|deseable|optional|opcional|plus|nice to have)\s*\)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\(\s*\d+(?:\.\d+)?\s*\+?\s*(?:years?|años?|yrs?|anios?)(?:\s+of\s+experience)?\s*\)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b\d+(?:\.\d+)?\s*\+?\s*(?:years?|años?|yrs?|anios?)(?:\s+of)?\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip(" ,;-:")


def _meaningful_tokens(text: str) -> Set[str]:
    without_possessive = re.sub(r"['’]s\b", "", text)
    tokens = tokenize_terms(without_possessive)
    mapped: Set[str] = set()
    for tok in tokens:
        if tok in _STOPWORDS:
            continue
        mapped.add(_BILINGUAL_KEYWORDS.get(tok, tok))
    return mapped


def _worst_state(states: Sequence[VerificationState]) -> VerificationState:
    if not states:
        return VerificationState.NOT_DEMONSTRATED
    return min(states, key=lambda s: _STATE_RANK[s])


def _compute_dossier_hash(dossier: MasterDossier) -> str:
    payload = dossier.model_dump_json().encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class _CandidateHit:
    """Evaluación interna de un RetrievedFact respecto a un requisito."""

    def __init__(
        self,
        fact: RetrievedFact,
        match_type: MatchType,
        similarity: float,
        matched_term: str,
        note: str = "",
    ) -> None:
        self.fact = fact
        self.match_type = match_type
        self.similarity = similarity
        self.matched_term = matched_term
        self.note = note


class MatchingEngine:
    """Motor analítico de correspondencia, trazabilidad y análisis de brechas (Etapa 3.2)."""

    def __init__(
        self,
        retriever: Optional[MatchingRetriever] = None,
        reference_date: Optional[date] = None,
    ) -> None:
        self.reference_date = reference_date
        self.retriever = retriever or MatchingRetriever(reference_date=reference_date)
        self.logger = logging.getLogger("ResumeAI")

    def match(
        self,
        requirements: Sequence[JobRequirement],
        dossier: MasterDossier,
        *,
        job_identifier: str = "Oferta Laboral",
        company_name: Optional[str] = None,
        include_declared: bool = True,
        include_pending: bool = True,
    ) -> MatchingReport:
        """Evalúa todos los requisitos de la oferta frente al MasterDossier sin modificarlo."""
        if not isinstance(dossier, MasterDossier):
            raise ValueError("Se requiere una instancia válida de MasterDossier.")
        if not requirements:
            raise ValueError("La lista de requisitos laborales no puede estar vacía.")
        if not job_identifier or not job_identifier.strip():
            raise ValueError("job_identifier no puede ser vacío.")

        for req in requirements:
            if not isinstance(req, JobRequirement):
                raise ValueError(f"Se esperaba JobRequirement, se recibió: {type(req).__name__}.")

        dossier_hash = _compute_dossier_hash(dossier)
        facts = self.retriever.retrieve_facts(
            dossier,
            include_declared=include_declared,
            include_pending=include_pending,
        )

        results: List[RequirementMatchResult] = []
        gaps: List[IdentifiedGap] = []
        limitations: List[str] = []

        if not facts:
            limitations.append(
                "El expediente evaluado no contiene hechos admisibles (verificados, declarados o pendientes)."
            )

        has_declared_in_matches = False
        has_pending_in_matches = False

        for req in requirements:
            result, req_gaps = self._evaluate_requirement(req, facts)
            results.append(result)
            gaps.extend(req_gaps)
            if result.effective_verification_state == VerificationState.DECLARED:
                has_declared_in_matches = True
            elif result.effective_verification_state == VerificationState.PENDING_CONFIRMATION:
                has_pending_in_matches = True

        if has_declared_in_matches:
            limitations.append(
                "Una o más coincidencias se sustentan únicamente en evidencia en estado 'declared' (afirmado por el candidato sin respaldo documental verificado)."
            )
        if has_pending_in_matches:
            limitations.append(
                "Una o más coincidencias utilizan hechos en estado 'pending_confirmation' que no han sido confirmados por revisión humana y no se consideran verificados."
            )
        if any(r.match_type == MatchType.NOT_DEMONSTRATED for r in results):
            limitations.append(
                "La clasificación 'No demostrado' indica ausencia de evidencia registrada en el dossier evaluado y no afirma inexistencia real de la competencia en el candidato."
            )

        scoring = self._compute_scoring(requirements, results)
        summary = self._build_executive_summary(job_identifier, results, scoring, gaps)

        return MatchingReport(
            job_identifier=job_identifier.strip(),
            company_name=company_name.strip() if company_name else None,
            dossier_id=dossier.dossier_id,
            dossier_version=dossier.version,
            dossier_content_hash=dossier_hash,
            total_requirements_count=len(requirements),
            mandatory_count=sum(1 for r in requirements if r.priority == RequirementPriority.MANDATORY),
            preferred_count=sum(1 for r in requirements if r.priority == RequirementPriority.PREFERRED),
            requirement_matches=results,
            scoring=scoring,
            gaps=gaps,
            limitations=limitations,
            executive_summary=summary,
        )

    def match_from_job_description(
        self,
        job_input: Union[Dict[str, Any], Any],
        dossier: MasterDossier,
        *,
        include_declared: bool = True,
        include_pending: bool = True,
    ) -> MatchingReport:
        """Extrae requisitos con RequirementExtractor (Etapa 3.1) y ejecuta match()."""
        extractor = RequirementExtractor()
        requirements = extractor.extract(job_input)
        job_title = "Oferta Laboral"
        company_name: Optional[str] = None
        if isinstance(job_input, dict):
            job_title = str(job_input.get("job_title") or job_title)
            raw_company = job_input.get("company")
            if raw_company and str(raw_company).strip():
                company_name = str(raw_company).strip()

        return self.match(
            requirements,
            dossier,
            job_identifier=job_title,
            company_name=company_name,
            include_declared=include_declared,
            include_pending=include_pending,
        )

    # ------------------------------------------------------------------
    # Evaluación por categoría de requisito
    # ------------------------------------------------------------------

    def _evaluate_requirement(
        self,
        req: JobRequirement,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        core_text = clean_requirement_phrase(req.raw_text) or req.raw_text.strip()
        norm_term = req.normalized_term or normalize_matching_term(core_text)

        if req.category == RequirementCategory.EXPERIENCE_YEARS:
            return self._evaluate_experience_years_requirement(req, norm_term, facts)
        if req.category == RequirementCategory.EDUCATION_DEGREE:
            return self._evaluate_education_requirement(req, core_text, norm_term, facts)
        if req.category == RequirementCategory.CERTIFICATION:
            return self._evaluate_certification_requirement(req, core_text, norm_term, facts)
        if req.category == RequirementCategory.LANGUAGE:
            return self._evaluate_language_requirement(req, core_text, norm_term, facts)
        if req.category in (RequirementCategory.TECHNICAL_SKILL, RequirementCategory.TOOL_OR_FRAMEWORK):
            return self._evaluate_skill_or_tool_requirement(req, core_text, norm_term, facts)

        # ROLE_RESPONSIBILITY / SOFT_SKILL
        return self._evaluate_contextual_requirement(req, core_text, norm_term, facts)

    def _evaluate_skill_or_tool_requirement(
        self,
        req: JobRequirement,
        core_text: str,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        eligible = [f for f in facts if f.entity_type in ("skill", "experience", "achievement", "project")]
        hits: List[_CandidateHit] = []
        for fact in eligible:
            hit = self._score_tech_fact(core_text, norm_term, fact)
            if hit is not None:
                hits.append(hit)

        if not hits:
            return self._build_not_demonstrated(req, norm_term)

        selected_hits, years_note, years_ratio = self._select_hits_with_years(req, hits)
        best_sim = max(h.similarity for h in selected_hits)
        best_type = self._best_match_type(selected_hits)

        if years_ratio is not None and years_ratio < 1.0:
            best_sim = round(min(best_sim, max(0.35, 0.80 * years_ratio)), 4)
            if best_type in (MatchType.EXACT, MatchType.ALIAS_EQUIVALENT):
                best_type = MatchType.TRANSFERABLE
        elif req.min_years_experience is not None and years_ratio is None:
            # Coincidencia conceptual presente, pero sin duración cuantificable en el dossier
            best_sim = round(min(best_sim, 0.78), 4)
            if best_type in (MatchType.EXACT, MatchType.ALIAS_EQUIVALENT):
                best_type = MatchType.TRANSFERABLE

        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=selected_hits,
            match_type=best_type,
            similarity_score=best_sim,
            extra_note=years_note,
            years_deficit=(years_ratio is not None and years_ratio < 1.0)
            or (req.min_years_experience is not None and years_ratio is None),
        )

    def _score_tech_fact(
        self,
        core_text: str,
        norm_term: str,
        fact: RetrievedFact,
    ) -> Optional[_CandidateHit]:
        req_raw_lower = strip_accents(core_text).strip().lower()
        best_match: Optional[Tuple[MatchType, float, str]] = None

        for candidate in fact.searchable_terms:
            cand_raw_lower = strip_accents(candidate).strip().lower()
            cand_norm = normalize_matching_term(candidate)

            if req_raw_lower == cand_raw_lower and req_raw_lower:
                return _CandidateHit(fact, MatchType.EXACT, 1.0, candidate)

            if norm_term == cand_norm and norm_term:
                pair = (MatchType.ALIAS_EQUIVALENT, 0.95, candidate)
                if best_match is None or pair[1] > best_match[1]:
                    best_match = pair
                continue

            if self._are_related_techs(norm_term, cand_norm):
                pair = (MatchType.TRANSFERABLE, 0.70, candidate)
                if best_match is None or pair[1] > best_match[1]:
                    best_match = pair
                continue

            sim = string_similarity(norm_term, cand_norm)
            if sim >= 0.85:
                pair = (MatchType.SEMANTIC_SIMILAR, round(min(0.94, sim), 4), candidate)
                if best_match is None or pair[1] > best_match[1]:
                    best_match = pair

        if best_match is not None:
            return _CandidateHit(fact, best_match[0], best_match[1], best_match[2])

        # Buscar mención explícita en contexto (responsabilidades / descripción de proyecto)
        req_tokens = _meaningful_tokens(core_text)
        if not req_tokens:
            return None
        for ctx in fact.context_texts:
            ctx_norm = strip_accents(ctx).lower()
            if re.search(rf"\b{re.escape(req_raw_lower)}\b", ctx_norm):
                return _CandidateHit(fact, MatchType.SEMANTIC_SIMILAR, 0.86, ctx[:120])
            ctx_tokens = _meaningful_tokens(ctx)
            overlap = len(req_tokens & ctx_tokens) / len(req_tokens)
            if len(req_tokens) >= 2 and overlap >= 0.75:
                return _CandidateHit(fact, MatchType.TRANSFERABLE, round(0.55 + 0.15 * overlap, 4), ctx[:120])

        return None

    def _are_related_techs(self, norm_a: str, norm_b: str) -> bool:
        for cluster in _RELATED_TECH_CLUSTERS:
            if norm_a in cluster and norm_b in cluster:
                return True
        if len(norm_a) >= 3 and len(norm_b) >= 3:
            if re.search(rf"\b{re.escape(norm_a)}\b", norm_b) or re.search(rf"\b{re.escape(norm_b)}\b", norm_a):
                return True
        return False

    def _evaluate_experience_years_requirement(
        self,
        req: JobRequirement,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        exp_facts = [f for f in facts if f.entity_type == "experience"]
        if not exp_facts:
            return self._build_not_demonstrated(req, norm_term)

        verified_exp = [f for f in exp_facts if f.verification_status == VerificationState.VERIFIED]

        if req.min_years_experience is not None:
            min_req = req.min_years_experience
            v_years = self._aggregate_experience_years(verified_exp)
            if v_years >= min_req and verified_exp:
                hits = [_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label) for f in verified_exp]
                note = f"Experiencia verificada acumulada neta: {v_years:.2f} años (>= {min_req} años)."
                return self._finalize_matched_result(
                    req=req,
                    norm_term=norm_term,
                    hits=hits,
                    match_type=MatchType.EXACT,
                    similarity_score=1.0,
                    extra_note=note,
                    years_deficit=False,
                )

            all_years = self._aggregate_experience_years(exp_facts)
            if all_years <= 0.0:
                hits = [_CandidateHit(f, MatchType.TRANSFERABLE, 0.50, f.display_label) for f in exp_facts[:3]]
                note = "Existen experiencias registradas sin rango completo de fechas demostrable para cuantificar años."
                return self._finalize_matched_result(
                    req=req,
                    norm_term=norm_term,
                    hits=hits,
                    match_type=MatchType.TRANSFERABLE,
                    similarity_score=0.50,
                    extra_note=note,
                    years_deficit=True,
                )

            chosen = self._select_tier_subset_for_years(exp_facts, min_req)
            ratio = min(1.0, all_years / min_req) if min_req > 0 else 1.0
            if ratio >= 1.0:
                hits = [_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label) for f in chosen]
                note = f"Experiencia acumulada neta ({all_years:.2f} años) cubre {min_req} años incluyendo hechos no verificados."
                return self._finalize_matched_result(
                    req=req,
                    norm_term=norm_term,
                    hits=hits,
                    match_type=MatchType.EXACT,
                    similarity_score=1.0,
                    extra_note=note,
                    years_deficit=False,
                )

            sim = round(max(0.35, 0.80 * ratio), 4)
            hits = [_CandidateHit(f, MatchType.TRANSFERABLE, sim, f.display_label) for f in chosen]
            note = f"Experiencia acumulada neta: {all_years:.2f} años de {min_req} años requeridos."
            return self._finalize_matched_result(
                req=req,
                norm_term=norm_term,
                hits=hits,
                match_type=MatchType.TRANSFERABLE,
                similarity_score=sim,
                extra_note=note,
                years_deficit=True,
            )

        # Requisito cualitativo de seniority (ej. "Senior", "Mid", "Lead")
        level_tokens = _meaningful_tokens(req.context or core_text_from(req))
        hits: List[_CandidateHit] = []
        for f in exp_facts:
            pos_norm = normalize_job_title(f.metadata.get("position", ""))
            pos_tokens = set(pos_norm.split())
            if level_tokens & pos_tokens:
                hits.append(_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label))
                continue
            for lvl in level_tokens:
                if lvl in _SENIORITY_LEVELS:
                    req_rank, req_min_yrs = _SENIORITY_LEVELS[lvl]
                    # Aceptar seniority superior en cargo (p.ej. Principal/Staff para Senior)
                    higher_match = any(
                        _SENIORITY_LEVELS.get(pt, (-1, 0.0))[0] >= req_rank for pt in pos_tokens
                    )
                    if higher_match:
                        hits.append(_CandidateHit(f, MatchType.ALIAS_EQUIVALENT, 0.95, f.display_label))
                        break

        if hits:
            chosen = self._prefer_verified_subset(hits)
            return self._finalize_matched_result(
                req=req,
                norm_term=norm_term,
                hits=chosen,
                match_type=self._best_match_type(chosen),
                similarity_score=max(h.similarity for h in chosen),
            )

        # Fallback por años agregados frente al rango estándar del nivel
        min_expected_yrs = max(
            (_SENIORITY_LEVELS[t][1] for t in level_tokens if t in _SENIORITY_LEVELS),
            default=0.0,
        )
        all_years = self._aggregate_experience_years(exp_facts)
        if min_expected_yrs > 0.0 and all_years >= min_expected_yrs:
            chosen_exps = self._select_tier_subset_for_years(exp_facts, min_expected_yrs)
            hits = [_CandidateHit(f, MatchType.SEMANTIC_SIMILAR, 0.86, f.display_label) for f in chosen_exps]
            return self._finalize_matched_result(
                req=req,
                norm_term=norm_term,
                hits=hits,
                match_type=MatchType.SEMANTIC_SIMILAR,
                similarity_score=0.86,
                extra_note=f"Nivel inferido por trayectoria acumulada ({all_years:.2f} años >= {min_expected_yrs} años).",
            )

        # Hay experiencia pero inferior al nivel pedido
        sim = 0.55 if all_years > 0 else 0.45
        chosen_exps = exp_facts[:2]
        hits = [_CandidateHit(f, MatchType.TRANSFERABLE, sim, f.display_label) for f in chosen_exps]
        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=hits,
            match_type=MatchType.TRANSFERABLE,
            similarity_score=sim,
            extra_note=f"Trayectoria demostrada ({all_years:.2f} años) por debajo del nivel solicitado '{req.context or req.raw_text}'.",
            years_deficit=True,
        )

    def _evaluate_education_requirement(
        self,
        req: JobRequirement,
        core_text: str,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        edu_facts = [f for f in facts if f.entity_type == "education"]
        if not edu_facts:
            return self._build_not_demonstrated(req, norm_term)

        req_tokens = _meaningful_tokens(core_text)
        req_degrees = {_DEGREE_SYNONYMS[t] for t in req_tokens if t in _DEGREE_SYNONYMS}
        req_fields = {t for t in req_tokens if t not in _DEGREE_SYNONYMS and t != "degree" and t != "related" and t != "field"}

        hits: List[_CandidateHit] = []
        for f in edu_facts:
            fact_text = " ".join((*f.searchable_terms, *f.context_texts))
            fact_tokens = _meaningful_tokens(fact_text)
            fact_degrees = {_DEGREE_SYNONYMS[t] for t in fact_tokens if t in _DEGREE_SYNONYMS}
            is_completed = bool(f.metadata.get("is_completed", True))

            if strip_accents(core_text).lower() == strip_accents(f.searchable_terms[0]).lower():
                match_type = MatchType.EXACT if is_completed else MatchType.TRANSFERABLE
                sim = 1.0 if is_completed else 0.70
                hits.append(_CandidateHit(f, match_type, sim, f.display_label))
                continue

            degree_ok = bool(req_degrees & fact_degrees) if req_degrees else True
            field_overlap = len(req_fields & fact_tokens) / len(req_fields) if req_fields else 1.0

            if degree_ok and field_overlap >= 0.4:
                sim = 0.95 if is_completed else 0.70
                match_type = MatchType.ALIAS_EQUIVALENT if is_completed else MatchType.TRANSFERABLE
                hits.append(_CandidateHit(f, match_type, sim, f.display_label))
            elif degree_ok or field_overlap >= 0.5:
                sim = round(0.65 if is_completed else 0.50, 4)
                hits.append(_CandidateHit(f, MatchType.TRANSFERABLE, sim, f.display_label))

        if not hits:
            return self._build_not_demonstrated(req, norm_term)

        chosen = self._prefer_verified_subset(hits)
        note = ""
        if any(not h.fact.metadata.get("is_completed", True) for h in chosen):
            note = "Formación en curso (no marcada como completada)."
        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=chosen,
            match_type=self._best_match_type(chosen),
            similarity_score=max(h.similarity for h in chosen),
            extra_note=note,
        )

    def _evaluate_certification_requirement(
        self,
        req: JobRequirement,
        core_text: str,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        cert_facts = [f for f in facts if f.entity_type == "certification"]
        if not cert_facts:
            return self._build_not_demonstrated(req, norm_term)

        req_tokens = _meaningful_tokens(core_text)
        req_clean = strip_accents(core_text).lower()
        hits: List[_CandidateHit] = []

        for f in cert_facts:
            cert_name = strip_accents(f.searchable_terms[0]).lower()
            if req_clean == cert_name:
                hits.append(_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label))
                continue
            sim_str = string_similarity(req_clean, cert_name)
            fact_tokens = _meaningful_tokens(" ".join((*f.searchable_terms, *f.context_texts)))
            overlap = len(req_tokens & fact_tokens) / len(req_tokens) if req_tokens else 0.0

            if sim_str >= 0.90 or overlap >= 0.85:
                hits.append(_CandidateHit(f, MatchType.SEMANTIC_SIMILAR, round(max(sim_str, 0.88), 4), f.display_label))
            elif overlap >= 0.45:
                hits.append(_CandidateHit(f, MatchType.TRANSFERABLE, round(0.50 + 0.20 * overlap, 4), f.display_label))

        if not hits:
            return self._build_not_demonstrated(req, norm_term)

        chosen = self._prefer_verified_subset(hits)
        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=chosen,
            match_type=self._best_match_type(chosen),
            similarity_score=max(h.similarity for h in chosen),
        )

    def _evaluate_language_requirement(
        self,
        req: JobRequirement,
        core_text: str,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        req_tokens = _meaningful_tokens(core_text)
        req_langs = {_LANGUAGE_CANONICAL[t] for t in req_tokens if t in _LANGUAGE_CANONICAL}
        req_level = max((_CEFR_LEVELS[t] for t in req_tokens if t in _CEFR_LEVELS), default=None)

        hits: List[_CandidateHit] = []
        for f in facts:
            if f.entity_type not in ("skill", "certification", "education", "experience"):
                continue
            fact_tokens = _meaningful_tokens(" ".join((*f.searchable_terms, *f.context_texts)))
            fact_langs = {_LANGUAGE_CANONICAL[t] for t in fact_tokens if t in _LANGUAGE_CANONICAL}

            if req_langs and not (req_langs & fact_langs):
                continue
            if not req_langs and not (req_tokens & fact_tokens):
                continue

            fact_level = max((_CEFR_LEVELS[t] for t in fact_tokens if t in _CEFR_LEVELS), default=None)
            if req_level is None:
                hits.append(_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label))
            elif fact_level is not None:
                if fact_level >= req_level:
                    hits.append(_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label))
                else:
                    ratio = round(max(0.45, 0.75 * (fact_level / req_level)), 4)
                    hits.append(
                        _CandidateHit(
                            f,
                            MatchType.TRANSFERABLE,
                            ratio,
                            f.display_label,
                            note="Nivel de idioma por debajo del mínimo requerido.",
                        )
                    )
            else:
                hits.append(
                    _CandidateHit(
                        f,
                        MatchType.SEMANTIC_SIMILAR,
                        0.78,
                        f.display_label,
                        note="Idioma encontrado sin nivel CEFR explícito.",
                    )
                )

        if not hits:
            return self._build_not_demonstrated(req, norm_term)

        chosen = self._prefer_verified_subset(hits)
        notes = "; ".join(h.note for h in chosen if h.note)
        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=chosen,
            match_type=self._best_match_type(chosen),
            similarity_score=max(h.similarity for h in chosen),
            extra_note=notes,
            years_deficit=bool(notes),
        )

    def _evaluate_contextual_requirement(
        self,
        req: JobRequirement,
        core_text: str,
        norm_term: str,
        facts: Sequence[RetrievedFact],
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        req_tokens = _meaningful_tokens(core_text)
        if not req_tokens:
            return self._build_not_demonstrated(req, norm_term)

        req_clean = strip_accents(core_text).lower()
        hits: List[_CandidateHit] = []

        for f in facts:
            all_texts = (*f.searchable_terms, *f.context_texts)
            fact_tokens = _meaningful_tokens(" ".join(all_texts))
            if not fact_tokens:
                continue

            if any(strip_accents(t).strip().lower() == req_clean for t in all_texts):
                hits.append(_CandidateHit(f, MatchType.EXACT, 1.0, f.display_label))
                continue

            overlap = len(req_tokens & fact_tokens) / len(req_tokens)
            # Considerar también coincidencia parcial por alias técnico dentro del texto
            req_aliases = {normalize_matching_term(t) for t in req_tokens}
            fact_aliases = {normalize_matching_term(t) for t in fact_tokens}
            alias_overlap = len(req_aliases & fact_aliases) / len(req_aliases)
            effective_overlap = max(overlap, alias_overlap)

            if effective_overlap >= 0.75:
                hits.append(_CandidateHit(f, MatchType.ALIAS_EQUIVALENT, 0.95, f.display_label))
            elif effective_overlap >= 0.45:
                sim = round(0.75 + 0.15 * effective_overlap, 4)
                hits.append(_CandidateHit(f, MatchType.SEMANTIC_SIMILAR, sim, f.display_label))
            elif effective_overlap >= 0.25 and len(req_tokens & fact_tokens) >= 1:
                sim = round(0.45 + 0.40 * effective_overlap, 4)
                hits.append(_CandidateHit(f, MatchType.TRANSFERABLE, sim, f.display_label))

        if not hits:
            return self._build_not_demonstrated(req, norm_term)

        chosen = self._prefer_verified_subset(hits)
        return self._finalize_matched_result(
            req=req,
            norm_term=norm_term,
            hits=chosen,
            match_type=self._best_match_type(chosen),
            similarity_score=max(h.similarity for h in chosen),
        )

    # ------------------------------------------------------------------
    # Helpers de selección conservadora, experiencia y brechas
    # ------------------------------------------------------------------

    def _aggregate_experience_years(self, facts: Sequence[RetrievedFact]) -> float:
        intervals = [
            (f.start_date_parsed, f.end_date_parsed)
            for f in facts
            if f.start_date_parsed is not None and f.end_date_parsed is not None
        ]
        if intervals:
            return merge_non_overlapping_years(intervals)
        explicit_sum = sum(f.years_of_experience for f in facts if f.years_of_experience is not None)
        return round(explicit_sum, 2)

    def _select_tier_subset_for_years(
        self,
        facts: Sequence[RetrievedFact],
        min_years: float,
    ) -> List[RetrievedFact]:
        """Selecciona hechos priorizando VERIFIED antes de incluir DECLARED o PENDING."""
        verified = [f for f in facts if f.verification_status == VerificationState.VERIFIED]
        if verified and self._aggregate_experience_years(verified) >= min_years:
            return verified

        selected: List[RetrievedFact] = list(verified)
        for state in (VerificationState.DECLARED, VerificationState.PENDING_CONFIRMATION):
            tier = [f for f in facts if f.verification_status == state]
            selected.extend(tier)
            if selected and self._aggregate_experience_years(selected) >= min_years:
                return selected
        return selected or list(facts)

    def _select_hits_with_years(
        self,
        req: JobRequirement,
        hits: Sequence[_CandidateHit],
    ) -> Tuple[List[_CandidateHit], str, Optional[float]]:
        if req.min_years_experience is None:
            return self._prefer_verified_subset(hits), "", None

        min_req = req.min_years_experience
        verified_hits = [h for h in hits if h.fact.verification_status == VerificationState.VERIFIED]
        v_years = self._calculate_hits_years(verified_hits)
        if v_years is not None and v_years >= min_req and verified_hits:
            return (
                self._prefer_verified_subset(verified_hits),
                f"Años verificados demostrados: {v_years:.2f} (>= {min_req} años).",
                1.0,
            )

        all_hits = self._dedupe_and_sort_hits(hits)
        total_years = self._calculate_hits_years(all_hits)
        if total_years is None:
            return (
                self._prefer_verified_subset(all_hits),
                f"Coincidencia sin duración cuantificable para validar el mínimo de {min_req} años.",
                None,
            )

        ratio = min(1.0, total_years / min_req) if min_req > 0 else 1.0
        if ratio >= 1.0:
            # Incluir solo hasta cubrir el requisito priorizando verificados
            chosen: List[_CandidateHit] = []
            for state in (
                VerificationState.VERIFIED,
                VerificationState.DECLARED,
                VerificationState.PENDING_CONFIRMATION,
            ):
                chosen.extend(h for h in all_hits if h.fact.verification_status == state)
                cur_yrs = self._calculate_hits_years(chosen)
                if cur_yrs is not None and cur_yrs >= min_req:
                    break
            note = (
                f"Años acumulados ({total_years:.2f} años) cubren el mínimo de {min_req} años "
                "combinando hechos con distintos estados de verificación."
            )
            return chosen[:5], note, 1.0

        note = f"Años demostrados ({total_years:.2f} años) inferiores al mínimo requerido ({min_req} años)."
        return all_hits[:5], note, ratio

    def _calculate_hits_years(self, hits: Sequence[_CandidateHit]) -> Optional[float]:
        skill_years = [
            h.fact.years_of_experience
            for h in hits
            if h.fact.entity_type == "skill" and h.fact.years_of_experience is not None
        ]
        exp_intervals = [
            (h.fact.start_date_parsed, h.fact.end_date_parsed)
            for h in hits
            if h.fact.entity_type == "experience"
            and h.fact.start_date_parsed is not None
            and h.fact.end_date_parsed is not None
        ]
        exp_explicit = [
            h.fact.years_of_experience
            for h in hits
            if h.fact.entity_type == "experience"
            and h.fact.start_date_parsed is None
            and h.fact.years_of_experience is not None
        ]

        candidates: List[float] = []
        if skill_years:
            candidates.append(max(skill_years))
        if exp_intervals or exp_explicit:
            total_exp = merge_non_overlapping_years(exp_intervals) + sum(exp_explicit)
            candidates.append(round(total_exp, 2))
        return max(candidates) if candidates else None

    def _prefer_verified_subset(self, hits: Sequence[_CandidateHit], limit: int = 3) -> List[_CandidateHit]:
        sorted_hits = self._dedupe_and_sort_hits(hits)
        if not sorted_hits:
            return []

        strong_hits = [
            h
            for h in sorted_hits
            if h.match_type in (MatchType.EXACT, MatchType.ALIAS_EQUIVALENT)
            or (h.match_type == MatchType.SEMANTIC_SIMILAR and h.similarity >= 0.85)
        ]
        pool = strong_hits if strong_hits else sorted_hits

        verified_in_pool = [h for h in pool if h.fact.verification_status == VerificationState.VERIFIED]
        if verified_in_pool:
            return verified_in_pool[:limit]
        return pool[:limit]

    def _dedupe_and_sort_hits(self, hits: Sequence[_CandidateHit]) -> List[_CandidateHit]:
        match_tier = {
            MatchType.EXACT: 3,
            MatchType.ALIAS_EQUIVALENT: 3,
            MatchType.SEMANTIC_SIMILAR: 2,
            MatchType.TRANSFERABLE: 1,
            MatchType.NOT_DEMONSTRATED: 0,
        }
        by_key: Dict[Tuple[str, str], _CandidateHit] = {}
        for h in hits:
            key = (h.fact.entity_type, h.fact.entity_id)
            prev = by_key.get(key)
            if prev is None or (h.similarity, _STATE_RANK[h.fact.verification_status]) > (
                prev.similarity,
                _STATE_RANK[prev.fact.verification_status],
            ):
                by_key[key] = h
        return sorted(
            by_key.values(),
            key=lambda h: (
                -match_tier[h.match_type],
                -_STATE_RANK[h.fact.verification_status],
                -h.similarity,
                h.fact.entity_type,
                h.fact.entity_id,
            ),
        )

    def _best_match_type(self, hits: Sequence[_CandidateHit]) -> MatchType:
        order = {
            MatchType.EXACT: 4,
            MatchType.ALIAS_EQUIVALENT: 3,
            MatchType.SEMANTIC_SIMILAR: 2,
            MatchType.TRANSFERABLE: 1,
            MatchType.NOT_DEMONSTRATED: 0,
        }
        return max((h.match_type for h in hits), key=lambda m: order[m])

    def _finalize_matched_result(
        self,
        *,
        req: JobRequirement,
        norm_term: str,
        hits: Sequence[_CandidateHit],
        match_type: MatchType,
        similarity_score: float,
        extra_note: str = "",
        years_deficit: bool = False,
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        refs: List[MatchedEntityReference] = []
        states: List[VerificationState] = []
        for h in hits:
            refs.append(
                MatchedEntityReference(
                    entity_type=h.fact.entity_type,
                    entity_id=h.fact.entity_id,
                    matched_term=h.matched_term,
                    verification_status=h.fact.verification_status,
                    validated_by=h.fact.validated_by,
                    evidences=list(h.fact.evidences),
                )
            )
            states.append(h.fact.verification_status)

        effective_state = _worst_state(states)
        evidence_score = EVIDENCE_SCORE_BY_STATE[effective_state]

        temp_result = RequirementMatchResult(
            requirement_id=req.requirement_id,
            raw_requirement_text=req.raw_text,
            normalized_term=norm_term,
            category=req.category,
            priority=req.priority,
            match_type=match_type,
            similarity_score=similarity_score,
            matched_entities=refs,
            effective_verification_state=effective_state,
            evidence_score=evidence_score,
            explanation="pending",
        )
        fulfillment = classify_fulfillment(temp_result)

        explanation_parts = [
            f"[{fulfillment.value}] Coincidencia {match_type.value} (similitud {similarity_score:.2f}) "
            f"con estado probatorio efectivo '{effective_state.value}' sobre {len(refs)} hecho(s)."
        ]
        if extra_note:
            explanation_parts.append(extra_note)

        final_result = temp_result.model_copy(update={"explanation": " ".join(explanation_parts)})
        gaps = self._build_gaps_for_match(req, final_result, fulfillment, years_deficit, extra_note)
        return final_result, gaps

    def _build_not_demonstrated(
        self,
        req: JobRequirement,
        norm_term: str,
    ) -> Tuple[RequirementMatchResult, List[IdentifiedGap]]:
        result = RequirementMatchResult(
            requirement_id=req.requirement_id,
            raw_requirement_text=req.raw_text,
            normalized_term=norm_term,
            category=req.category,
            priority=req.priority,
            match_type=MatchType.NOT_DEMONSTRATED,
            similarity_score=0.0,
            matched_entities=[],
            effective_verification_state=VerificationState.NOT_DEMONSTRATED,
            evidence_score=0.0,
            explanation=(
                f"[{FulfillmentStatus.NOT_DEMONSTRATED.value}] Sin evidencia registrada en el expediente evaluado para "
                f"'{req.raw_text}'. La ausencia de evidencia no implica inexistencia de la competencia."
            ),
        )
        severity = (
            GapSeverity.CRITICAL
            if req.priority == RequirementPriority.MANDATORY
            else GapSeverity.SECONDARY
        )
        gap = IdentifiedGap(
            requirement_id=req.requirement_id,
            severity=severity,
            title=f"Requisito no demostrado: {req.raw_text}",
            description=(
                f"No se encontró respaldo en el MasterDossier para el requisito "
                f"({req.priority.value}) '{req.raw_text}'."
            ),
            mitigation_suggestion=(
                "Incorporar documentación de soporte (certificado, contrato, CV actualizado o proyecto) "
                "y confirmarla mediante revisión humana si el candidato posee esta competencia."
            ),
        )
        return result, [gap]

    def _build_gaps_for_match(
        self,
        req: JobRequirement,
        result: RequirementMatchResult,
        fulfillment: FulfillmentStatus,
        years_deficit: bool,
        extra_note: str,
    ) -> List[IdentifiedGap]:
        gaps: List[IdentifiedGap] = []
        if result.effective_verification_state in (
            VerificationState.DECLARED,
            VerificationState.PENDING_CONFIRMATION,
        ):
            gaps.append(
                IdentifiedGap(
                    requirement_id=req.requirement_id,
                    severity=GapSeverity.EVIDENTIAL_RISK,
                    title=f"Riesgo probatorio ({result.effective_verification_state.value}): {req.raw_text}",
                    description=(
                        f"El requisito coincide conceptualmente pero su respaldo efectivo está en estado "
                        f"'{result.effective_verification_state.value}', sin confirmación documental verificada."
                    ),
                    mitigation_suggestion=(
                        "Adjuntar evidencia documental verificable y aprobar el hecho en HumanReviewService."
                    ),
                )
            )

        if years_deficit or (
            fulfillment == FulfillmentStatus.PARTIAL
            and result.effective_verification_state == VerificationState.VERIFIED
        ):
            severity = (
                GapSeverity.CRITICAL
                if req.priority == RequirementPriority.MANDATORY and years_deficit
                else GapSeverity.SECONDARY
            )
            gaps.append(
                IdentifiedGap(
                    requirement_id=req.requirement_id,
                    severity=severity,
                    title=f"Cumplimiento parcial: {req.raw_text}",
                    description=extra_note
                    or f"Cobertura parcial ({result.match_type.value}, similitud {result.similarity_score:.2f}).",
                    mitigation_suggestion="Aportar evidencia complementaria que cubra experiencia o alcance faltante.",
                )
            )

        return gaps

    # ------------------------------------------------------------------
    # Scoring y Resumen
    # ------------------------------------------------------------------

    def _compute_scoring(
        self,
        requirements: Sequence[JobRequirement],
        results: Sequence[RequirementMatchResult],
    ) -> ScoringBreakdown:
        total = len(results)
        weights = [2.0 if r.priority == RequirementPriority.MANDATORY else 1.0 for r in results]
        total_weight = sum(weights) or 1.0

        tech_score = sum(w * r.similarity_score * 100.0 for w, r in zip(weights, results)) / total_weight

        matched = [r for r in results if r.match_type != MatchType.NOT_DEMONSTRATED]
        if matched:
            matched_weights = [2.0 if r.priority == RequirementPriority.MANDATORY else 1.0 for r in matched]
            ev_score = (
                sum(w * r.evidence_score * 100.0 for w, r in zip(matched_weights, matched))
                / sum(matched_weights)
            )
        else:
            ev_score = 0.0

        coverage_score = (len(matched) / total) * 100.0 if total > 0 else 0.0

        mandatory_reqs = [r for r in results if r.priority == RequirementPriority.MANDATORY]
        preferred_reqs = [r for r in results if r.priority == RequirementPriority.PREFERRED]

        mandatory_ratio = (
            sum(1 for r in mandatory_reqs if r.match_type != MatchType.NOT_DEMONSTRATED) / len(mandatory_reqs)
            if mandatory_reqs
            else 1.0
        )
        preferred_ratio = (
            sum(1 for r in preferred_reqs if r.match_type != MatchType.NOT_DEMONSTRATED) / len(preferred_reqs)
            if preferred_reqs
            else 1.0
        )

        if not matched:
            overall = 0.0
        else:
            overall = 0.45 * tech_score + 0.30 * ev_score + 0.25 * coverage_score

        return ScoringBreakdown(
            technical_compatibility_score=round(min(100.0, tech_score), 2),
            documentary_evidence_score=round(min(100.0, ev_score), 2),
            requirement_coverage_score=round(min(100.0, coverage_score), 2),
            mandatory_coverage_ratio=round(mandatory_ratio, 4),
            preferred_coverage_ratio=round(preferred_ratio, 4),
            overall_match_score=round(min(100.0, overall), 2),
        )

    def _build_executive_summary(
        self,
        job_identifier: str,
        results: Sequence[RequirementMatchResult],
        scoring: ScoringBreakdown,
        gaps: Sequence[IdentifiedGap],
    ) -> str:
        counts = {status: 0 for status in FulfillmentStatus}
        for r in results:
            counts[classify_fulfillment(r)] += 1

        critical_count = sum(1 for g in gaps if g.severity == GapSeverity.CRITICAL)
        risk_count = sum(1 for g in gaps if g.severity == GapSeverity.EVIDENTIAL_RISK)
        return (
            f"Evaluación de '{job_identifier}': puntaje global {scoring.overall_match_score:.2f}/100 "
            f"(compatibilidad técnica {scoring.technical_compatibility_score:.2f}%, "
            f"respaldo probatorio {scoring.documentary_evidence_score:.2f}%, "
            f"cobertura {scoring.requirement_coverage_score:.2f}%). "
            f"Clasificación: {counts[FulfillmentStatus.FULFILLED]} cumplido(s), "
            f"{counts[FulfillmentStatus.PARTIAL]} parcialmente cumplido(s), "
            f"{counts[FulfillmentStatus.NOT_DEMONSTRATED]} no demostrado(s). "
            f"Brechas críticas: {critical_count}; riesgos probatorios: {risk_count}."
        )


def core_text_from(req: JobRequirement) -> str:
    """Obtiene texto base limpio de un requisito."""
    return clean_requirement_phrase(req.raw_text) or req.raw_text.strip()
