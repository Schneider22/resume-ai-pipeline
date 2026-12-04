"""Generador de informes de compatibilidad trazables (JSON y Markdown).

Transforma un MatchingReport inmutable en un informe legible para humanos y
consumible por procesos posteriores, preservando clasificación por requisito,
estado probatorio, referencias documentales, brechas y limitaciones.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Union

from modules.matching_engine import FulfillmentStatus, classify_fulfillment
from modules.models.matching import MatchingReport, RequirementMatchResult


class CompatibilityReportGenerator:
    """Construye y exporta informes trazables de compatibilidad a partir de MatchingReport."""

    def build_structured_report(self, report: MatchingReport) -> Dict[str, Any]:
        """Genera la representación estructurada completa con clasificación de cumplimiento."""
        if not isinstance(report, MatchingReport):
            raise ValueError("Se requiere una instancia válida de MatchingReport.")

        counts: Dict[str, int] = {
            FulfillmentStatus.FULFILLED.value: 0,
            FulfillmentStatus.PARTIAL.value: 0,
            FulfillmentStatus.NOT_DEMONSTRATED.value: 0,
        }

        detailed_requirements = []
        for match in report.requirement_matches:
            fulfillment = classify_fulfillment(match).value
            counts[fulfillment] += 1
            detailed_requirements.append(self._serialize_match(match, fulfillment))

        total = report.total_requirements_count or len(detailed_requirements)
        percentages = {
            key: round((val / total) * 100.0, 2) if total > 0 else 0.0
            for key, val in counts.items()
        }

        return {
            "report_id": report.report_id,
            "generated_at": report.generated_at.isoformat(),
            "job_identifier": report.job_identifier,
            "company_name": report.company_name,
            "dossier_id": report.dossier_id,
            "dossier_version": report.dossier_version,
            "dossier_content_hash": report.dossier_content_hash,
            "summary": {
                "total_requirements_count": report.total_requirements_count,
                "mandatory_count": report.mandatory_count,
                "preferred_count": report.preferred_count,
                "fulfillment_counts": counts,
                "fulfillment_percentages": percentages,
                "executive_summary": report.executive_summary,
            },
            "scoring": report.scoring.model_dump(mode="json"),
            "requirements": detailed_requirements,
            "gaps": [g.model_dump(mode="json") for g in report.gaps],
            "limitations": list(report.limitations),
        }

    def to_markdown(self, report: MatchingReport) -> str:
        """Genera un informe legible en formato Markdown conservando trazabilidad documental."""
        structured = self.build_structured_report(report)
        summary = structured["summary"]
        scoring = structured["scoring"]
        counts = summary["fulfillment_counts"]

        lines = [
            f"# Informe de Compatibilidad: {report.job_identifier}",
            "",
            f"- **ID de reporte:** `{report.report_id}`",
            f"- **Empresa:** {report.company_name or 'No especificada'}",
            f"- **Expediente evaluado:** `{report.dossier_id}` (versión `{report.dossier_version}`)",
            f"- **Hash SHA-256 del expediente:** `{report.dossier_content_hash or 'N/A'}`",
            f"- **Fecha de generación (UTC):** {structured['generated_at']}",
            "",
            "## 1. Resumen Ejecutivo",
            "",
            report.executive_summary,
            "",
            "## 2. Puntuaciones de Compatibilidad",
            "",
            "| Métrica | Valor |",
            "| :--- | :---: |",
            f"| **Puntaje Global Ponderado** | {scoring['overall_match_score']:.2f} / 100 |",
            f"| Compatibilidad Técnica | {scoring['technical_compatibility_score']:.2f} % |",
            f"| Respaldo Probatorio | {scoring['documentary_evidence_score']:.2f} % |",
            f"| Cobertura Total de Requisitos | {scoring['requirement_coverage_score']:.2f} % |",
            f"| Cobertura Requisitos Obligatorios | {scoring['mandatory_coverage_ratio'] * 100:.2f} % ({report.mandatory_count} req.) |",
            f"| Cobertura Requisitos Deseables | {scoring['preferred_coverage_ratio'] * 100:.2f} % ({report.preferred_count} req.) |",
            "",
            "## 3. Clasificación de Cumplimiento",
            "",
            f"- **Cumplido:** {counts[FulfillmentStatus.FULFILLED.value]}",
            f"- **Parcialmente cumplido:** {counts[FulfillmentStatus.PARTIAL.value]}",
            f"- **No demostrado:** {counts[FulfillmentStatus.NOT_DEMONSTRATED.value]}",
            "",
            "## 4. Evaluación Detallada y Trazabilidad por Requisito",
            "",
            "| ID | Requisito | Prioridad | Clasificación | Estado Probatorio | Similitud | Referencias Documentales |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
        ]

        for item in structured["requirements"]:
            ev_summary = self._format_evidence_cell(item["matched_entities"])
            lines.append(
                f"| `{item['requirement_id']}` | {item['raw_requirement_text']} | {item['priority']} | "
                f"**{item['fulfillment_status']}** | `{item['effective_verification_state']}` | "
                f"{item['similarity_score']:.2f} | {ev_summary} |"
            )

        lines.extend(["", "## 5. Brechas y Riesgos Probatorios", ""])
        if not report.gaps:
            lines.append("No se identificaron brechas ni riesgos probatorios en los requisitos evaluados.")
        else:
            for gap in report.gaps:
                mitigation = gap.mitigation_suggestion or "Sin recomendación adicional."
                lines.append(
                    f"- **[{gap.severity.value.upper()}] `{gap.requirement_id}` — {gap.title}:** "
                    f"{gap.description} *Mitigación:* {mitigation}"
                )

        lines.extend(["", "## 6. Limitaciones Metodológicas y Regla de Verdad Factual", ""])
        if not report.limitations:
            lines.append("- Sin limitaciones adicionales registradas.")
        else:
            for lim in report.limitations:
                lines.append(f"- {lim}")

        return "\n".join(lines) + "\n"

    def save_json(self, report: MatchingReport, output_path: Union[str, Path]) -> Path:
        """Persiste el informe estructurado en formato JSON UTF-8."""
        structured = self.build_structured_report(report)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(structured, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return path

    def save_markdown(self, report: MatchingReport, output_path: Union[str, Path]) -> Path:
        """Persiste el informe legible en formato Markdown UTF-8."""
        content = self.to_markdown(report)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _serialize_match(
        self,
        match: RequirementMatchResult,
        fulfillment_status: str,
    ) -> Dict[str, Any]:
        payload = match.model_dump(mode="json")
        payload["fulfillment_status"] = fulfillment_status
        return payload

    def _format_evidence_cell(self, matched_entities: list[Dict[str, Any]]) -> str:
        if not matched_entities:
            return "Sin respaldo en expediente"

        parts = []
        for ent in matched_entities:
            evs = ent.get("evidences", [])
            if evs:
                ev_str = "; ".join(
                    f"`{e['document_id']}` ({e.get('source_filename') or 'fuente sin nombre'}: \"{e['excerpt'][:60]}\")"
                    for e in evs
                )
            else:
                ev_str = "sin archivo adjunto"
            parts.append(
                f"{ent['entity_type']}:`{ent['entity_id']}` [{ent['verification_status']}] ({ev_str})"
            )
        return " <br> ".join(parts)
