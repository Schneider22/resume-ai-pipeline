"""Auditor determinista de consistencia factual y trazabilidad curricular (Incremento 4).

Examina cada afirmación y sección de una TailoredResumeProposal contrastándola
directamente contra el MasterDossier original y sus DocumentSource, detectando
alteraciones, escalaciones indebidas de estado o afirmaciones sin respaldo sin
modificar el expediente ni promover hechos pendientes a verificados.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union
import uuid

from pydantic import BaseModel, ConfigDict, Field

from modules.matching_retriever import normalize_matching_term, strip_accents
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
from modules.resume_tailor import (
    ClaimCategory,
    TailoredCertificationItem,
    TailoredClaim,
    TailoredEducationItem,
    TailoredExperienceItem,
    TailoredProjectItem,
    TailoredResumeProposal,
    TailoredSkillItem,
)


class FactAuditStatus(str, Enum):
    """Clasificación oficial de auditoría por afirmación."""

    SUPPORTED = "respaldado"
    PENDING_CONFIRMATION = "pendiente_de_confirmacion"
    UNSUPPORTED = "no_respaldado"


class AlterationFinding(BaseModel):
    """Detalle inmutable de una alteración factual o discrepancia detectada."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    field_name: str
    expected_value: Optional[str] = None
    observed_value: Optional[str] = None
    reason: str


class ClaimAuditResult(BaseModel):
    """Dictamen auditable de una afirmación o elemento de la propuesta."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str
    category: ClaimCategory
    claim_text: str
    audit_status: FactAuditStatus
    dossier_verification_state: VerificationState
    proposal_verification_state: VerificationState
    source_entity_type: Optional[str] = None
    source_entity_id: Optional[str] = None
    evidences: List[EvidenceReference] = Field(default_factory=list)
    issues: List[str] = Field(default_factory=list)


class FactCheckReport(BaseModel):
    """Informe consolidado e inmutable de auditoría de afirmaciones."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    audit_id: str = Field(default_factory=lambda: f"audit_{uuid.uuid4().hex[:10]}")
    audited_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    proposal_id: str
    dossier_id: str
    dossier_version: str
    dossier_content_hash: str

    total_claims_checked: int = Field(ge=0)
    supported_count: int = Field(ge=0)
    pending_count: int = Field(ge=0)
    unsupported_count: int = Field(ge=0)

    is_factually_clean: bool = Field(
        description="True solo si unsupported_count == 0 y no existen alteraciones detectadas"
    )
    alterations_detected: List[AlterationFinding] = Field(default_factory=list)
    status_escalation_attempts: int = Field(default=0, ge=0)
    claim_results: List[ClaimAuditResult] = Field(default_factory=list)
    summary: str

    def to_markdown(self) -> str:
        """Renderiza el informe de auditoría factual en Markdown legible."""
        lines = [
            f"# Auditoría Factual de Propuesta Curricular (`{self.audit_id}`)",
            "",
            f"- **Propuesta:** `{self.proposal_id}`",
            f"- **Expediente:** `{self.dossier_id}` (`{self.dossier_version}`)",
            f"- **Hash SHA-256 expediente:** `{self.dossier_content_hash}`",
            f"- **Estado factual limpio:** {'SÍ' if self.is_factually_clean else 'NO'}",
            f"- **Respaldados:** {self.supported_count} | **Pendientes de confirmación:** {self.pending_count} | **No respaldados:** {self.unsupported_count}",
            "",
            "## Resumen",
            "",
            self.summary,
            "",
            "## Detalle por Afirmación",
            "",
            "| ID | Categoría | Dictamen | Estado Dossier | Entidad | Observaciones |",
            "| :--- | :---: | :---: | :---: | :--- | :--- |",
        ]
        for res in self.claim_results:
            entity_ref = f"{res.source_entity_type}:{res.source_entity_id}" if res.source_entity_id else "N/A"
            obs = "; ".join(res.issues) if res.issues else "Sin observaciones"
            lines.append(
                f"| `{res.claim_id}` | {res.category.value} | **{res.audit_status.value}** | "
                f"`{res.dossier_verification_state.value}` | `{entity_ref}` | {obs} |"
            )

        if self.alterations_detected:
            lines.extend(["", "## Alteraciones Detectadas", ""])
            for alt in self.alterations_detected:
                lines.append(
                    f"- **`{alt.claim_id}` ({alt.field_name}):** {alt.reason} "
                    f"(esperado=`{alt.expected_value}`, observado=`{alt.observed_value}`)"
                )

        return "\n".join(lines) + "\n"

    def save_json(self, output_path: Union[str, Path]) -> Path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return path


_NUMBER_REGEX = re.compile(r"\d+(?:\.\d+)?%?")


def _extract_numeric_tokens(text: str) -> Set[str]:
    return set(_NUMBER_REGEX.findall(text or ""))


class FactChecker:
    """Validador determinista de verdad documental entre TailoredResumeProposal y MasterDossier."""

    def __init__(self) -> None:
        self.logger = logging.getLogger("ResumeAI")

    def audit(
        self,
        proposal: TailoredResumeProposal,
        dossier: MasterDossier,
    ) -> FactCheckReport:
        """Audita íntegramente todas las secciones y afirmaciones de la propuesta."""
        if not isinstance(proposal, TailoredResumeProposal):
            raise ValueError("Se requiere una instancia válida de TailoredResumeProposal.")
        if not isinstance(dossier, MasterDossier):
            raise ValueError("Se requiere una instancia válida de MasterDossier.")
        if proposal.dossier_id != dossier.dossier_id:
            raise ValueError(
                f"El dossier_id de la propuesta ('{proposal.dossier_id}') no coincide con "
                f"el expediente ('{dossier.dossier_id}')."
            )

        dossier_hash = hashlib.sha256(dossier.model_dump_json().encode("utf-8")).hexdigest()
        indexes = self._build_dossier_indexes(dossier)

        results: List[ClaimAuditResult] = []
        alterations: List[AlterationFinding] = []
        audited_claim_ids: Set[str] = set()

        # 1. Auditar identidad y titular profesional
        if proposal.identity is not None:
            res = self._audit_identity(proposal, dossier, alterations)
            results.append(res)
            audited_claim_ids.add(res.claim_id)

        headline_res = self._audit_headline(proposal, dossier, alterations)
        if headline_res is not None:
            results.append(headline_res)
            audited_claim_ids.add(headline_res.claim_id)

        # 2. Auditar experiencias laborales, responsabilidades y logros
        for exp in proposal.experiences:
            exp_res = self._audit_experience_item(exp, dossier, indexes, alterations)
            results.append(exp_res)
            audited_claim_ids.add(exp_res.claim_id)

            for resp in exp.responsibilities:
                r_res = self._audit_single_claim(resp, dossier, indexes, alterations)
                results.append(r_res)
                audited_claim_ids.add(r_res.claim_id)

            for ach in exp.achievements:
                a_res = self._audit_single_claim(ach, dossier, indexes, alterations)
                results.append(a_res)
                audited_claim_ids.add(a_res.claim_id)

        # 3. Auditar habilidades, educación, certificaciones y proyectos
        for sk in proposal.skills:
            s_res = self._audit_skill_item(sk, dossier, indexes, alterations)
            results.append(s_res)
            audited_claim_ids.add(s_res.claim_id)

        for edu in proposal.education:
            ed_res = self._audit_education_item(edu, dossier, indexes, alterations)
            results.append(ed_res)
            audited_claim_ids.add(ed_res.claim_id)

        for cert in proposal.certifications:
            c_res = self._audit_certification_item(cert, dossier, indexes, alterations)
            results.append(c_res)
            audited_claim_ids.add(c_res.claim_id)

        for prj in proposal.projects:
            p_res = self._audit_project_item(prj, dossier, indexes, alterations)
            results.append(p_res)
            audited_claim_ids.add(p_res.claim_id)

        # 4. Auditar summary_claims y cualquier afirmación adicional inyectada en claims_index
        for clm in [*proposal.summary_claims, *proposal.claims_index]:
            if clm.claim_id in audited_claim_ids:
                continue
            c_res = self._audit_single_claim(clm, dossier, indexes, alterations)
            results.append(c_res)
            audited_claim_ids.add(c_res.claim_id)

        supported_count = sum(1 for r in results if r.audit_status == FactAuditStatus.SUPPORTED)
        pending_count = sum(1 for r in results if r.audit_status == FactAuditStatus.PENDING_CONFIRMATION)
        unsupported_count = sum(1 for r in results if r.audit_status == FactAuditStatus.UNSUPPORTED)
        escalations = sum(1 for a in alterations if a.field_name == "verification_status")

        is_clean = unsupported_count == 0 and len(alterations) == 0
        summary = (
            f"Auditoría factual completada sobre '{proposal.target_job_identifier}': "
            f"{len(results)} afirmaciones evaluadas -> {supported_count} respaldada(s), "
            f"{pending_count} pendiente(s) de confirmación, {unsupported_count} no respaldada(s). "
            f"Alteraciones detectadas: {len(alterations)}."
        )

        return FactCheckReport(
            proposal_id=proposal.proposal_id,
            dossier_id=dossier.dossier_id,
            dossier_version=dossier.version,
            dossier_content_hash=dossier_hash,
            total_claims_checked=len(results),
            supported_count=supported_count,
            pending_count=pending_count,
            unsupported_count=unsupported_count,
            is_factually_clean=is_clean,
            alterations_detected=alterations,
            status_escalation_attempts=escalations,
            claim_results=results,
            summary=summary,
        )

    # ------------------------------------------------------------------
    # Indexación y resolución contra fuentes reales del MasterDossier
    # ------------------------------------------------------------------

    def _build_dossier_indexes(self, dossier: MasterDossier) -> Dict[str, Any]:
        achievements: Dict[str, Tuple[WorkExperience, Achievement]] = {}
        for exp in dossier.experiences:
            for ach in exp.achievements:
                achievements[ach.achievement_id] = (exp, ach)

        return {
            "experience": {e.experience_id: e for e in dossier.experiences},
            "achievement": achievements,
            "skill": {s.skill_id: s for s in dossier.skills},
            "education": {e.education_id: e for e in dossier.education},
            "certification": {c.certification_id: c for c in dossier.certifications},
            "project": {p.project_id: p for p in dossier.projects},
        }

    def _resolve_dossier_evidences(
        self,
        dossier: MasterDossier,
        evidences: Sequence[Evidence],
    ) -> List[EvidenceReference]:
        refs: List[EvidenceReference] = []
        for ev in evidences:
            src = dossier.get_source(ev.document_id)
            if src is None:
                continue
            refs.append(
                EvidenceReference(
                    document_id=ev.document_id,
                    source_filename=src.filename,
                    source_hash_sha256=src.file_hash_sha256,
                    page_number=ev.page_number,
                    excerpt=ev.excerpt,
                    extraction_method=ev.extraction_method,
                )
            )
        return refs

    def _classify_base_status(
        self,
        *,
        claim_id: str,
        entity_type: str,
        entity_id: str,
        proposal_status: VerificationState,
        dossier_status: VerificationState,
        dossier_evidences: List[EvidenceReference],
        issues: List[str],
        alterations: List[AlterationFinding],
    ) -> FactAuditStatus:
        # Detectar escalación ilegal (ej. propuesta dice VERIFIED pero dossier dice PENDING o DECLARED)
        if proposal_status == VerificationState.VERIFIED and dossier_status != VerificationState.VERIFIED:
            msg = (
                f"Intento de escalación de estado: la propuesta marca 'verified' pero el expediente "
                f"registra '{dossier_status.value}'."
            )
            issues.append(msg)
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    field_name="verification_status",
                    expected_value=dossier_status.value,
                    observed_value=proposal_status.value,
                    reason=msg,
                )
            )
            return FactAuditStatus.UNSUPPORTED

        if dossier_status == VerificationState.NOT_DEMONSTRATED:
            issues.append("La entidad figura como 'not_demonstrated' en el expediente maestro.")
            return FactAuditStatus.UNSUPPORTED

        if dossier_status == VerificationState.VERIFIED:
            if not dossier_evidences:
                issues.append(
                    "La entidad figura como 'verified' pero carece de referencias documentales válidas."
                )
                return FactAuditStatus.UNSUPPORTED
            return FactAuditStatus.SUPPORTED

        # DECLARED o PENDING_CONFIRMATION nunca se promueven a respaldado
        if dossier_status == VerificationState.DECLARED:
            issues.append("Hecho en estado 'declared': afirma el candidato sin soporte documental verificado.")
        else:
            issues.append("Hecho en estado 'pending_confirmation': requiere revisión humana antes de uso oficial.")
        return FactAuditStatus.PENDING_CONFIRMATION

    def _check_field_equality(
        self,
        *,
        claim_id: str,
        entity_type: str,
        entity_id: str,
        field_name: str,
        expected: Any,
        observed: Any,
        issues: List[str],
        alterations: List[AlterationFinding],
    ) -> None:
        if expected != observed:
            msg = f"Alteración detectada en '{field_name}'."
            issues.append(f"{msg} Esperado={expected!r}, observado={observed!r}.")
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    field_name=field_name,
                    expected_value=str(expected),
                    observed_value=str(observed),
                    reason=msg,
                )
            )

    # ------------------------------------------------------------------
    # Auditores específicos por entidad / sección
    # ------------------------------------------------------------------

    def _audit_identity(
        self,
        proposal: TailoredResumeProposal,
        dossier: MasterDossier,
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = "audit_identity"
        if dossier.identity is None:
            msg = "La propuesta incluye identidad profesional pero el expediente no registra identidad."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="identity",
                    entity_id=dossier.dossier_id,
                    field_name="identity",
                    expected_value="None",
                    observed_value=proposal.identity.full_name if proposal.identity else None,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.IDENTITY,
                claim_text=proposal.identity.full_name if proposal.identity else "",
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=VerificationState.NOT_DEMONSTRATED,
                issues=[msg],
            )

        issues: List[str] = []
        d_id = dossier.identity
        p_id = proposal.identity
        self._check_field_equality(
            claim_id=claim_id,
            entity_type="identity",
            entity_id=dossier.dossier_id,
            field_name="full_name",
            expected=d_id.full_name,
            observed=p_id.full_name,
            issues=issues,
            alterations=alterations,
        )
        evs = self._resolve_dossier_evidences(dossier, d_id.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="identity",
            entity_id=dossier.dossier_id,
            proposal_status=p_id.traceability.status,
            dossier_status=d_id.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any("Alteración detectada" in i for i in issues):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.IDENTITY,
            claim_text=p_id.full_name,
            audit_status=status,
            dossier_verification_state=d_id.traceability.status,
            proposal_verification_state=p_id.traceability.status,
            source_entity_type="identity",
            source_entity_id=dossier.dossier_id,
            evidences=evs,
            issues=issues,
        )

    def _audit_headline(
        self,
        proposal: TailoredResumeProposal,
        dossier: MasterDossier,
        alterations: List[AlterationFinding],
    ) -> Optional[ClaimAuditResult]:
        allowed_headlines: Set[str] = {"Perfil Profesional"}
        if dossier.identity:
            allowed_headlines.add(dossier.identity.full_name.strip())
            if dossier.identity.professional_headline:
                allowed_headlines.add(dossier.identity.professional_headline.strip())
        for exp in dossier.experiences:
            allowed_headlines.add(exp.position.strip())

        if proposal.headline.strip() in allowed_headlines:
            return None

        msg = f"El titular '{proposal.headline}' no corresponde a cargos ni titular registrados en el expediente."
        alterations.append(
            AlterationFinding(
                claim_id="audit_headline",
                entity_type="identity",
                entity_id=dossier.dossier_id,
                field_name="headline",
                expected_value=", ".join(sorted(allowed_headlines)),
                observed_value=proposal.headline,
                reason=msg,
            )
        )
        return ClaimAuditResult(
            claim_id="audit_headline",
            category=ClaimCategory.IDENTITY,
            claim_text=proposal.headline,
            audit_status=FactAuditStatus.UNSUPPORTED,
            dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
            proposal_verification_state=VerificationState.NOT_DEMONSTRATED,
            source_entity_type="identity",
            source_entity_id=dossier.dossier_id,
            issues=[msg],
        )

    def _audit_experience_item(
        self,
        exp: TailoredExperienceItem,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = f"clm_exp_{exp.experience_id}"
        text = f"{exp.position} @ {exp.company} ({exp.start_date} - {exp.end_date or 'Present'})"
        src_exp: Optional[WorkExperience] = indexes["experience"].get(exp.experience_id)
        if src_exp is None:
            msg = f"La experiencia '{exp.experience_id}' no existe en el expediente maestro."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="experience",
                    entity_id=exp.experience_id,
                    field_name="experience_id",
                    expected_value="existente en dossier",
                    observed_value=exp.experience_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.EXPERIENCE,
                claim_text=text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=exp.verification_status,
                source_entity_type="experience",
                source_entity_id=exp.experience_id,
                issues=[msg],
            )

        issues: List[str] = []
        for field_name, expected, observed in (
            ("company", src_exp.company, exp.company),
            ("position", src_exp.position, exp.position),
            ("start_date", src_exp.start_date, exp.start_date),
            ("end_date", src_exp.end_date, exp.end_date),
            ("is_current", src_exp.is_current, exp.is_current),
        ):
            self._check_field_equality(
                claim_id=claim_id,
                entity_type="experience",
                entity_id=exp.experience_id,
                field_name=field_name,
                expected=expected,
                observed=observed,
                issues=issues,
                alterations=alterations,
            )

        # Verificar que no se agregaron tecnologías inexistentes en la experiencia origen
        allowed_techs = {strip_accents(t).strip().lower() for t in src_exp.technologies_used}
        for tech in exp.technologies_used:
            if strip_accents(tech).strip().lower() not in allowed_techs:
                msg = f"Tecnología '{tech}' no consta en technologies_used de '{exp.experience_id}'."
                issues.append(msg)
                alterations.append(
                    AlterationFinding(
                        claim_id=claim_id,
                        entity_type="experience",
                        entity_id=exp.experience_id,
                        field_name="technologies_used",
                        expected_value=", ".join(src_exp.technologies_used),
                        observed_value=tech,
                        reason=msg,
                    )
                )

        evs = self._resolve_dossier_evidences(dossier, src_exp.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="experience",
            entity_id=exp.experience_id,
            proposal_status=exp.verification_status,
            dossier_status=src_exp.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.EXPERIENCE,
            claim_text=text,
            audit_status=status,
            dossier_verification_state=src_exp.traceability.status,
            proposal_verification_state=exp.verification_status,
            source_entity_type="experience",
            source_entity_id=exp.experience_id,
            evidences=evs,
            issues=issues,
        )

    def _audit_skill_item(
        self,
        sk: TailoredSkillItem,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = f"clm_skill_{sk.skill_id}"
        src_sk: Optional[Skill] = indexes["skill"].get(sk.skill_id)
        if src_sk is None:
            msg = f"La habilidad '{sk.skill_id}' no existe en el expediente maestro."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    field_name="skill_id",
                    expected_value="existente en dossier",
                    observed_value=sk.skill_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.SKILL,
                claim_text=sk.ats_display_name,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=sk.verification_status,
                source_entity_type="skill",
                source_entity_id=sk.skill_id,
                issues=[msg],
            )

        issues: List[str] = []
        self._check_field_equality(
            claim_id=claim_id,
            entity_type="skill",
            entity_id=sk.skill_id,
            field_name="original_name",
            expected=src_sk.name,
            observed=sk.original_name,
            issues=issues,
            alterations=alterations,
        )
        self._check_field_equality(
            claim_id=claim_id,
            entity_type="skill",
            entity_id=sk.skill_id,
            field_name="years_of_experience",
            expected=src_sk.years_of_experience,
            observed=sk.years_of_experience,
            issues=issues,
            alterations=alterations,
        )

        # Validar que ats_display_name sea exactamente original_name o "<original_name> (<equivalente>)"
        if not self._is_valid_ats_label(src_sk.name, sk.ats_display_name):
            msg = f"Etiqueta ATS '{sk.ats_display_name}' altera el significado de '{src_sk.name}'."
            issues.append(msg)
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="skill",
                    entity_id=sk.skill_id,
                    field_name="ats_display_name",
                    expected_value=src_sk.name,
                    observed_value=sk.ats_display_name,
                    reason=msg,
                )
            )

        evs = self._resolve_dossier_evidences(dossier, src_sk.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="skill",
            entity_id=sk.skill_id,
            proposal_status=sk.verification_status,
            dossier_status=src_sk.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.SKILL,
            claim_text=sk.ats_display_name,
            audit_status=status,
            dossier_verification_state=src_sk.traceability.status,
            proposal_verification_state=sk.verification_status,
            source_entity_type="skill",
            source_entity_id=sk.skill_id,
            evidences=evs,
            issues=issues,
        )

    def _is_valid_ats_label(self, original_name: str, ats_display_name: str) -> bool:
        if ats_display_name.strip() == original_name.strip():
            return True
        m = re.match(r"^(.*?)\s*\(([^()]+)\)$", ats_display_name.strip())
        if not m:
            return False
        base, alias = m.group(1).strip(), m.group(2).strip()
        if base != original_name.strip():
            return False
        return normalize_matching_term(base) == normalize_matching_term(alias)

    def _audit_education_item(
        self,
        edu: TailoredEducationItem,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = f"clm_edu_{edu.education_id}"
        text = f"{edu.degree} — {edu.institution}"
        src_edu: Optional[Education] = indexes["education"].get(edu.education_id)
        if src_edu is None:
            msg = f"El registro educativo '{edu.education_id}' no existe en el expediente."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="education",
                    entity_id=edu.education_id,
                    field_name="education_id",
                    expected_value="existente en dossier",
                    observed_value=edu.education_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.EDUCATION,
                claim_text=text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=edu.verification_status,
                source_entity_type="education",
                source_entity_id=edu.education_id,
                issues=[msg],
            )

        issues: List[str] = []
        for field_name, expected, observed in (
            ("institution", src_edu.institution, edu.institution),
            ("degree", src_edu.degree, edu.degree),
            ("field_of_study", src_edu.field_of_study, edu.field_of_study),
            ("start_date", src_edu.start_date, edu.start_date),
            ("end_date", src_edu.end_date, edu.end_date),
            ("is_completed", src_edu.is_completed, edu.is_completed),
        ):
            self._check_field_equality(
                claim_id=claim_id,
                entity_type="education",
                entity_id=edu.education_id,
                field_name=field_name,
                expected=expected,
                observed=observed,
                issues=issues,
                alterations=alterations,
            )

        evs = self._resolve_dossier_evidences(dossier, src_edu.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="education",
            entity_id=edu.education_id,
            proposal_status=edu.verification_status,
            dossier_status=src_edu.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.EDUCATION,
            claim_text=text,
            audit_status=status,
            dossier_verification_state=src_edu.traceability.status,
            proposal_verification_state=edu.verification_status,
            source_entity_type="education",
            source_entity_id=edu.education_id,
            evidences=evs,
            issues=issues,
        )

    def _audit_certification_item(
        self,
        cert: TailoredCertificationItem,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = f"clm_cert_{cert.certification_id}"
        text = f"{cert.name} ({cert.issuing_organization})"
        src_cert: Optional[Certification] = indexes["certification"].get(cert.certification_id)
        if src_cert is None:
            msg = f"La certificación '{cert.certification_id}' no existe en el expediente."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="certification",
                    entity_id=cert.certification_id,
                    field_name="certification_id",
                    expected_value="existente en dossier",
                    observed_value=cert.certification_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.CERTIFICATION,
                claim_text=text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=cert.verification_status,
                source_entity_type="certification",
                source_entity_id=cert.certification_id,
                issues=[msg],
            )

        issues: List[str] = []
        for field_name, expected, observed in (
            ("name", src_cert.name, cert.name),
            ("issuing_organization", src_cert.issuing_organization, cert.issuing_organization),
            ("issue_date", src_cert.issue_date, cert.issue_date),
            ("expiration_date", src_cert.expiration_date, cert.expiration_date),
            ("credential_id", src_cert.credential_id, cert.credential_id),
            ("does_not_expire", src_cert.does_not_expire, cert.does_not_expire),
        ):
            self._check_field_equality(
                claim_id=claim_id,
                entity_type="certification",
                entity_id=cert.certification_id,
                field_name=field_name,
                expected=expected,
                observed=observed,
                issues=issues,
                alterations=alterations,
            )

        evs = self._resolve_dossier_evidences(dossier, src_cert.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="certification",
            entity_id=cert.certification_id,
            proposal_status=cert.verification_status,
            dossier_status=src_cert.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.CERTIFICATION,
            claim_text=text,
            audit_status=status,
            dossier_verification_state=src_cert.traceability.status,
            proposal_verification_state=cert.verification_status,
            source_entity_type="certification",
            source_entity_id=cert.certification_id,
            evidences=evs,
            issues=issues,
        )

    def _audit_project_item(
        self,
        prj: TailoredProjectItem,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        claim_id = f"clm_proj_{prj.project_id}"
        text = f"{prj.name}: {prj.description}"
        src_prj: Optional[Project] = indexes["project"].get(prj.project_id)
        if src_prj is None:
            msg = f"El proyecto '{prj.project_id}' no existe en el expediente."
            alterations.append(
                AlterationFinding(
                    claim_id=claim_id,
                    entity_type="project",
                    entity_id=prj.project_id,
                    field_name="project_id",
                    expected_value="existente en dossier",
                    observed_value=prj.project_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim_id,
                category=ClaimCategory.PROJECT,
                claim_text=text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=prj.verification_status,
                source_entity_type="project",
                source_entity_id=prj.project_id,
                issues=[msg],
            )

        issues: List[str] = []
        for field_name, expected, observed in (
            ("name", src_prj.name, prj.name),
            ("description", src_prj.description, prj.description),
            ("role", src_prj.role, prj.role),
            ("results", src_prj.results, prj.results),
            ("start_date", src_prj.start_date, prj.start_date),
            ("end_date", src_prj.end_date, prj.end_date),
        ):
            self._check_field_equality(
                claim_id=claim_id,
                entity_type="project",
                entity_id=prj.project_id,
                field_name=field_name,
                expected=expected,
                observed=observed,
                issues=issues,
                alterations=alterations,
            )

        allowed_techs = {strip_accents(t).strip().lower() for t in src_prj.technologies}
        for tech in prj.technologies:
            if strip_accents(tech).strip().lower() not in allowed_techs:
                msg = f"Tecnología '{tech}' no consta en proyecto '{prj.project_id}'."
                issues.append(msg)
                alterations.append(
                    AlterationFinding(
                        claim_id=claim_id,
                        entity_type="project",
                        entity_id=prj.project_id,
                        field_name="technologies",
                        expected_value=", ".join(src_prj.technologies),
                        observed_value=tech,
                        reason=msg,
                    )
                )

        evs = self._resolve_dossier_evidences(dossier, src_prj.traceability.evidences)
        status = self._classify_base_status(
            claim_id=claim_id,
            entity_type="project",
            entity_id=prj.project_id,
            proposal_status=prj.verification_status,
            dossier_status=src_prj.traceability.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim_id,
            category=ClaimCategory.PROJECT,
            claim_text=text,
            audit_status=status,
            dossier_verification_state=src_prj.traceability.status,
            proposal_verification_state=prj.verification_status,
            source_entity_type="project",
            source_entity_id=prj.project_id,
            evidences=evs,
            issues=issues,
        )

    def _audit_single_claim(
        self,
        claim: TailoredClaim,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        alterations: List[AlterationFinding],
    ) -> ClaimAuditResult:
        e_type = (claim.source_entity_type or "").strip().lower()
        e_id = (claim.source_entity_id or "").strip()
        if not e_type or not e_id:
            msg = "Afirmación sin referencia a entidad origen en MasterDossier."
            alterations.append(
                AlterationFinding(
                    claim_id=claim.claim_id,
                    entity_type=claim.source_entity_type,
                    entity_id=claim.source_entity_id,
                    field_name="source_entity_id",
                    expected_value="referencia válida",
                    observed_value=claim.source_entity_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim.claim_id,
                category=claim.category,
                claim_text=claim.text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=claim.verification_status,
                source_entity_type=claim.source_entity_type,
                source_entity_id=claim.source_entity_id,
                issues=[msg],
            )

        src_entity, dossier_trace, source_corpus = self._lookup_source_entity(
            dossier, indexes, e_type, e_id
        )
        if src_entity is None or dossier_trace is None:
            msg = f"La entidad referenciada ({e_type}:{e_id}) no existe en el expediente maestro."
            alterations.append(
                AlterationFinding(
                    claim_id=claim.claim_id,
                    entity_type=e_type,
                    entity_id=e_id,
                    field_name="source_entity_id",
                    expected_value="existente en dossier",
                    observed_value=e_id,
                    reason=msg,
                )
            )
            return ClaimAuditResult(
                claim_id=claim.claim_id,
                category=claim.category,
                claim_text=claim.text,
                audit_status=FactAuditStatus.UNSUPPORTED,
                dossier_verification_state=VerificationState.NOT_DEMONSTRATED,
                proposal_verification_state=claim.verification_status,
                source_entity_type=e_type,
                source_entity_id=e_id,
                issues=[msg],
            )

        issues: List[str] = []
        # Verificar cifras/métricas para impedir inflación numérica o porcentajes inventados
        claim_nums = _extract_numeric_tokens(claim.text)
        source_nums = _extract_numeric_tokens(source_corpus)
        ungrounded_nums = claim_nums - source_nums
        if ungrounded_nums:
            msg = f"Métricas o cifras numéricas no respaldadas en '{e_type}:{e_id}': {sorted(ungrounded_nums)}."
            issues.append(msg)
            alterations.append(
                AlterationFinding(
                    claim_id=claim.claim_id,
                    entity_type=e_type,
                    entity_id=e_id,
                    field_name="numeric_metrics",
                    expected_value=", ".join(sorted(source_nums)) or "sin cifras",
                    observed_value=", ".join(sorted(ungrounded_nums)),
                    reason=msg,
                )
            )

        # Para afirmaciones de resumen sobre skill, validar correspondencia del término
        if e_type == "skill" and isinstance(src_entity, Skill):
            norm_src = normalize_matching_term(src_entity.name)
            norm_claim = strip_accents(claim.text).lower()
            if strip_accents(src_entity.name).lower() not in norm_claim and norm_src not in norm_claim:
                msg = f"La afirmación no coincide con la habilidad registrada '{src_entity.name}'."
                issues.append(msg)
                alterations.append(
                    AlterationFinding(
                        claim_id=claim.claim_id,
                        entity_type=e_type,
                        entity_id=e_id,
                        field_name="text",
                        expected_value=src_entity.name,
                        observed_value=claim.text,
                        reason=msg,
                    )
                )

        # Verificar que las afirmaciones de responsabilidad o logro pertenezcan textualmente al origen
        if e_type == "achievement" and isinstance(src_entity, Achievement):
            if strip_accents(src_entity.description.strip()).lower() not in strip_accents(claim.text).lower():
                msg = "El texto del logro fue alterado respecto a la descripción original del expediente."
                issues.append(msg)
                alterations.append(
                    AlterationFinding(
                        claim_id=claim.claim_id,
                        entity_type=e_type,
                        entity_id=e_id,
                        field_name="description",
                        expected_value=src_entity.description,
                        observed_value=claim.text,
                        reason=msg,
                    )
                )

        if (
            e_type == "experience"
            and claim.category == ClaimCategory.EXPERIENCE
            and isinstance(src_entity, WorkExperience)
            and "_resp_" in claim.claim_id
        ):
            normalized_resps = {strip_accents(r).strip().lower() for r in src_entity.responsibilities}
            if strip_accents(claim.text).strip().lower() not in normalized_resps:
                msg = "La responsabilidad presentada fue alterada o no figura en el expediente."
                issues.append(msg)
                alterations.append(
                    AlterationFinding(
                        claim_id=claim.claim_id,
                        entity_type=e_type,
                        entity_id=e_id,
                        field_name="responsibilities",
                        expected_value="responsabilidad exacta en dossier",
                        observed_value=claim.text,
                        reason=msg,
                    )
                )

        evs = self._resolve_dossier_evidences(dossier, dossier_trace.evidences)
        status = self._classify_base_status(
            claim_id=claim.claim_id,
            entity_type=e_type,
            entity_id=e_id,
            proposal_status=claim.verification_status,
            dossier_status=dossier_trace.status,
            dossier_evidences=evs,
            issues=issues,
            alterations=alterations,
        )
        if any(a.claim_id == claim.claim_id for a in alterations):
            status = FactAuditStatus.UNSUPPORTED

        return ClaimAuditResult(
            claim_id=claim.claim_id,
            category=claim.category,
            claim_text=claim.text,
            audit_status=status,
            dossier_verification_state=dossier_trace.status,
            proposal_verification_state=claim.verification_status,
            source_entity_type=e_type,
            source_entity_id=e_id,
            evidences=evs,
            issues=issues,
        )

    def _lookup_source_entity(
        self,
        dossier: MasterDossier,
        indexes: Dict[str, Any],
        entity_type: str,
        entity_id: str,
    ) -> Tuple[Optional[Any], Optional[Any], str]:
        if entity_type == "identity" and dossier.identity and entity_id == dossier.dossier_id:
            ident = dossier.identity
            corpus = " ".join(
                p for p in (ident.full_name, ident.professional_headline, ident.primary_summary) if p
            )
            return ident, ident.traceability, corpus

        if entity_type == "experience":
            exp = indexes["experience"].get(entity_id)
            if exp is None:
                return None, None, ""
            corpus = " ".join(
                [
                    exp.company,
                    exp.position,
                    exp.start_date,
                    exp.end_date or "Presente",
                    *exp.responsibilities,
                    *exp.technologies_used,
                ]
            )
            return exp, exp.traceability, corpus

        if entity_type == "achievement":
            pair = indexes["achievement"].get(entity_id)
            if pair is None:
                return None, None, ""
            _, ach = pair
            corpus = " ".join(
                p
                for p in (
                    ach.description,
                    ach.context,
                    ach.quantifiable_result,
                    ach.kpi_metric,
                    *ach.technologies,
                )
                if p
            )
            return ach, ach.traceability, corpus

        if entity_type == "skill":
            sk = indexes["skill"].get(entity_id)
            if sk is None:
                return None, None, ""
            corpus = f"{sk.name} {sk.category or ''} {sk.years_of_experience or ''}"
            return sk, sk.traceability, corpus

        if entity_type == "education":
            edu = indexes["education"].get(entity_id)
            if edu is None:
                return None, None, ""
            corpus = f"{edu.degree} {edu.institution} {edu.field_of_study or ''} {edu.start_date or ''} {edu.end_date or ''}"
            return edu, edu.traceability, corpus

        if entity_type == "certification":
            cert = indexes["certification"].get(entity_id)
            if cert is None:
                return None, None, ""
            corpus = f"{cert.name} {cert.issuing_organization} {cert.issue_date or ''} {cert.credential_id or ''}"
            return cert, cert.traceability, corpus

        if entity_type == "project":
            prj = indexes["project"].get(entity_id)
            if prj is None:
                return None, None, ""
            corpus = " ".join(
                p for p in (prj.name, prj.description, prj.role, prj.results, *prj.technologies) if p
            )
            return prj, prj.traceability, corpus

        return None, None, ""
