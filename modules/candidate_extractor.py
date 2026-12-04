"""Extractor determinístico de hechos profesionales candidatos a partir de texto documental.

Convierte texto extraído (DOCX, PDF o TXT) en candidatos estructurados asociados a
evidencias documentales, asignando obligatoriamente el estado inicial 'pending_confirmation'.
Descarta advertencias de OCR y no realiza llamadas a modelos de lenguaje externos.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional
import uuid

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
from modules.models.traceability import DocumentSource, Evidence, VerificationState


class CandidateExtractor:
    """Extrae hechos candidatos de forma determinística asignando evidencias y estado pendiente."""

    def __init__(self) -> None:
        self.logger = logging.getLogger("ResumeAI")

    def clean_text(self, text: str) -> str:
        """Elimina advertencias técnicas de OCR o marcadores sintéticos para evitar falsos hechos."""
        clean_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            # Descartar advertencias generadas por fallback OCR
            if stripped.startswith("[WARNING:") or "requires OCR but Tesseract is not available" in stripped:
                continue
            clean_lines.append(line)
        return "\n".join(clean_lines)

    def extract_candidates(self, text: str, source: DocumentSource) -> Dict[str, Any]:
        """Procesa el texto y genera entidades candidatas con trazabilidad documental obligatoria."""
        sanitized = self.clean_text(text)
        candidates: Dict[str, Any] = {
            "identity": None,
            "experiences": [],
            "education": [],
            "certifications": [],
            "skills": [],
            "projects": [],
        }

        # 1. Extracción de Identidad Profesional
        candidates["identity"] = self._extract_identity(sanitized, source)

        # 2. Extracción de Secciones
        sections = self._split_sections(sanitized)

        # 3. Extracción de Experiencias Laborales
        exp_text = sections.get("experience", "")
        if exp_text:
            candidates["experiences"] = self._extract_experiences(exp_text, source)

        # Si no hubo sección de experiencia pero el texto contiene tablas pipe-delimited
        if not candidates["experiences"]:
            candidates["experiences"] = self._extract_experiences_from_tables(sanitized, source)

        # 4. Extracción de Educación
        edu_text = sections.get("education", "")
        if edu_text:
            candidates["education"] = self._extract_education(edu_text, source)

        # 5. Extracción de Certificaciones
        cert_text = sections.get("certifications", "")
        if cert_text:
            candidates["certifications"] = self._extract_certifications(cert_text, source)

        # 6. Extracción de Habilidades
        skills_text = sections.get("skills", "")
        if skills_text:
            candidates["skills"] = self._extract_skills(skills_text, source)

        # 7. Extracción de Proyectos
        proj_text = sections.get("projects", "")
        if proj_text:
            candidates["projects"] = self._extract_projects(proj_text, source)

        return candidates

    def add_candidates_to_dossier(self, dossier: MasterDossier, candidates: Dict[str, Any]) -> None:
        """Incorpora de manera segura los candidatos extraídos al MasterDossier asegurando unicidad de IDs."""
        if candidates.get("identity") and dossier.identity is None:
            dossier.set_identity(candidates["identity"])

        existing_exp_ids = {e.experience_id for e in dossier.experiences}
        for exp in candidates.get("experiences", []):
            if exp.experience_id in existing_exp_ids:
                exp.experience_id = f"exp_{uuid.uuid4().hex[:8]}"
            dossier.add_experience(exp)
            existing_exp_ids.add(exp.experience_id)

        existing_edu_ids = {e.education_id for e in dossier.education}
        for edu in candidates.get("education", []):
            if edu.education_id in existing_edu_ids:
                edu.education_id = f"edu_{uuid.uuid4().hex[:8]}"
            dossier.add_education(edu)
            existing_edu_ids.add(edu.education_id)

        existing_cert_ids = {c.certification_id for c in dossier.certifications}
        for cert in candidates.get("certifications", []):
            if cert.certification_id in existing_cert_ids:
                cert.certification_id = f"cert_{uuid.uuid4().hex[:8]}"
            dossier.add_certification(cert)
            existing_cert_ids.add(cert.certification_id)

        existing_skill_ids = {s.skill_id for s in dossier.skills}
        for sk in candidates.get("skills", []):
            if sk.skill_id in existing_skill_ids:
                sk.skill_id = f"sk_{uuid.uuid4().hex[:8]}"
            dossier.add_skill(sk)
            existing_skill_ids.add(sk.skill_id)

        existing_proj_ids = {p.project_id for p in dossier.projects}
        for prj in candidates.get("projects", []):
            if prj.project_id in existing_proj_ids:
                prj.project_id = f"prj_{uuid.uuid4().hex[:8]}"
            dossier.add_project(prj)
            existing_proj_ids.add(prj.project_id)

    # ========================================================================
    # Métodos Internos de Segmentación y Extracción
    # ========================================================================

    def _split_sections(self, text: str) -> Dict[str, str]:
        """Divide el documento en secciones funcionales."""
        section_headers = {
            r"(?i)^#*\s*(experiencia(\s+laboral)?|experience|work\s+history)": "experience",
            r"(?i)^#*\s*(educaci[oó]n|education|formaci[oó]n)": "education",
            r"(?i)^#*\s*(certificaciones|certifications|credenciales)": "certifications",
            r"(?i)^#*\s*(habilidades|skills|competencias|skills\s+and\s+tools)": "skills",
            r"(?i)^#*\s*(proyectos|projects)": "projects",
        }

        sections: Dict[str, List[str]] = {}
        current_section: Optional[str] = None

        for line in text.splitlines():
            line_stripped = line.strip()
            matched = False
            for pattern, name in section_headers.items():
                if re.match(pattern, line_stripped):
                    current_section = name
                    sections.setdefault(current_section, [])
                    matched = True
                    break

            if not matched and current_section:
                sections[current_section].append(line)

        return {k: "\n".join(v).strip() for k, v in sections.items()}

    def _extract_identity(self, text: str, source: DocumentSource) -> Optional[ProfessionalIdentity]:
        """Extrae el bloque superior de identidad y contacto."""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            return None

        # La primera línea representativa usualmente contiene el nombre
        first_line = lines[0]
        full_name = first_line.replace("#", "").strip()
        if len(full_name) > 60 or "\n" in full_name:
            full_name = "Candidato Extraído"

        headline = None
        email = None
        for ln in lines[1:6]:
            m_email = re.search(r"[\w\.-]+@[\w\.-]+\.\w+", ln)
            if m_email:
                email = m_email.group(0)
            elif not headline and len(ln) < 80 and not ln.startswith("#"):
                headline = ln

        ev = Evidence(
            document_id=source.document_id,
            excerpt=first_line[:200],
            extraction_method="rule_based",
        )
        ident = ProfessionalIdentity(
            full_name=full_name,
            professional_headline=headline,
            email=email,
        )
        ident.traceability.add_evidence(ev)
        ident.traceability.status = VerificationState.PENDING_CONFIRMATION
        return ident

    def _extract_experiences(self, text: str, source: DocumentSource) -> List[WorkExperience]:
        """Extrae experiencias estructuradas por bloques o clave-valor."""
        experiences: List[WorkExperience] = []
        blocks = re.split(r"\n\s*\n", text)

        for idx, block in enumerate(blocks):
            b_lines = [l.strip() for l in block.splitlines() if l.strip()]
            if not b_lines:
                continue

            company = None
            position = None
            start_date = "2020"
            end_date = None
            responsibilities = []
            achievements = []

            for line in b_lines:
                m_co = re.match(r"(?i)^(company|empresa):\s*(.+)", line)
                if m_co:
                    company = m_co.group(2).strip()

                m_pos = re.match(r"(?i)^(position|cargo|puesto|rol):\s*(.+)", line)
                if m_pos:
                    position = m_pos.group(2).strip()

                m_dates = re.match(r"(?i)^(period|fechas?|periodo):\s*([\d\.\-\/]+)\s*(-|a|to)\s*([\w\.\-\/]+)", line)
                if m_dates:
                    start_date = m_dates.group(2).strip()
                    end_date = m_dates.group(4).strip()

                m_ach = re.match(r"(?i)^(achievement|logro):\s*(.+)", line)
                if m_ach:
                    ach_text = m_ach.group(2).strip()
                    ach_ev = Evidence(document_id=source.document_id, excerpt=line[:200], extraction_method="rule_based")
                    ach = Achievement(
                        achievement_id=f"ach_{idx+1}_{len(achievements)+1}",
                        description=ach_text,
                    )
                    ach.traceability.add_evidence(ach_ev)
                    ach.traceability.status = VerificationState.PENDING_CONFIRMATION
                    achievements.append(ach)

                if line.startswith("-") or line.startswith("*"):
                    responsibilities.append(line.lstrip("-* ").strip())

            # Si encontramos líneas de cabecera tipo "Position at Company"
            if not company and not position and b_lines:
                m_at = re.match(r"(.+?)\s+(?:at|en)\s+(.+)", b_lines[0], re.IGNORECASE)
                if m_at:
                    position = m_at.group(1).strip()
                    company = m_at.group(2).strip()

            if company and position:
                ev = Evidence(document_id=source.document_id, excerpt=b_lines[0][:200], extraction_method="rule_based")
                exp = WorkExperience(
                    experience_id=f"exp_{idx+1}",
                    company=company,
                    position=position,
                    start_date=start_date,
                    end_date=end_date,
                    responsibilities=responsibilities,
                    achievements=achievements,
                )
                exp.traceability.add_evidence(ev)
                exp.traceability.status = VerificationState.PENDING_CONFIRMATION
                experiences.append(exp)

        return experiences

    def _extract_experiences_from_tables(self, text: str, source: DocumentSource) -> List[WorkExperience]:
        """Extrae experiencias estructuradas de tablas DOCX separadas por pipes."""
        experiences: List[WorkExperience] = []
        rows = [r.strip() for r in text.splitlines() if "|" in r]

        for idx, row in enumerate(rows):
            parts = [p.strip() for p in row.split("|")]
            if len(parts) >= 3:
                pos, co, dates = parts[0], parts[1], parts[2]
                # Descartar fila de encabezados si dice Cargo/Company
                if "cargo" in pos.lower() or "position" in pos.lower():
                    continue

                d_parts = re.split(r"\s*(-|a|to)\s*", dates)
                s_date = d_parts[0].strip() if d_parts else "2020"
                e_date = d_parts[-1].strip() if len(d_parts) > 1 else None

                details = [parts[3]] if len(parts) > 3 else []
                ev = Evidence(document_id=source.document_id, excerpt=row[:200], extraction_method="rule_based")
                exp = WorkExperience(
                    experience_id=f"exp_tbl_{idx+1}",
                    company=co,
                    position=pos,
                    start_date=s_date,
                    end_date=e_date,
                    responsibilities=details,
                )
                exp.traceability.add_evidence(ev)
                exp.traceability.status = VerificationState.PENDING_CONFIRMATION
                experiences.append(exp)

        return experiences

    def _extract_education(self, text: str, source: DocumentSource) -> List[Education]:
        """Extrae registros educativos."""
        education: List[Education] = []
        blocks = re.split(r"\n\s*\n", text)

        for idx, block in enumerate(blocks):
            b_lines = [l.strip() for l in block.splitlines() if l.strip()]
            inst, degree = None, None
            s_date, e_date = None, None

            for line in b_lines:
                m_inst = re.match(r"(?i)^(institution|universidad|instituto):\s*(.+)", line)
                if m_inst:
                    inst = m_inst.group(2).strip()
                m_deg = re.match(r"(?i)^(degree|t[ií]tulo|carrera):\s*(.+)", line)
                if m_deg:
                    degree = m_deg.group(2).strip()
                m_dates = re.match(r"(?i)^(period|fechas?|a[ñn]o):\s*([\d\.\-\/]+)\s*(-|a|to)?\s*([\w\.\-\/]*)", line)
                if m_dates:
                    s_date = m_dates.group(2).strip()
                    e_date = m_dates.group(4).strip() if m_dates.group(4) else None

            if inst and degree:
                ev = Evidence(document_id=source.document_id, excerpt=b_lines[0][:200], extraction_method="rule_based")
                edu = Education(
                    education_id=f"edu_{idx+1}",
                    institution=inst,
                    degree=degree,
                    start_date=s_date,
                    end_date=e_date,
                )
                edu.traceability.add_evidence(ev)
                edu.traceability.status = VerificationState.PENDING_CONFIRMATION
                education.append(edu)

        return education

    def _extract_certifications(self, text: str, source: DocumentSource) -> List[Certification]:
        """Extrae certificaciones profesionales."""
        certifications: List[Certification] = []
        blocks = re.split(r"\n\s*\n", text)

        for idx, block in enumerate(blocks):
            b_lines = [l.strip() for l in block.splitlines() if l.strip()]
            name, org, date_val = None, None, None

            for line in b_lines:
                m_name = re.match(r"(?i)^(name|certificaci[oó]n|t[ií]tulo):\s*(.+)", line)
                if m_name:
                    name = m_name.group(2).strip()
                m_org = re.match(r"(?i)^(organization|entidad|emisor):\s*(.+)", line)
                if m_org:
                    org = m_org.group(2).strip()
                m_date = re.match(r"(?i)^(date|fecha):\s*([\w\.\-\/]+)", line)
                if m_date:
                    date_val = m_date.group(2).strip()

            if name:
                ev = Evidence(document_id=source.document_id, excerpt=b_lines[0][:200], extraction_method="rule_based")
                cert = Certification(
                    certification_id=f"cert_{idx+1}",
                    name=name,
                    issuing_organization=org or "Entidad Emisora",
                    issue_date=date_val,
                )
                cert.traceability.add_evidence(ev)
                cert.traceability.status = VerificationState.PENDING_CONFIRMATION
                certifications.append(cert)

        return certifications

    def _extract_skills(self, text: str, source: DocumentSource) -> List[Skill]:
        """Extrae inventario de habilidades técnicas y blandas."""
        skills: List[Skill] = []
        lines = [l.strip() for l in text.splitlines() if l.strip()]

        for idx, line in enumerate(lines):
            skill_name = line.lstrip("-*• ").strip()
            if not skill_name or len(skill_name) > 50:
                continue

            ev = Evidence(document_id=source.document_id, excerpt=line[:200], extraction_method="rule_based")
            sk = Skill(
                skill_id=f"sk_{idx+1}",
                name=skill_name,
            )
            sk.traceability.add_evidence(ev)
            sk.traceability.status = VerificationState.PENDING_CONFIRMATION
            skills.append(sk)

        return skills

    def _extract_projects(self, text: str, source: DocumentSource) -> List[Project]:
        """Extrae proyectos destacados."""
        projects: List[Project] = []
        blocks = re.split(r"\n\s*\n", text)

        for idx, block in enumerate(blocks):
            b_lines = [l.strip() for l in block.splitlines() if l.strip()]
            name, desc = None, None

            for line in b_lines:
                m_name = re.match(r"(?i)^(project|proyecto):\s*(.+)", line)
                if m_name:
                    name = m_name.group(2).strip()
                m_desc = re.match(r"(?i)^(description|descripci[oó]n):\s*(.+)", line)
                if m_desc:
                    desc = m_desc.group(2).strip()

            if name:
                ev = Evidence(document_id=source.document_id, excerpt=b_lines[0][:200], extraction_method="rule_based")
                prj = Project(
                    project_id=f"prj_{idx+1}",
                    name=name,
                    description=desc or f"Proyecto {name}",
                )
                prj.traceability.add_evidence(ev)
                prj.traceability.status = VerificationState.PENDING_CONFIRMATION
                projects.append(prj)

        return projects
