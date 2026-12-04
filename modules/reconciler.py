"""Motor de conciliación no destructivo para el Expediente Profesional Maestro.

Analiza entidades, fuentes documentales y coherencia cronológica para emitir
propuestas de resolución humana sin modificar automáticamente el expediente.
"""

from datetime import date, datetime, timezone
import difflib
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid

from modules.models.dates import parse_flexible_date
from modules.models.dossier import MasterDossier
from modules.models.entities import (
    Certification,
    Education,
    Project,
    Skill,
    WorkExperience,
)
from modules.models.reconciliation import (
    ReconciliationIssueType,
    ReconciliationProposal,
    ReconciliationReport,
)
from modules.models.traceability import VerificationState


# ============================================================================
# Normalización de Nombres y Aliases Conocidos
# ============================================================================

KNOWN_TECH_ALIASES: Dict[str, str] = {
    "k8s": "kubernetes",
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "reactjs": "react",
    "react.js": "react",
    "react": "react",
    "nodejs": "node.js",
    "node.js": "node.js",
    "node": "node.js",
    "aws": "amazon web services",
    "amazon web services": "amazon web services",
    "gcp": "google cloud platform",
    "google cloud": "google cloud platform",
    "google cloud platform": "google cloud platform",
    "ts": "typescript",
    "typescript": "typescript",
    "js": "javascript",
    "javascript": "javascript",
    "py": "python",
    "python": "python",
    "docker": "docker",
    "tf": "terraform",
    "terraform": "terraform",
}

COMPANY_SUFFIX_REGEX = re.compile(
    r"\b(inc\.?|llc\.?|corp\.?|corporation|ltd\.?|limited|s\.?a\.?|s\.?l\.?|gmbh|co\.?)\b",
    re.IGNORECASE,
)

TITLE_ABBREVIATIONS: Dict[str, str] = {
    "sr": "senior",
    "sr.": "senior",
    "jr": "junior",
    "jr.": "junior",
    "dev": "developer",
    "eng": "engineer",
    "mgr": "manager",
    "arch": "architect",
    "lead": "lead",
    "tech": "technical",
}


def normalize_skill_name(name: str) -> str:
    """Normaliza nombres de habilidades y resuelve alias tecnológicos conocidos."""
    raw = name.strip().lower()
    if raw in KNOWN_TECH_ALIASES:
        return KNOWN_TECH_ALIASES[raw]
    cleaned = re.sub(r"[\._\-\s]+", "", raw)
    return KNOWN_TECH_ALIASES.get(cleaned, cleaned)


def normalize_company_name(name: str) -> str:
    """Normaliza nombres corporativos eliminando sufijos legales comunes y puntuación."""
    s = name.strip().lower()
    s = COMPANY_SUFFIX_REGEX.sub("", s)
    s = re.sub(r"[\s,\.\-]+", " ", s).strip()
    return s


def normalize_job_title(title: str) -> str:
    """Expande abreviaturas comunes en cargos laborales para comparación semántica."""
    tokens = re.split(r"[\s/\-]+", title.strip().lower())
    expanded = [TITLE_ABBREVIATIONS.get(t, t) for t in tokens if t]
    return " ".join(expanded)


def string_similarity(s1: str, s2: str) -> float:
    """Calcula similitud de cadenas normalizada mediante difflib."""
    return difflib.SequenceMatcher(None, s1, s2).ratio()


# ============================================================================
# DossierReconciler
# ============================================================================

class DossierReconciler:
    """Motor de análisis y propuesta de conciliación de datos profesionales.
    
    REGLA FUNDAMENTAL:
    No elimina registros ni sobreescribe hechos contradictorios de forma automática.
    Produce propuestas de conciliación (ReconciliationProposal) para auditoría humana.
    """

    def reconcile(self, dossier: MasterDossier) -> ReconciliationReport:
        """Examina el expediente y genera un informe de propuestas de conciliación sin mutar el dossier."""
        proposals: List[ReconciliationProposal] = []

        # 1. Análisis de Habilidades (duplicados exactos, semánticos y evidencia fusionable)
        proposals.extend(self._reconcile_skills(dossier.skills))

        # 2. Análisis de Experiencias Laborales (duplicados, solapamientos e inconsistencias)
        proposals.extend(self._reconcile_experiences(dossier.experiences))

        # 3. Análisis de Certificaciones (duplicados de credenciales y evidencias)
        proposals.extend(self._reconcile_certifications(dossier.certifications))

        # 4. Análisis de Educación (duplicados académicos)
        proposals.extend(self._reconcile_education(dossier.education))

        # 5. Análisis de Proyectos (duplicados de proyectos)
        proposals.extend(self._reconcile_projects(dossier.projects))

        # 6. Cruce inter-entidades (Certificaciones vs Habilidades, Proyectos vs Logros)
        proposals.extend(self._reconcile_cross_entities(dossier))

        # Resumen estadístico por tipo de observación
        summary_by_type: Dict[str, int] = {}
        for p in proposals:
            k = p.issue_type.value
            summary_by_type[k] = summary_by_type.get(k, 0) + 1

        return ReconciliationReport(
            report_id=f"rep_{uuid.uuid4().hex[:10]}",
            generated_at=datetime.now(timezone.utc),
            dossier_id=dossier.dossier_id,
            dossier_version=dossier.version,
            total_proposals=len(proposals),
            proposals=proposals,
            summary_by_type=summary_by_type,
        )

    # ------------------------------------------------------------------------
    # 1. Habilidades
    # ------------------------------------------------------------------------
    def _reconcile_skills(self, skills: List[Skill]) -> List[ReconciliationProposal]:
        proposals: List[ReconciliationProposal] = []
        n = len(skills)

        for i in range(n):
            for j in range(i + 1, n):
                sk1, sk2 = skills[i], skills[j]
                norm1 = normalize_skill_name(sk1.name)
                norm2 = normalize_skill_name(sk2.name)

                docs1 = {e.document_id for e in sk1.traceability.evidences}
                docs2 = {e.document_id for e in sk2.traceability.evidences}
                combined_docs = sorted(list(docs1 | docs2))

                # Duplicado exacto de nombre normalizado
                if norm1 == norm2:
                    # Si provienen de fuentes documentales distintas -> Fusión de evidencia
                    if docs1 and docs2 and docs1 != docs2:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.EVIDENCE_MERGE_PROPOSAL,
                                entity_type="skill",
                                entity_ids=[sk1.skill_id, sk2.skill_id],
                                summary=(
                                    f"La habilidad '{sk1.name}' y '{sk2.name}' representan el mismo concepto "
                                    f"respaldado por múltiples documentos ({combined_docs}). Se propone unificar evidencias."
                                ),
                                suggested_action="merge_evidences",
                                confidence_score=1.0,
                                source_document_ids=combined_docs,
                                proposed_resolution={
                                    "canonical_name": sk1.name,
                                    "combined_evidences_count": len(sk1.traceability.evidences) + len(sk2.traceability.evidences),
                                    "retained_status": (
                                        VerificationState.VERIFIED.value
                                        if VerificationState.VERIFIED in (sk1.traceability.status, sk2.traceability.status)
                                        else sk1.traceability.status.value
                                    ),
                                },
                            )
                        )
                    else:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.EXACT_DUPLICATE,
                                entity_type="skill",
                                entity_ids=[sk1.skill_id, sk2.skill_id],
                                summary=f"Habilidad duplicada exacta detectada: '{sk1.name}' y '{sk2.name}'.",
                                suggested_action="merge_skills",
                                confidence_score=1.0,
                                source_document_ids=combined_docs,
                                proposed_resolution={"keep_id": sk1.skill_id, "redundant_id": sk2.skill_id},
                            )
                        )
                else:
                    # Similitud semántica alta (ej. difflib >= 0.85)
                    sim = string_similarity(norm1, norm2)
                    if sim >= 0.85:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.SEMANTIC_DUPLICATE,
                                entity_type="skill",
                                entity_ids=[sk1.skill_id, sk2.skill_id],
                                summary=f"Posible duplicado semántico entre habilidades: '{sk1.name}' y '{sk2.name}' (similitud: {sim:.2f}).",
                                suggested_action="merge_skills",
                                confidence_score=round(sim, 2),
                                source_document_ids=combined_docs,
                                proposed_resolution={"canonical_candidate": sk1.name, "variant_candidate": sk2.name},
                            )
                        )

        return proposals

    # ------------------------------------------------------------------------
    # 2. Experiencias Laborales
    # ------------------------------------------------------------------------
    def _reconcile_experiences(self, experiences: List[WorkExperience]) -> List[ReconciliationProposal]:
        proposals: List[ReconciliationProposal] = []
        n = len(experiences)

        # A. Detección de duplicados y discrepancias entre empresas similares
        for i in range(n):
            for j in range(i + 1, n):
                e1, e2 = experiences[i], experiences[j]
                c1_norm = normalize_company_name(e1.company)
                c2_norm = normalize_company_name(e2.company)
                t1_norm = normalize_job_title(e1.position)
                t2_norm = normalize_job_title(e2.position)

                docs1 = {e.document_id for e in e1.traceability.evidences}
                docs2 = {e.document_id for e in e2.traceability.evidences}
                combined_docs = sorted(list(docs1 | docs2))

                # Misma empresa (normalizada)
                if c1_norm == c2_norm:
                    # Mismo cargo normalizado
                    if t1_norm == t2_norm:
                        # Mismo período -> Duplicado exacto o fusión de fuentes
                        if e1.start_date == e2.start_date and e1.end_date == e2.end_date:
                            if docs1 and docs2 and docs1 != docs2:
                                proposals.append(
                                    ReconciliationProposal(
                                        issue_type=ReconciliationIssueType.EVIDENCE_MERGE_PROPOSAL,
                                        entity_type="work_experience",
                                        entity_ids=[e1.experience_id, e2.experience_id],
                                        summary=(
                                            f"La experiencia en '{e1.company}' ({e1.position}) figura idéntica "
                                            f"en fuentes distintas ({combined_docs}). Se propone consolidar soportes."
                                        ),
                                        suggested_action="merge_evidences",
                                        confidence_score=1.0,
                                        source_document_ids=combined_docs,
                                    )
                                )
                            else:
                                proposals.append(
                                    ReconciliationProposal(
                                        issue_type=ReconciliationIssueType.EXACT_DUPLICATE,
                                        entity_type="work_experience",
                                        entity_ids=[e1.experience_id, e2.experience_id],
                                        summary=f"Experiencia laboral duplicada exacta en '{e1.company}'.",
                                        suggested_action="merge_experiences",
                                        confidence_score=1.0,
                                        source_document_ids=combined_docs,
                                    )
                                )
                        else:
                            # Mismo cargo en la misma empresa pero con fechas discordantes -> Discrepancia de fuentes
                            proposals.append(
                                ReconciliationProposal(
                                    issue_type=ReconciliationIssueType.SOURCE_DISCREPANCY,
                                    entity_type="work_experience",
                                    entity_ids=[e1.experience_id, e2.experience_id],
                                    summary=(
                                        f"Discrepancia temporal en '{e1.company}' para el cargo '{e1.position}': "
                                        f"[{e1.start_date} - {e1.end_date}] vs [{e2.start_date} - {e2.end_date}]."
                                    ),
                                    suggested_action="clarify_source_dates",
                                    confidence_score=0.9,
                                    source_document_ids=combined_docs,
                                    proposed_resolution={
                                        "dates_variant_1": f"{e1.start_date} a {e1.end_date}",
                                        "dates_variant_2": f"{e2.start_date} a {e2.end_date}",
                                    },
                                )
                            )
                    elif string_similarity(t1_norm, t2_norm) >= 0.75:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.SEMANTIC_DUPLICATE,
                                entity_type="work_experience",
                                entity_ids=[e1.experience_id, e2.experience_id],
                                summary=(
                                    f"Cargos similares en la misma empresa '{e1.company}': "
                                    f"'{e1.position}' vs '{e2.position}'."
                                ),
                                suggested_action="merge_experiences",
                                confidence_score=0.8,
                                source_document_ids=combined_docs,
                            )
                        )

        # B. Detección de Inconsistencias Cronológicas (solapamientos temporales significativos)
        proposals.extend(self._check_chronological_overlaps(experiences))
        return proposals

    def _check_chronological_overlaps(self, experiences: List[WorkExperience]) -> List[ReconciliationProposal]:
        """Detecta solapamientos entre empleos en diferentes compañías."""
        proposals: List[ReconciliationProposal] = []
        n = len(experiences)

        for i in range(n):
            for j in range(i + 1, n):
                e1, e2 = experiences[i], experiences[j]
                if normalize_company_name(e1.company) == normalize_company_name(e2.company):
                    continue  # Ya analizado arriba como misma empresa

                # Parsear fechas de inicio y fin
                try:
                    s1 = parse_flexible_date(e1.start_date, is_end=False)
                    e1_date = date.today() if e1.is_current else parse_flexible_date(e1.end_date, is_end=True)

                    s2 = parse_flexible_date(e2.start_date, is_end=False)
                    e2_date = date.today() if e2.is_current else parse_flexible_date(e2.end_date, is_end=True)

                    if s1 and e1_date and s2 and e2_date:
                        overlap_start = max(s1, s2)
                        overlap_end = min(e1_date, e2_date)

                        # Solapamiento si start <= end por más de 60 días (para descartar transiciones cortas)
                        if overlap_start < overlap_end:
                            days = (overlap_end - overlap_start).days
                            if days > 60:
                                proposals.append(
                                    ReconciliationProposal(
                                        issue_type=ReconciliationIssueType.CHRONOLOGICAL_INCONSISTENCY,
                                        entity_type="work_experience",
                                        entity_ids=[e1.experience_id, e2.experience_id],
                                        summary=(
                                            f"Solapamiento laboral prolongado ({days} días) entre empresas distintas: "
                                            f"'{e1.company}' ({e1.position}) y '{e2.company}' ({e2.position}) "
                                            f"entre {overlap_start} y {overlap_end}."
                                        ),
                                        suggested_action="review_chronology",
                                        confidence_score=0.85,
                                        source_document_ids=sorted(list(
                                            {ev.document_id for ev in e1.traceability.evidences}
                                            | {ev.document_id for ev in e2.traceability.evidences}
                                        )),
                                        proposed_resolution={
                                            "overlap_days": days,
                                            "interval": f"{overlap_start} a {overlap_end}",
                                        },
                                    )
                                )
                except Exception:
                    continue

        return proposals

    # ------------------------------------------------------------------------
    # 3. Certificaciones
    # ------------------------------------------------------------------------
    def _reconcile_certifications(self, certifications: List[Certification]) -> List[ReconciliationProposal]:
        proposals: List[ReconciliationProposal] = []
        n = len(certifications)

        for i in range(n):
            for j in range(i + 1, n):
                c1, c2 = certifications[i], certifications[j]
                n1 = c1.name.strip().lower()
                n2 = c2.name.strip().lower()
                org1 = c1.issuing_organization.strip().lower()
                org2 = c2.issuing_organization.strip().lower()

                docs1 = {e.document_id for e in c1.traceability.evidences}
                docs2 = {e.document_id for e in c2.traceability.evidences}
                combined_docs = sorted(list(docs1 | docs2))

                if n1 == n2 and org1 == org2:
                    if docs1 and docs2 and docs1 != docs2:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.EVIDENCE_MERGE_PROPOSAL,
                                entity_type="certification",
                                entity_ids=[c1.certification_id, c2.certification_id],
                                summary=(
                                    f"La certificación '{c1.name}' emitida por '{c1.issuing_organization}' "
                                    f"está respaldada por múltiples documentos ({combined_docs})."
                                ),
                                suggested_action="merge_evidences",
                                confidence_score=1.0,
                                source_document_ids=combined_docs,
                            )
                        )
                    else:
                        proposals.append(
                            ReconciliationProposal(
                                issue_type=ReconciliationIssueType.EXACT_DUPLICATE,
                                entity_type="certification",
                                entity_ids=[c1.certification_id, c2.certification_id],
                                summary=f"Certificación duplicada: '{c1.name}' ({c1.issuing_organization}).",
                                suggested_action="merge_certifications",
                                confidence_score=1.0,
                                source_document_ids=combined_docs,
                            )
                        )
                elif org1 == org2 and string_similarity(n1, n2) >= 0.8:
                    proposals.append(
                        ReconciliationProposal(
                            issue_type=ReconciliationIssueType.SEMANTIC_DUPLICATE,
                            entity_type="certification",
                            entity_ids=[c1.certification_id, c2.certification_id],
                            summary=f"Certificaciones de denominación similar en '{c1.issuing_organization}': '{c1.name}' vs '{c2.name}'.",
                            suggested_action="merge_certifications",
                            confidence_score=0.85,
                            source_document_ids=combined_docs,
                        )
                    )

        return proposals

    # ------------------------------------------------------------------------
    # 4. Educación
    # ------------------------------------------------------------------------
    def _reconcile_education(self, education_list: List[Education]) -> List[ReconciliationProposal]:
        proposals: List[ReconciliationProposal] = []
        n = len(education_list)

        for i in range(n):
            for j in range(i + 1, n):
                e1, e2 = education_list[i], education_list[j]
                u1 = e1.institution.strip().lower()
                u2 = e2.institution.strip().lower()
                d1 = e1.degree.strip().lower()
                d2 = e2.degree.strip().lower()

                if u1 == u2 and d1 == d2:
                    docs = sorted(list(
                        {ev.document_id for ev in e1.traceability.evidences}
                        | {ev.document_id for ev in e2.traceability.evidences}
                    ))
                    proposals.append(
                        ReconciliationProposal(
                            issue_type=ReconciliationIssueType.EXACT_DUPLICATE,
                            entity_type="education",
                            entity_ids=[e1.education_id, e2.education_id],
                            summary=f"Registro educativo duplicado: '{e1.degree}' en '{e1.institution}'.",
                            suggested_action="merge_education",
                            confidence_score=1.0,
                            source_document_ids=docs,
                        )
                    )

        return proposals

    # ------------------------------------------------------------------------
    # 5. Proyectos
    # ------------------------------------------------------------------------
    def _reconcile_projects(self, projects: List[Project]) -> List[ReconciliationProposal]:
        proposals: List[ReconciliationProposal] = []
        n = len(projects)

        for i in range(n):
            for j in range(i + 1, n):
                p1, p2 = projects[i], projects[j]
                name1 = p1.name.strip().lower()
                name2 = p2.name.strip().lower()

                docs = sorted(list(
                    {ev.document_id for ev in p1.traceability.evidences}
                    | {ev.document_id for ev in p2.traceability.evidences}
                ))

                if name1 == name2:
                    proposals.append(
                        ReconciliationProposal(
                            issue_type=ReconciliationIssueType.EXACT_DUPLICATE,
                            entity_type="project",
                            entity_ids=[p1.project_id, p2.project_id],
                            summary=f"Proyecto duplicado: '{p1.name}'.",
                            suggested_action="merge_projects",
                            confidence_score=1.0,
                            source_document_ids=docs,
                        )
                    )
                elif string_similarity(name1, name2) >= 0.85:
                    proposals.append(
                        ReconciliationProposal(
                            issue_type=ReconciliationIssueType.SEMANTIC_DUPLICATE,
                            entity_type="project",
                            entity_ids=[p1.project_id, p2.project_id],
                            summary=f"Proyectos con títulos muy similares: '{p1.name}' vs '{p2.name}'.",
                            suggested_action="merge_projects",
                            confidence_score=0.85,
                            source_document_ids=docs,
                        )
                    )

        return proposals

    # ------------------------------------------------------------------------
    # 6. Cruce Inter-Entidades
    # ------------------------------------------------------------------------
    def _reconcile_cross_entities(self, dossier: MasterDossier) -> List[ReconciliationProposal]:
        """Detecta duplicidad o correspondencia entre diferentes categorías de entidad."""
        proposals: List[ReconciliationProposal] = []

        # Certificación vs Habilidad (ej. CKA o AWS Solutions Architect registrado en ambas)
        for cert in dossier.certifications:
            cert_name_norm = cert.name.strip().lower()
            for skill in dossier.skills:
                skill_name_norm = skill.name.strip().lower()
                if skill_name_norm in cert_name_norm or cert_name_norm in skill_name_norm:
                    proposals.append(
                        ReconciliationProposal(
                            issue_type=ReconciliationIssueType.CROSS_ENTITY_DUPLICATE,
                            entity_type="cross_entity",
                            entity_ids=[cert.certification_id, skill.skill_id],
                            summary=(
                                f"Posible duplicidad conceptual: La certificación '{cert.name}' "
                                f"también está catalogada como habilidad independiente '{skill.name}'."
                            ),
                            suggested_action="review_cross_entity_duplication",
                            confidence_score=0.8,
                            source_document_ids=sorted(list(
                                {ev.document_id for ev in cert.traceability.evidences}
                                | {ev.document_id for ev in skill.traceability.evidences}
                            )),
                            proposed_resolution={
                                "certification": cert.name,
                                "skill": skill.name,
                                "recommendation": "Vincular habilidad a la certificación o conservar ambas intencionalmente",
                            },
                        )
                    )

        return proposals
