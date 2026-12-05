"""Pruebas unitarias para RequirementExtractor (modules.requirement_extractor)."""

import json
from pathlib import Path
import pytest

from modules.models.matching import (
    JobRequirement,
    RequirementCategory,
    RequirementPriority,
)
from modules.requirement_extractor import RequirementExtractor


class TestRequirementExtractor:
    """Pruebas del extractor estructurado de requisitos."""

    def test_extract_from_synthetic_job_dict(self):
        job_data = {
            "job_title": "Senior Cloud Engineer",
            "company": "Cloud Corp",
            "experience_level": "5+ years",
            "required_skills": ["Python (3+ years)", "Terraform"],
            "required_tools": ["Docker", "Kubernetes"],
            "preferred_skills": ["Go", "Kafka"],
            "education": ["Bachelor's in Computer Science"],
            "certifications": ["AWS Solutions Architect (preferred)", "CKA"],
            "languages": ["English B2"],
            "soft_skills": ["Team leadership", "Communication"],
            "responsibilities": ["Design cloud infrastructure", "Manage CI/CD"],
        }

        extractor = RequirementExtractor()
        requirements = extractor.extract(job_data)

        assert len(requirements) > 0
        categories = {r.category for r in requirements}
        assert RequirementCategory.TECHNICAL_SKILL in categories
        assert RequirementCategory.TOOL_OR_FRAMEWORK in categories
        assert RequirementCategory.EDUCATION_DEGREE in categories
        assert RequirementCategory.CERTIFICATION in categories
        assert RequirementCategory.LANGUAGE in categories
        assert RequirementCategory.SOFT_SKILL in categories
        assert RequirementCategory.ROLE_RESPONSIBILITY in categories
        assert RequirementCategory.EXPERIENCE_YEARS in categories

        # Verificar extracción de años mínimos
        python_req = next(r for r in requirements if "Python" in r.raw_text)
        assert python_req.min_years_experience == 3.0
        assert python_req.priority == RequirementPriority.MANDATORY

        exp_req = next(r for r in requirements if r.category == RequirementCategory.EXPERIENCE_YEARS)
        assert exp_req.min_years_experience == 5.0
        assert exp_req.priority == RequirementPriority.MANDATORY

        # Verificar prioridades
        aws_cert = next(r for r in requirements if "AWS Solutions Architect" in r.raw_text)
        assert aws_cert.priority == RequirementPriority.PREFERRED

        cka_cert = next(r for r in requirements if "CKA" in r.raw_text)
        assert cka_cert.priority == RequirementPriority.MANDATORY

    def test_extract_from_synthetic_job_json_file(
        self,
        tmp_path: Path,
        sample_job_json_str: str,
    ):
        """Valida la extracción desde un archivo JSON sintético aislado en tmp_path sin tocar output/."""
        synthetic_job_file = tmp_path / "job_description.json"
        synthetic_job_file.write_text(sample_job_json_str, encoding="utf-8")

        extractor = RequirementExtractor()
        requirements = extractor.extract(synthetic_job_file)

        assert len(requirements) >= 20
        # Validar que todos tienen requirement_id único y no vacío
        req_ids = [r.requirement_id for r in requirements]
        assert len(req_ids) == len(set(req_ids))
        for r in requirements:
            assert r.requirement_id.startswith("req_")
            assert len(r.raw_text.strip()) > 0

    def test_extract_from_nonexistent_file_raises_filenotfound(self, tmp_path):
        extractor = RequirementExtractor()
        missing_path = tmp_path / "nonexistent_job.json"
        with pytest.raises(FileNotFoundError):
            extractor.extract(missing_path)

    def test_extract_from_empty_dict_raises_value_error(self):
        extractor = RequirementExtractor()
        with pytest.raises(ValueError) as exc:
            extractor.extract({})
        assert "no puede estar vacío" in str(exc.value).lower()

    def test_extract_from_invalid_type_raises_value_error(self):
        extractor = RequirementExtractor()
        with pytest.raises(ValueError):
            extractor.extract(12345)  # type: ignore

    def test_extract_from_corrupted_json_file_raises_value_error(self, tmp_path):
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")

        extractor = RequirementExtractor()
        with pytest.raises(ValueError) as exc:
            extractor.extract(bad_json)
        assert "inválido" in str(exc.value).lower()
