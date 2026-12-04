"""Pruebas unitarias para CompatibilityReportGenerator (modules.compatibility_report)."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from modules.compatibility_report import CompatibilityReportGenerator
from modules.matching_engine import MatchingEngine
from modules.models import (
    DocumentSource,
    Evidence,
    JobRequirement,
    MasterDossier,
    RequirementCategory,
    RequirementPriority,
    Skill,
)


@pytest.mark.unit
class TestCompatibilityReportGenerator:
    """Pruebas unitarias de generación trazable en JSON y Markdown."""

    def _sample_report(self):
        dossier = MasterDossier(dossier_id="dossier_rep_01", version="1.0.0")
        dossier.add_source(
            DocumentSource(
                document_id="doc_main",
                filename="perfil_base.pdf",
                file_hash_sha256="sha256_perfil_001",
                page_count=1,
            )
        )
        sk_v = Skill(skill_id="sk_py", name="Python")
        sk_v.traceability.add_evidence(Evidence(document_id="doc_main", excerpt="Python backend"))
        sk_v.traceability.verify(validated_by="Auditor")
        dossier.add_skill(sk_v)

        sk_p = Skill(skill_id="sk_sql", name="SQL")
        sk_p.traceability.add_evidence(Evidence(document_id="doc_main", excerpt="SQL queries"))
        dossier.add_skill(sk_p)

        reqs = [
            JobRequirement(
                requirement_id="req_01",
                raw_text="Python",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="req_02",
                raw_text="SQL",
                category=RequirementCategory.TECHNICAL_SKILL,
                priority=RequirementPriority.MANDATORY,
            ),
            JobRequirement(
                requirement_id="req_03",
                raw_text="Snowflake",
                category=RequirementCategory.TOOL_OR_FRAMEWORK,
                priority=RequirementPriority.PREFERRED,
            ),
        ]
        return MatchingEngine().match(
            reqs,
            dossier,
            job_identifier="Data Engineer",
            company_name="Globant",
        )

    def test_structured_report_and_markdown_include_classification_and_provenance(
        self, tmp_path: Path
    ) -> None:
        matching_report = self._sample_report()
        generator = CompatibilityReportGenerator()

        structured = generator.build_structured_report(matching_report)
        counts = structured["summary"]["fulfillment_counts"]
        assert counts["Cumplido"] == 1
        assert counts["Parcialmente cumplido"] == 1
        assert counts["No demostrado"] == 1
        assert structured["dossier_content_hash"] == matching_report.dossier_content_hash

        json_path = generator.save_json(matching_report, tmp_path / "out" / "matching_report.json")
        md_path = generator.save_markdown(matching_report, tmp_path / "out" / "compatibility_report.md")

        assert json_path.is_file()
        assert md_path.is_file()

        loaded_json = json.loads(json_path.read_text(encoding="utf-8"))
        assert loaded_json["report_id"] == matching_report.report_id
        assert loaded_json["requirements"][0]["fulfillment_status"] == "Cumplido"
        assert loaded_json["requirements"][1]["fulfillment_status"] == "Parcialmente cumplido"
        assert loaded_json["requirements"][2]["fulfillment_status"] == "No demostrado"

        md_text = md_path.read_text(encoding="utf-8")
        assert "Informe de Compatibilidad: Data Engineer" in md_text
        assert "perfil_base.pdf" in md_text
        assert "Cumplido" in md_text
        assert "Parcialmente cumplido" in md_text
        assert "No demostrado" in md_text
        assert "Snowflake" in md_text

    def test_invalid_report_raises_value_error(self) -> None:
        generator = CompatibilityReportGenerator()
        with pytest.raises(ValueError):
            generator.build_structured_report(None)  # type: ignore[arg-type]
