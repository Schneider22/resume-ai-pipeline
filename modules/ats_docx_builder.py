"""Generador documental DOCX compatible con sistemas ATS (Incremento 5).

Construye un documento Word (.docx) estrictamente monocolumna con estilos
semánticos estándar a partir de una TailoredResumeProposal, ejecutando
auditoría factual previa con FactChecker y verificación de lectura mediante
TextExtractor antes de autorizar la entrega del archivo final.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import logging
import os
from pathlib import Path
import re
from typing import Any, List, Optional, Set, Union
import uuid

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from pydantic import BaseModel, ConfigDict, Field

from config import Settings
from modules.extractor import TextExtractor
from modules.fact_checker import FactCheckReport, FactChecker
from modules.matching_retriever import strip_accents
from modules.models.dossier import MasterDossier
from modules.resume_tailor import TailoredExperienceItem, TailoredResumeProposal


class UnsupportedClaimsError(ValueError):
    """Se lanza cuando la auditoría factual bloquea la entrega del DOCX por datos no respaldados."""

    def __init__(self, message: str, audit_report: FactCheckReport) -> None:
        super().__init__(message)
        self.audit_report = audit_report


class DocxDeliveryStatus(str, Enum):
    """Estado de aptitud de entrega tras verificación factual y de lectura ATS."""

    APPROVED = "APROBADO_PARA_ENTREGA"
    APPROVED_WITH_PENDING = "APROBADO_CON_PENDIENTES"
    BLOCKED_UNFIT = "BLOQUEADO_NO_APTO"
    UNFIT_WARNING = "NO_APTO_CON_ADVERTENCIA"


class DocxBuildResult(BaseModel):
    """Resultado estructurado, auditable y trazable de la generación DOCX."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    build_id: str = Field(default_factory=lambda: f"docx_{uuid.uuid4().hex[:10]}")
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    proposal_id: str
    dossier_id: str
    dossier_version: str
    delivery_status: DocxDeliveryStatus
    is_deliverable: bool
    output_path: Optional[Path] = None
    filename: Optional[str] = None
    content_sha256: Optional[str] = None
    fact_check_report: FactCheckReport
    sections_rendered: List[str] = Field(default_factory=list)
    extracted_text_preview: Optional[str] = None
    unresolved_gaps_count: int = Field(default=0, ge=0)
    warnings: List[str] = Field(default_factory=list)


_WINDOWS_RESERVED_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}
_NUMBER_REGEX = re.compile(r"\d+(?:\.\d+)?%?")


def sanitize_filename_component(value: str, fallback: str = "resume") -> str:
    """Normaliza componentes de nombre de archivo evitando caracteres inseguros o rutas."""
    cleaned = strip_accents(value or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned or cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        return fallback
    return cleaned[:48].rstrip("_") or fallback


def build_safe_docx_filename(
    proposal: TailoredResumeProposal,
    custom_filename: Optional[str] = None,
) -> str:
    """Construye un nombre de archivo .docx seguro a partir de custom_filename o la propuesta."""
    if custom_filename is not None:
        raw = custom_filename.strip()
        if not raw:
            raise ValueError("custom_filename no puede ser una cadena vacía.")
        if any(sep in raw for sep in ("/", "\\", "\x00")) or ".." in raw:
            raise ValueError(f"Nombre de archivo inseguro detectado: '{custom_filename}'.")
        stem = Path(raw).stem
        safe_stem = sanitize_filename_component(stem, fallback="resume")
        return f"{safe_stem}.docx"

    candidate_part = (
        sanitize_filename_component(proposal.identity.full_name, fallback="candidate")
        if proposal.identity and proposal.identity.full_name
        else sanitize_filename_component(proposal.dossier_id, fallback="candidate")
    )
    job_part = sanitize_filename_component(proposal.target_job_identifier, fallback="role")
    return f"cv_{candidate_part}_{job_part}.docx"


class AtsDocxBuilder:
    """Constructor de hojas de vida DOCX compatibles con ATS y auditadas por FactChecker."""

    FONT_NAME = "Calibri"

    def __init__(
        self,
        output_dir: Optional[Union[str, Path]] = None,
        *,
        settings: Optional[Settings] = None,
        fact_checker: Optional[FactChecker] = None,
        text_extractor: Optional[TextExtractor] = None,
    ) -> None:
        if output_dir is not None:
            self.output_dir = Path(output_dir)
        elif settings is not None:
            self.output_dir = settings.output_dir
        else:
            self.output_dir = Path("output")

        self.fact_checker = fact_checker or FactChecker()
        self.text_extractor = text_extractor or TextExtractor()
        self.logger = logging.getLogger("ResumeAI")

    def build(
        self,
        proposal: TailoredResumeProposal,
        dossier: MasterDossier,
        *,
        output_dir: Optional[Union[str, Path]] = None,
        filename: Optional[str] = None,
        block_on_unsupported: bool = True,
        raise_on_block: bool = True,
        require_all_verified: bool = False,
        save_audit_report: bool = False,
    ) -> DocxBuildResult:
        """Audita la propuesta y genera un DOCX ATS monocolumna en el directorio configurado."""
        if not isinstance(proposal, TailoredResumeProposal):
            raise ValueError("Se requiere una instancia válida de TailoredResumeProposal.")
        if not isinstance(dossier, MasterDossier):
            raise ValueError("Se requiere una instancia válida de MasterDossier.")
        if proposal.dossier_id != dossier.dossier_id:
            raise ValueError(
                f"El dossier_id de la propuesta ('{proposal.dossier_id}') no coincide "
                f"con el expediente ('{dossier.dossier_id}')."
            )

        current_dossier_hash = hashlib.sha256(dossier.model_dump_json().encode("utf-8")).hexdigest()
        if proposal.dossier_content_hash != current_dossier_hash:
            raise ValueError(
                "El hash del MasterDossier cambió respecto al snapshot utilizado al generar la propuesta."
            )

        # 1. Auditoría factual obligatoria sobre la propuesta estructurada antes de entregar
        audit_report = self.fact_checker.audit(proposal, dossier)
        warnings = self._collect_warnings(proposal, audit_report)

        blocked_by_unsupported = not audit_report.is_factually_clean
        blocked_by_pending = require_all_verified and audit_report.pending_count > 0

        if (blocked_by_unsupported or blocked_by_pending) and block_on_unsupported:
            reason = (
                f"Entrega bloqueada por FactChecker: {audit_report.unsupported_count} afirmación(es) "
                f"no respaldada(s), {len(audit_report.alterations_detected)} alteración(es), "
                f"{audit_report.pending_count} pendiente(s)."
            )
            self.logger.warning(reason)
            if raise_on_block:
                raise UnsupportedClaimsError(reason, audit_report=audit_report)
            return DocxBuildResult(
                proposal_id=proposal.proposal_id,
                dossier_id=dossier.dossier_id,
                dossier_version=dossier.version,
                delivery_status=DocxDeliveryStatus.BLOCKED_UNFIT,
                is_deliverable=False,
                output_path=None,
                filename=None,
                content_sha256=None,
                fact_check_report=audit_report,
                sections_rendered=[],
                unresolved_gaps_count=len(proposal.unresolved_gaps),
                warnings=[reason, *warnings],
            )

        target_dir = Path(output_dir) if output_dir is not None else self.output_dir
        safe_name = build_safe_docx_filename(proposal, custom_filename=filename)
        final_path = target_dir / safe_name
        target_dir.mkdir(parents=True, exist_ok=True)

        # 2. Construir documento en temporal dentro del directorio destino y verificar lectura + consistencia
        temp_path = target_dir / f".tmp_{uuid.uuid4().hex[:8]}_{safe_name}"
        try:
            doc, sections_rendered = self._render_ats_document(proposal)
            doc.save(str(temp_path))

            extracted_text = self.text_extractor.extract(temp_path)
            self._verify_ats_and_proposal_consistency(
                doc=doc,
                extracted_text=extracted_text,
                proposal=proposal,
            )

            docx_bytes = temp_path.read_bytes()
            file_hash = hashlib.sha256(docx_bytes).hexdigest()
            os.replace(temp_path, final_path)
        except Exception:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass
            raise

        if save_audit_report:
            audit_path = final_path.with_name(f"{final_path.stem}_fact_audit.json")
            audit_report.save_json(audit_path)

        if blocked_by_unsupported or blocked_by_pending:
            delivery_status = DocxDeliveryStatus.UNFIT_WARNING
            is_deliverable = False
            warnings.insert(
                0,
                "ADVERTENCIA: Documento marcado como NO APTO por contener afirmaciones no respaldadas o pendientes bloqueadas.",
            )
        elif audit_report.pending_count > 0:
            delivery_status = DocxDeliveryStatus.APPROVED_WITH_PENDING
            is_deliverable = True
        else:
            delivery_status = DocxDeliveryStatus.APPROVED
            is_deliverable = True

        return DocxBuildResult(
            proposal_id=proposal.proposal_id,
            dossier_id=dossier.dossier_id,
            dossier_version=dossier.version,
            delivery_status=delivery_status,
            is_deliverable=is_deliverable,
            output_path=final_path,
            filename=safe_name,
            content_sha256=file_hash,
            fact_check_report=audit_report,
            sections_rendered=sections_rendered,
            extracted_text_preview=extracted_text[:600],
            unresolved_gaps_count=len(proposal.unresolved_gaps),
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Construcción ATS monocolumna en python-docx
    # ------------------------------------------------------------------

    def _render_ats_document(self, proposal: TailoredResumeProposal) -> tuple[Document, List[str]]:
        doc = Document()
        self._configure_ats_page_and_styles(doc)
        sections_rendered: List[str] = []

        self._add_header_section(doc, proposal)
        sections_rendered.append("HEADER")

        if proposal.professional_summary and proposal.professional_summary.strip():
            self._add_section_heading(doc, "RESUMEN PROFESIONAL")
            p = doc.add_paragraph(proposal.professional_summary.strip(), style="Normal")
            p.paragraph_format.space_after = Pt(6)
            sections_rendered.append("RESUMEN PROFESIONAL")

        if proposal.experiences:
            self._add_section_heading(doc, "EXPERIENCIA LABORAL")
            for exp in proposal.experiences:
                self._add_experience_block(doc, exp)
            sections_rendered.append("EXPERIENCIA LABORAL")

        if proposal.skills:
            self._add_section_heading(doc, "HABILIDADES CLAVE")
            skill_labels = [s.ats_display_name for s in proposal.skills]
            p = doc.add_paragraph(" | ".join(skill_labels), style="Normal")
            p.paragraph_format.space_after = Pt(6)
            sections_rendered.append("HABILIDADES CLAVE")

        if proposal.education:
            self._add_section_heading(doc, "EDUCACIÓN")
            for edu in proposal.education:
                period = self._format_date_range(edu.start_date, edu.end_date, is_current=not edu.is_completed)
                field_part = f" — {edu.field_of_study}" if edu.field_of_study else ""
                status_note = "" if edu.is_completed else " (En curso)"
                title_p = doc.add_paragraph(f"{edu.degree}{field_part}{status_note}", style="Heading 2")
                title_p.paragraph_format.space_after = Pt(2)
                sub_line = f"{edu.institution} | {period}" if period else edu.institution
                sub_p = doc.add_paragraph(sub_line, style="Normal")
                sub_p.paragraph_format.space_after = Pt(4)
            sections_rendered.append("EDUCACIÓN")

        if proposal.certifications:
            self._add_section_heading(doc, "CERTIFICACIONES")
            for cert in proposal.certifications:
                date_part = f" | Expedida: {cert.issue_date}" if cert.issue_date else ""
                exp_part = (
                    " | Sin vencimiento"
                    if cert.does_not_expire
                    else (f" | Vence: {cert.expiration_date}" if cert.expiration_date else "")
                )
                cred_part = f" | ID: {cert.credential_id}" if cert.credential_id else ""
                doc.add_paragraph(
                    f"{cert.name} — {cert.issuing_organization}{date_part}{exp_part}{cred_part}",
                    style="List Bullet",
                )
            sections_rendered.append("CERTIFICACIONES")

        if proposal.projects:
            self._add_section_heading(doc, "PROYECTOS DESTACADOS")
            for prj in proposal.projects:
                role_part = f" ({prj.role})" if prj.role else ""
                p_title = doc.add_paragraph(f"{prj.name}{role_part}", style="Heading 2")
                p_title.paragraph_format.space_after = Pt(2)
                doc.add_paragraph(prj.description.strip(), style="Normal")
                if prj.results:
                    doc.add_paragraph(f"Resultados: {prj.results.strip()}", style="List Bullet")
                if prj.technologies:
                    doc.add_paragraph(f"Tecnologías: {', '.join(prj.technologies)}", style="Normal")
            sections_rendered.append("PROYECTOS DESTACADOS")

        return doc, sections_rendered

    def _configure_ats_page_and_styles(self, doc: Document) -> None:
        for section in doc.sections:
            section.top_margin = Inches(0.75)
            section.bottom_margin = Inches(0.75)
            section.left_margin = Inches(0.75)
            section.right_margin = Inches(0.75)

        normal = doc.styles["Normal"]
        normal.font.name = self.FONT_NAME
        normal.font.size = Pt(10.5)
        normal.font.color.rgb = RGBColor(0x22, 0x22, 0x22)

        title = doc.styles["Title"]
        title.font.name = self.FONT_NAME
        title.font.size = Pt(18)
        title.font.bold = True
        title.font.color.rgb = RGBColor(0x11, 0x2A, 0x46)

        h1 = doc.styles["Heading 1"]
        h1.font.name = self.FONT_NAME
        h1.font.size = Pt(12)
        h1.font.bold = True
        h1.font.color.rgb = RGBColor(0x11, 0x2A, 0x46)

        h2 = doc.styles["Heading 2"]
        h2.font.name = self.FONT_NAME
        h2.font.size = Pt(10.5)
        h2.font.bold = True
        h2.font.color.rgb = RGBColor(0x1F, 0x3B, 0x5C)

    def _add_header_section(self, doc: Document, proposal: TailoredResumeProposal) -> None:
        ident = proposal.identity
        full_name = ident.full_name.strip() if ident and ident.full_name else proposal.headline
        title_p = doc.add_paragraph(full_name, style="Title")
        title_p.paragraph_format.space_after = Pt(2)

        if proposal.headline and proposal.headline.strip() != full_name:
            head_p = doc.add_paragraph(proposal.headline.strip(), style="Normal")
            if head_p.runs:
                head_p.runs[0].bold = True
            head_p.paragraph_format.space_after = Pt(2)

        if ident:
            contact_parts = [
                part.strip()
                for part in (
                    ident.email,
                    ident.phone,
                    ident.location,
                    ident.linkedin,
                    ident.github,
                    ident.portfolio,
                )
                if part and part.strip()
            ]
            if contact_parts:
                contact_p = doc.add_paragraph(" | ".join(contact_parts), style="Normal")
                contact_p.paragraph_format.space_after = Pt(8)

    def _add_section_heading(self, doc: Document, title: str) -> None:
        h = doc.add_paragraph(title, style="Heading 1")
        h.paragraph_format.space_before = Pt(8)
        h.paragraph_format.space_after = Pt(3)
        h.paragraph_format.keep_with_next = True

    def _add_experience_block(self, doc: Document, exp: TailoredExperienceItem) -> None:
        h2 = doc.add_paragraph(f"{exp.position} — {exp.company}", style="Heading 2")
        h2.paragraph_format.space_after = Pt(1)
        h2.paragraph_format.keep_with_next = True

        period = self._format_date_range(exp.start_date, exp.end_date, is_current=exp.is_current)
        meta_parts = [period] if period else []
        if exp.location:
            meta_parts.append(exp.location)
        meta_p = doc.add_paragraph(" | ".join(meta_parts), style="Normal")
        if meta_p.runs:
            meta_p.runs[0].italic = True
        meta_p.paragraph_format.space_after = Pt(2)

        for resp in exp.responsibilities:
            doc.add_paragraph(resp.text, style="List Bullet")

        for ach in exp.achievements:
            doc.add_paragraph(ach.text, style="List Bullet")

        if exp.technologies_used:
            tech_p = doc.add_paragraph(
                f"Tecnologías: {', '.join(exp.technologies_used)}",
                style="Normal",
            )
            tech_p.paragraph_format.space_after = Pt(5)

    def _format_date_range(
        self,
        start_date: Optional[str],
        end_date: Optional[str],
        *,
        is_current: bool = False,
    ) -> str:
        start = (start_date or "").strip()
        end = (end_date or "").strip()
        if start and (end or is_current):
            return f"{start} - {end or 'Present'}"
        return start or end

    # ------------------------------------------------------------------
    # Verificación estructural ATS y consistencia frente a la propuesta
    # ------------------------------------------------------------------

    def _verify_ats_and_proposal_consistency(
        self,
        *,
        doc: Document,
        extracted_text: str,
        proposal: TailoredResumeProposal,
    ) -> None:
        if not extracted_text or not extracted_text.strip():
            raise ValueError("El DOCX generado no produjo texto legible al re-extraerse.")

        # Prohibición estricta de tablas, gráficos embebidos o cuadros de texto en XML
        if len(doc.tables) > 0:
            raise ValueError("Violación ATS: el DOCX contiene tablas no permitidas.")
        if len(doc.inline_shapes) > 0:
            raise ValueError("Violación ATS: el DOCX contiene gráficos/imágenes embebidas.")
        xml_str = doc.element.body.xml
        if "txbxContent" in xml_str:
            raise ValueError("Violación ATS: el DOCX contiene cuadros de texto flotantes.")

        folded_text = strip_accents(extracted_text).lower()

        # Verificar presencia fiel de anclas críticas de la propuesta dentro del texto extraído
        required_anchors: List[str] = []
        if proposal.identity:
            required_anchors.append(proposal.identity.full_name)
        for exp in proposal.experiences:
            required_anchors.extend([exp.company, exp.position, exp.start_date])
            if exp.end_date:
                required_anchors.append(exp.end_date)
        for cert in proposal.certifications:
            required_anchors.append(cert.name)
        for edu in proposal.education:
            required_anchors.append(edu.degree)
        for sk in proposal.skills:
            required_anchors.append(sk.ats_display_name)

        for anchor in required_anchors:
            norm_anchor = strip_accents(anchor).strip().lower()
            if norm_anchor and norm_anchor not in folded_text:
                raise ValueError(
                    f"Inconsistencia DOCX: el texto extraído omitió o alteró '{anchor}'."
                )

        # Verificar que el DOCX no introdujo cifras/números ajenos a la propuesta
        proposal_corpus = self._collect_proposal_corpus(proposal)
        docx_nums = set(_NUMBER_REGEX.findall(extracted_text))
        proposal_nums = set(_NUMBER_REGEX.findall(proposal_corpus))
        extra_nums = docx_nums - proposal_nums
        if extra_nums:
            raise ValueError(
                f"Inconsistencia DOCX: se detectaron valores numéricos ausentes en la propuesta: {sorted(extra_nums)}."
            )

    def _collect_proposal_corpus(self, proposal: TailoredResumeProposal) -> str:
        chunks: List[str] = [proposal.headline, proposal.professional_summary]
        if proposal.identity:
            chunks.extend(
                p
                for p in (
                    proposal.identity.full_name,
                    proposal.identity.email,
                    proposal.identity.phone,
                    proposal.identity.location,
                    proposal.identity.linkedin,
                    proposal.identity.github,
                    proposal.identity.portfolio,
                )
                if p
            )
        for exp in proposal.experiences:
            chunks.extend([exp.company, exp.position, exp.start_date, exp.end_date or "", exp.location or ""])
            chunks.extend(exp.technologies_used)
            chunks.extend(r.text for r in exp.responsibilities)
            chunks.extend(a.text for a in exp.achievements)
        for sk in proposal.skills:
            chunks.append(sk.ats_display_name)
        for edu in proposal.education:
            chunks.extend([edu.degree, edu.institution, edu.field_of_study or "", edu.start_date or "", edu.end_date or ""])
        for cert in proposal.certifications:
            chunks.extend(
                [cert.name, cert.issuing_organization, cert.issue_date or "", cert.expiration_date or "", cert.credential_id or ""]
            )
        for prj in proposal.projects:
            chunks.extend([prj.name, prj.description, prj.role or "", prj.results or "", *prj.technologies])
        return " ".join(chunks)

    def _collect_warnings(
        self,
        proposal: TailoredResumeProposal,
        audit_report: FactCheckReport,
    ) -> List[str]:
        warnings = list(proposal.limitations)
        if audit_report.pending_count > 0:
            warnings.append(
                f"Auditoría factual: {audit_report.pending_count} afirmación(es) permanecen como 'pendiente_de_confirmacion'."
            )
        if proposal.unresolved_gaps:
            warnings.append(
                f"Brechas abiertas frente a la vacante: {len(proposal.unresolved_gaps)} (no ocultadas ni inventadas)."
            )
        return warnings
