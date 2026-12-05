"""Orquestador E2E del pipeline de ResumeAI (Incremento 6).

Conecta de principio a fin los componentes aprobados de los Incrementos 1 a 5:
1. Ingesta/validación de la vacante (JobParser o JSON validado).
2. Extracción de requisitos (RequirementExtractor).
3. Carga read-only del expediente maestro (MasterDossierRepository).
4. Recuperación de evidencias (MatchingRetriever / DossierQueryAdapter).
5. Matching y compatibilidad (MatchingEngine).
6. Informe trazable de compatibilidad (CompatibilityReportGenerator).
7. Adaptación curricular (ResumeTailor).
8. Auditoría factual obligatoria (FactChecker).
9. Generación DOCX ATS monocolumna (AtsDocxBuilder).
10. Validación de entrega, inmutabilidad y persistencia de resumen E2E.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Literal, Optional, Union
import uuid

from pydantic import BaseModel, ConfigDict, Field

from config import Settings
from modules.ats_docx_builder import (
    AtsDocxBuilder,
    DocxBuildResult,
    DocxDeliveryStatus,
    UnsupportedClaimsError,
)
from modules.compatibility_report import CompatibilityReportGenerator
from modules.dossier_repository import (
    DossierNotFoundError,
    MasterDossierRepository,
)
from modules.fact_checker import FactCheckReport, FactChecker
from modules.job_parser import JobParser
from modules.logger import LoggerManager
from modules.matching_engine import MatchingEngine
from modules.matching_retriever import MatchingRetriever
from modules.models.dossier import MasterDossier
from modules.requirement_extractor import RequirementExtractor
from modules.resume_tailor import ResumeTailor, TailoredResumeProposal
from modules.validator import SchemaValidator


class PipelineStageRecord(BaseModel):
    """Registro auditable de ejecución de una etapa del pipeline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stage_name: str
    status: Literal["completed", "blocked", "failed", "skipped"]
    detail: str
    duration_ms: float = Field(ge=0.0)


class PipelineExecutionResult(BaseModel):
    """Resultado completo, estructurado y persistible de una ejecución E2E."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str = Field(default_factory=lambda: f"run_{uuid.uuid4().hex[:10]}")
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: Literal["success", "blocked_fact_check", "failed"]

    job_input_path: Path
    dossier_path: Path
    output_dir: Path

    dossier_id: Optional[str] = None
    dossier_version: Optional[str] = None
    dossier_hash_before: Optional[str] = None
    dossier_hash_after: Optional[str] = None

    job_title: Optional[str] = None
    company_name: Optional[str] = None
    requirements_count: int = Field(default=0, ge=0)
    overall_match_score: Optional[float] = None
    fulfillment_summary: Dict[str, int] = Field(default_factory=dict)

    job_description_path: Optional[Path] = None
    matching_report_json_path: Optional[Path] = None
    compatibility_report_md_path: Optional[Path] = None
    tailored_proposal_json_path: Optional[Path] = None
    fact_check_audit_json_path: Optional[Path] = None
    docx_path: Optional[Path] = None
    summary_path: Optional[Path] = None

    docx_delivery_status: Optional[DocxDeliveryStatus] = None
    is_deliverable: bool = False
    fact_check_summary: Optional[str] = None
    supported_claims_count: int = Field(default=0, ge=0)
    pending_claims_count: int = Field(default=0, ge=0)
    unsupported_claims_count: int = Field(default=0, ge=0)

    stages: List[PipelineStageRecord] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None


class ResumePipelineOrchestrator:
    """Orquestador E2E del flujo completo sin modificar los incrementos aprobados."""

    SUMMARY_FILENAME = "pipeline_summary.json"

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        logs_dir: Optional[Union[str, Path]] = None,
        job_parser: Optional[JobParser] = None,
        requirement_extractor: Optional[RequirementExtractor] = None,
        matching_engine: Optional[MatchingEngine] = None,
        report_generator: Optional[CompatibilityReportGenerator] = None,
        resume_tailor: Optional[ResumeTailor] = None,
        fact_checker: Optional[FactChecker] = None,
        docx_builder: Optional[AtsDocxBuilder] = None,
    ) -> None:
        self._base_settings = settings
        root_dir = Path(__file__).resolve().parent.parent
        self.default_output_dir = settings.output_dir if settings is not None else (root_dir / "output")
        self.job_schema_file = (
            settings.job_schema_file if settings is not None else (root_dir / "schemas" / "job_schema.json")
        )
        self.logs_dir = (
            Path(logs_dir)
            if logs_dir is not None
            else (settings.logs_dir if settings is not None else (root_dir / "logs"))
        )
        self.log_level = settings.log_level if settings is not None else os.getenv("LOG_LEVEL", "INFO").upper()

        self._custom_job_parser = job_parser
        self.requirement_extractor = requirement_extractor or RequirementExtractor()
        self.matching_engine = matching_engine or MatchingEngine(retriever=MatchingRetriever())
        self.report_generator = report_generator or CompatibilityReportGenerator()
        self.resume_tailor = resume_tailor or ResumeTailor()
        self.fact_checker = fact_checker or FactChecker()
        self._custom_docx_builder = docx_builder
        self.logger = LoggerManager(self.logs_dir, self.log_level).get_logger()

    def run(
        self,
        *,
        job_path: Union[str, Path],
        dossier_path: Union[str, Path],
        output_dir: Optional[Union[str, Path]] = None,
        docx_filename: Optional[str] = None,
        only_verified: bool = False,
        require_all_verified: bool = False,
        include_declared: bool = True,
        include_pending: bool = True,
        raise_on_error: bool = True,
    ) -> PipelineExecutionResult:
        """Ejecuta el pipeline completo E2E aislando salidas dentro de output_dir."""
        started_at = datetime.now(timezone.utc)
        run_id = f"run_{uuid.uuid4().hex[:10]}"

        job_in = Path(job_path)
        dossier_in = Path(dossier_path)
        target_out_dir = Path(output_dir) if output_dir is not None else self.default_output_dir
        target_out_dir.mkdir(parents=True, exist_ok=True)
        summary_file = target_out_dir / self.SUMMARY_FILENAME

        stages: List[PipelineStageRecord] = []
        warnings: List[str] = []

        # Estado acumulable para auditoría ante cualquier falla intermedia
        state: Dict[str, Any] = {
            "dossier_id": None,
            "dossier_version": None,
            "dossier_hash_before": None,
            "dossier_hash_after": None,
            "job_title": None,
            "company_name": None,
            "requirements_count": 0,
            "overall_match_score": None,
            "fulfillment_summary": {},
            "job_description_path": None,
            "matching_report_json_path": None,
            "compatibility_report_md_path": None,
            "tailored_proposal_json_path": None,
            "fact_check_audit_json_path": None,
            "docx_path": None,
            "docx_delivery_status": None,
            "is_deliverable": False,
            "fact_check_summary": None,
            "supported_claims_count": 0,
            "pending_claims_count": 0,
            "unsupported_claims_count": 0,
        }

        repo: Optional[MasterDossierRepository] = None
        dossier: Optional[MasterDossier] = None

        try:
            # Etapa 1: Ingesta / validación de la vacante
            t0 = time.perf_counter()
            job_dict, job_json_path = self._ingest_job(job_in, target_out_dir)
            state["job_title"] = job_dict.get("job_title")
            state["company_name"] = job_dict.get("company")
            state["job_description_path"] = job_json_path
            stages.append(
                PipelineStageRecord(
                    stage_name="job_ingestion",
                    status="completed",
                    detail=f"Vacante validada y persistida en '{job_json_path.name}'.",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 2: Extracción y normalización de requisitos
            t0 = time.perf_counter()
            requirements = self.requirement_extractor.extract(job_dict)
            state["requirements_count"] = len(requirements)
            stages.append(
                PipelineStageRecord(
                    stage_name="requirement_extraction",
                    status="completed",
                    detail=f"{len(requirements)} requisito(s) extraído(s).",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 3: Carga read-only del expediente profesional
            t0 = time.perf_counter()
            repo, resolved_dossier_file = self._resolve_repository(dossier_in)
            dossier = repo.load()
            dossier_hash_before = repo.get_content_hash() or self._hash_dossier(dossier)
            state["dossier_id"] = dossier.dossier_id
            state["dossier_version"] = dossier.version
            state["dossier_hash_before"] = dossier_hash_before
            stages.append(
                PipelineStageRecord(
                    stage_name="dossier_loading",
                    status="completed",
                    detail=f"Expediente '{dossier.dossier_id}' v{dossier.version} cargado desde '{resolved_dossier_file.name}'.",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 4 & 5: Recuperación de evidencias + Matching y compatibilidad
            t0 = time.perf_counter()
            matching_report = self.matching_engine.match(
                requirements,
                dossier,
                job_identifier=str(job_dict.get("job_title") or job_in.stem),
                company_name=job_dict.get("company"),
                include_declared=include_declared,
                include_pending=include_pending,
            )
            state["overall_match_score"] = matching_report.scoring.overall_match_score
            stages.append(
                PipelineStageRecord(
                    stage_name="retrieval_and_matching",
                    status="completed",
                    detail=f"Puntaje global {matching_report.scoring.overall_match_score:.2f}/100.",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 6: Informe trazable de compatibilidad (JSON + Markdown)
            t0 = time.perf_counter()
            structured = self.report_generator.build_structured_report(matching_report)
            state["fulfillment_summary"] = dict(structured["summary"]["fulfillment_counts"])
            match_json_path = self.report_generator.save_json(
                matching_report, target_out_dir / "matching_report.json"
            )
            compat_md_path = self.report_generator.save_markdown(
                matching_report, target_out_dir / "compatibility_report.md"
            )
            state["matching_report_json_path"] = match_json_path
            state["compatibility_report_md_path"] = compat_md_path
            stages.append(
                PipelineStageRecord(
                    stage_name="compatibility_reporting",
                    status="completed",
                    detail="Generados matching_report.json y compatibility_report.md.",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 7: Adaptación curricular (ResumeTailor)
            t0 = time.perf_counter()
            proposal: TailoredResumeProposal = self.resume_tailor.tailor(
                matching_report,
                dossier,
                include_declared=include_declared,
                include_pending=include_pending,
                only_verified=only_verified,
            )
            proposal_path = target_out_dir / "tailored_proposal.json"
            proposal_path.write_text(proposal.model_dump_json(indent=2), encoding="utf-8")
            state["tailored_proposal_json_path"] = proposal_path
            stages.append(
                PipelineStageRecord(
                    stage_name="resume_tailoring",
                    status="completed",
                    detail=f"Propuesta '{proposal.proposal_id}' generada con {len(proposal.claims_index)} afirmación(es).",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 8: Fact checking obligatorio
            t0 = time.perf_counter()
            audit_report: FactCheckReport = self.fact_checker.audit(proposal, dossier)
            audit_path = audit_report.save_json(target_out_dir / "fact_check_audit.json")
            state["fact_check_audit_json_path"] = audit_path
            state["fact_check_summary"] = audit_report.summary
            state["supported_claims_count"] = audit_report.supported_count
            state["pending_claims_count"] = audit_report.pending_count
            state["unsupported_claims_count"] = audit_report.unsupported_count

            fact_blocked = (not audit_report.is_factually_clean) or (
                require_all_verified and audit_report.pending_count > 0
            )
            stages.append(
                PipelineStageRecord(
                    stage_name="fact_checking",
                    status="blocked" if fact_blocked else "completed",
                    detail=audit_report.summary,
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Etapa 9 & 10: Generación DOCX ATS con compuerta y validación final
            t0 = time.perf_counter()
            builder = self._custom_docx_builder or AtsDocxBuilder(
                output_dir=target_out_dir,
                fact_checker=self.fact_checker,
            )
            build_result: DocxBuildResult = builder.build(
                proposal,
                dossier,
                output_dir=target_out_dir,
                filename=docx_filename,
                block_on_unsupported=True,
                raise_on_block=True,
                require_all_verified=require_all_verified,
            )
            if not build_result.is_deliverable or build_result.output_path is None:
                raise RuntimeError("AtsDocxBuilder finalizó sin marcar el documento como entregable.")

            state["docx_path"] = build_result.output_path
            state["docx_delivery_status"] = build_result.delivery_status
            state["is_deliverable"] = build_result.is_deliverable
            warnings.extend(build_result.warnings)

            stages.append(
                PipelineStageRecord(
                    stage_name="docx_generation",
                    status="completed",
                    detail=f"DOCX ATS entregado en '{build_result.output_path.name}' ({build_result.delivery_status.value}).",
                    duration_ms=self._elapsed_ms(t0),
                )
            )

            # Comprobar integridad e inmutabilidad del dossier en disco
            dossier_hash_after = repo.get_content_hash() or self._hash_dossier(dossier)
            state["dossier_hash_after"] = dossier_hash_after
            if dossier_hash_after != state["dossier_hash_before"]:
                raise RuntimeError(
                    "Violación de integridad: el archivo del dossier cambió durante la candidatura."
                )

            result = PipelineExecutionResult(
                run_id=run_id,
                started_at=started_at,
                completed_at=datetime.now(timezone.utc),
                status="success",
                job_input_path=job_in,
                dossier_path=resolved_dossier_file,
                output_dir=target_out_dir,
                summary_path=summary_file,
                stages=stages,
                warnings=warnings,
                **state,
            )
            self._save_summary(summary_file, result)
            return result

        except UnsupportedClaimsError as uce:
            self.logger.warning("Orquestación bloqueada por FactChecker: %s", uce)
            self._cleanup_unfit_docx_files(target_out_dir, docx_filename, state.get("docx_path"))
            state["docx_path"] = None
            state["is_deliverable"] = False
            state["docx_delivery_status"] = DocxDeliveryStatus.BLOCKED_UNFIT
            state["fact_check_summary"] = uce.audit_report.summary
            state["supported_claims_count"] = uce.audit_report.supported_count
            state["pending_claims_count"] = uce.audit_report.pending_count
            state["unsupported_claims_count"] = uce.audit_report.unsupported_count
            if repo is not None and dossier is not None:
                state["dossier_hash_after"] = repo.get_content_hash() or self._hash_dossier(dossier)

            if not any(s.stage_name == "docx_generation" for s in stages):
                stages.append(
                    PipelineStageRecord(
                        stage_name="docx_generation",
                        status="blocked",
                        detail=str(uce),
                        duration_ms=0.0,
                    )
                )

            result = PipelineExecutionResult(
                run_id=run_id,
                started_at=started_at,
                completed_at=datetime.now(timezone.utc),
                status="blocked_fact_check",
                job_input_path=job_in,
                dossier_path=dossier_in,
                output_dir=target_out_dir,
                summary_path=summary_file,
                stages=stages,
                warnings=[str(uce), *warnings],
                error_message=str(uce),
                **state,
            )
            self._save_summary(summary_file, result)
            if raise_on_error:
                raise
            return result

        except Exception as ex:
            self.logger.error("Error en ejecución E2E: %s", ex)
            self._cleanup_unfit_docx_files(target_out_dir, docx_filename, state.get("docx_path"))
            state["docx_path"] = None
            state["is_deliverable"] = False
            if repo is not None and dossier is not None:
                state["dossier_hash_after"] = repo.get_content_hash() or self._hash_dossier(dossier)

            stages.append(
                PipelineStageRecord(
                    stage_name="pipeline_error",
                    status="failed",
                    detail=str(ex),
                    duration_ms=0.0,
                )
            )
            result = PipelineExecutionResult(
                run_id=run_id,
                started_at=started_at,
                completed_at=datetime.now(timezone.utc),
                status="failed",
                job_input_path=job_in,
                dossier_path=dossier_in,
                output_dir=target_out_dir,
                summary_path=summary_file,
                stages=stages,
                warnings=warnings,
                error_message=str(ex),
                **state,
            )
            self._save_summary(summary_file, result)
            if raise_on_error:
                raise
            return result

    @staticmethod
    def load_summary(output_dir_or_file: Union[str, Path]) -> PipelineExecutionResult:
        """Carga un pipeline_summary.json previamente persistido para inspección CLI."""
        p = Path(output_dir_or_file)
        summary_file = p / ResumePipelineOrchestrator.SUMMARY_FILENAME if p.is_dir() else p
        if not summary_file.is_file():
            raise FileNotFoundError(
                f"No se encontró el resumen de ejecución en: '{summary_file.resolve()}'"
            )
        return PipelineExecutionResult.model_validate_json(
            summary_file.read_text(encoding="utf-8")
        )

    # ------------------------------------------------------------------
    # Helpers internos
    # ------------------------------------------------------------------

    def _ingest_job(self, job_path: Path, target_out_dir: Path) -> tuple[Dict[str, Any], Path]:
        if not job_path.is_file():
            raise FileNotFoundError(f"El archivo de vacante no existe: '{job_path.resolve()}'")

        out_job_file = target_out_dir / "job_description.json"

        if job_path.suffix.lower() == ".json":
            try:
                job_dict = json.loads(job_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as jde:
                raise ValueError(f"La vacante JSON '{job_path.name}' es inválida: {jde}") from jde
            if not isinstance(job_dict, dict):
                raise ValueError("El archivo JSON de la vacante debe ser un objeto JSON.")
            SchemaValidator(self.job_schema_file).validate(job_dict)
            out_job_file.write_text(
                json.dumps(job_dict, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return job_dict, out_job_file

        if self._custom_job_parser is not None:
            parser = self._custom_job_parser
            # Aislamiento si parser apunta a Settings diferente al output_dir destino
            parser.settings.output_dir = target_out_dir
            parser.settings.job_output_file = out_job_file
        else:
            scoped_settings = self._build_scoped_settings(target_out_dir)
            parser = JobParser(scoped_settings)

        job_dict = parser.parse(job_path)
        return job_dict, out_job_file

    def _build_scoped_settings(self, target_out_dir: Path) -> Settings:
        scoped = self._base_settings if self._base_settings is not None else Settings()
        scoped.output_dir = target_out_dir
        scoped.logs_dir = self.logs_dir
        scoped.job_output_file = target_out_dir / "job_description.json"
        scoped.output_dir.mkdir(parents=True, exist_ok=True)
        scoped.logs_dir.mkdir(parents=True, exist_ok=True)
        return scoped

    def _resolve_repository(self, dossier_path: Path) -> tuple[MasterDossierRepository, Path]:
        if dossier_path.suffix.lower() == ".json":
            repo = MasterDossierRepository(
                data_dir=dossier_path.parent,
                dossier_filename=dossier_path.name,
            )
            return repo, dossier_path

        repo = MasterDossierRepository(data_dir=dossier_path)
        return repo, repo.dossier_path

    def _cleanup_unfit_docx_files(
        self,
        target_out_dir: Path,
        docx_filename: Optional[str],
        recorded_docx_path: Optional[Path] = None,
    ) -> None:
        """Garantiza que una corrida fallida no deje archivos temporales ni DOCX parciales."""
        for tmp_file in target_out_dir.glob(".tmp_*.docx"):
            try:
                tmp_file.unlink()
            except OSError:
                pass
        if recorded_docx_path is not None and recorded_docx_path.exists():
            try:
                recorded_docx_path.unlink()
            except OSError:
                pass
        if docx_filename:
            candidate = target_out_dir / Path(docx_filename).name
            if candidate.exists():
                try:
                    candidate.unlink()
                except OSError:
                    pass

    def _save_summary(self, summary_file: Path, result: PipelineExecutionResult) -> None:
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        summary_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    @staticmethod
    def _hash_dossier(dossier: MasterDossier) -> str:
        return hashlib.sha256(dossier.model_dump_json().encode("utf-8")).hexdigest()

    @staticmethod
    def _elapsed_ms(start_perf: float) -> float:
        return round((time.perf_counter() - start_perf) * 1000.0, 2)
