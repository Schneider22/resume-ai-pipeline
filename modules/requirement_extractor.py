"""Extractor estructurado de requisitos laborales a partir de la salida de JobParser."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Union

from modules.models.matching import (
    JobRequirement,
    RequirementCategory,
    RequirementPriority,
)


class RequirementExtractor:
    """Extrae, clasifica y descompone los requisitos de una oferta laboral validada en objetos JobRequirement."""

    YEARS_REGEX = re.compile(
        r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|años?|yrs?|anios?)\b",
        re.IGNORECASE,
    )

    PREFERRED_INDICATORS = (
        "(preferred)",
        "(deseable)",
        "preferred",
        "deseable",
        "nice to have",
        "plus",
        "optional",
        "opcional",
    )

    def __init__(self) -> None:
        self.logger = logging.getLogger("ResumeAI")

    def _extract_years(self, text: str) -> Optional[float]:
        """Extrae el número mínimo de años de experiencia a partir del texto si está presente."""
        match = self.YEARS_REGEX.search(text)
        if match:
            try:
                return float(match.group(1))
            except (ValueError, TypeError):
                return None
        return None

    def _is_preferred(self, text: str) -> bool:
        """Determina si el texto de un requisito contiene indicadores explícitos de ser deseable/opcional."""
        lower = text.lower()
        return any(indicator in lower for indicator in self.PREFERRED_INDICATORS)

    def extract(self, job_input: Union[Dict[str, Any], Path, str]) -> List[JobRequirement]:
        """Procesa una oferta laboral y genera la lista atómica de requisitos estructurados.

        Parameters
        ----------
        job_input : Dict[str, Any] | Path | str
            Diccionario estructurado conforme a job_schema.json o ruta al archivo JSON.

        Returns
        -------
        List[JobRequirement]
            Lista de requisitos laborales tipificados con identificador único y prioridad.

        Raises
        ------
        ValueError
            Si la entrada no es un diccionario válido, está vacía o carece de estructura.
        FileNotFoundError
            Si se proporciona una ruta a un archivo que no existe en disco.
        """
        data: Dict[str, Any]

        if isinstance(job_input, (Path, str)):
            path = Path(job_input)
            if not path.is_file():
                raise FileNotFoundError(f"El archivo de oferta laboral no existe: '{path.resolve()}'")
            try:
                raw_text = path.read_text(encoding="utf-8")
                data = json.loads(raw_text)
            except json.JSONDecodeError as jde:
                raise ValueError(f"El archivo '{path.name}' contiene JSON inválido: {jde}") from jde
        elif isinstance(job_input, dict):
            data = job_input
        else:
            raise ValueError(
                f"Tipo de entrada no soportado: {type(job_input)}. Se requiere dict, Path o str."
            )

        if not data:
            raise ValueError("El contenido de la oferta laboral no puede estar vacío.")

        requirements: List[JobRequirement] = []
        counters: Dict[str, int] = {}

        def next_id(prefix: str) -> str:
            counters[prefix] = counters.get(prefix, 0) + 1
            return f"req_{prefix}_{counters[prefix]:02d}"

        # 1. Required Skills (Habilidades Técnicas Obligatorias)
        for item in data.get("required_skills", []):
            text = str(item).strip()
            if text:
                years = self._extract_years(text)
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("skill"),
                        raw_text=text,
                        category=RequirementCategory.TECHNICAL_SKILL,
                        priority=RequirementPriority.MANDATORY,
                        min_years_experience=years,
                    )
                )

        # 2. Required Tools & Frameworks (Herramientas y Frameworks Obligatorios)
        for item in data.get("required_tools", []):
            text = str(item).strip()
            if text:
                years = self._extract_years(text)
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("tool"),
                        raw_text=text,
                        category=RequirementCategory.TOOL_OR_FRAMEWORK,
                        priority=RequirementPriority.MANDATORY,
                        min_years_experience=years,
                    )
                )

        # 3. Preferred Skills (Habilidades Técnicas Deseables)
        for item in data.get("preferred_skills", []):
            text = str(item).strip()
            if text:
                years = self._extract_years(text)
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("pref_skill"),
                        raw_text=text,
                        category=RequirementCategory.TECHNICAL_SKILL,
                        priority=RequirementPriority.PREFERRED,
                        min_years_experience=years,
                    )
                )

        # 4. Education (Formación Académica)
        for item in data.get("education", []):
            text = str(item).strip()
            if text:
                priority = RequirementPriority.PREFERRED if self._is_preferred(text) else RequirementPriority.MANDATORY
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("edu"),
                        raw_text=text,
                        category=RequirementCategory.EDUCATION_DEGREE,
                        priority=priority,
                    )
                )

        # 5. Certifications (Certificaciones)
        for item in data.get("certifications", []):
            text = str(item).strip()
            if text:
                priority = RequirementPriority.PREFERRED if self._is_preferred(text) else RequirementPriority.MANDATORY
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("cert"),
                        raw_text=text,
                        category=RequirementCategory.CERTIFICATION,
                        priority=priority,
                    )
                )

        # 6. Languages (Idiomas)
        for item in data.get("languages", []):
            text = str(item).strip()
            if text:
                priority = RequirementPriority.PREFERRED if self._is_preferred(text) else RequirementPriority.MANDATORY
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("lang"),
                        raw_text=text,
                        category=RequirementCategory.LANGUAGE,
                        priority=priority,
                    )
                )

        # 7. Soft Skills (Habilidades Blandas)
        for item in data.get("soft_skills", []):
            text = str(item).strip()
            if text:
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("soft"),
                        raw_text=text,
                        category=RequirementCategory.SOFT_SKILL,
                        priority=RequirementPriority.PREFERRED,
                    )
                )

        # 8. Responsibilities (Responsabilidades del Cargo)
        for item in data.get("responsibilities", []):
            text = str(item).strip()
            if text:
                requirements.append(
                    JobRequirement(
                        requirement_id=next_id("resp"),
                        raw_text=text,
                        category=RequirementCategory.ROLE_RESPONSIBILITY,
                        priority=RequirementPriority.MANDATORY,
                    )
                )

        # 9. Experience Level (Años/Nivel de Experiencia General)
        exp_level = data.get("experience_level")
        if exp_level and str(exp_level).strip():
            text_exp = str(exp_level).strip()
            years = self._extract_years(text_exp)
            requirements.append(
                JobRequirement(
                    requirement_id=next_id("exp"),
                    raw_text=f"Nivel de experiencia: {text_exp}",
                    category=RequirementCategory.EXPERIENCE_YEARS,
                    priority=RequirementPriority.MANDATORY,
                    min_years_experience=years,
                    context=text_exp,
                )
            )

        self.logger.info("RequirementExtractor: extraídos %d requisitos de la oferta laboral.", len(requirements))
        return requirements
