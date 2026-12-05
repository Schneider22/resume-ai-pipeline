"""
app.py

Resume AI Pipeline
Punto de entrada CLI oficial del flujo completo E2E y consulta de resultados.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional, Sequence

from config import Settings
from modules.job_parser import JobParser
from modules.orchestrator import PipelineExecutionResult, ResumePipelineOrchestrator


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BLOCKED_FACT_CHECK = 3


def build_cli_parser() -> argparse.ArgumentParser:
    """Construye el parser de línea de comandos para ResumeAI Pipeline."""
    root_dir = Path(__file__).resolve().parent

    parser = argparse.ArgumentParser(
        prog="app.py",
        description=(
            "ResumeAI Pipeline CLI: analiza vacantes, contrasta evidencias del "
            "MasterDossier, audita afirmaciones y genera hojas de vida DOCX compatibles con ATS."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", help="Comandos disponibles")

    # --------------------------------------------------
    # Comando: run (flujo completo E2E)
    # --------------------------------------------------
    run_cmd = subparsers.add_parser(
        "run",
        help="Ejecuta el pipeline completo E2E (vacante -> matching -> tailor -> fact check -> DOCX).",
    )
    run_cmd.add_argument(
        "--job",
        type=Path,
        default=root_dir / "input" / "job_offer.txt",
        help="Ruta a la oferta laboral (.txt, .pdf, .docx o .json pre-parseado).",
    )
    run_cmd.add_argument(
        "--dossier",
        type=Path,
        default=root_dir / "data" / "master_dossier.json",
        help="Ruta al archivo master_dossier.json o directorio del expediente.",
    )
    run_cmd.add_argument(
        "--output-dir",
        type=Path,
        default=root_dir / "output",
        help="Directorio donde se guardarán informes, auditoría y DOCX generado.",
    )
    run_cmd.add_argument(
        "--filename",
        type=str,
        default=None,
        help="Nombre opcional seguro para el archivo .docx generado.",
    )
    run_cmd.add_argument(
        "--only-verified",
        action="store_true",
        help="Incluir exclusivamente hechos en estado 'verified' en la propuesta curricular.",
    )
    run_cmd.add_argument(
        "--strict-verified",
        action="store_true",
        help="Bloquear la entrega del DOCX si existen afirmaciones pendientes o declaradas.",
    )
    run_cmd.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Imprimir el resultado estructurado completo en formato JSON.",
    )
    run_cmd.add_argument(
        "--logs-dir",
        type=Path,
        default=None,
        help="Directorio opcional de logs (por defecto logs/ del proyecto).",
    )

    # --------------------------------------------------
    # Comando: status (consulta de resultados generados)
    # --------------------------------------------------
    status_cmd = subparsers.add_parser(
        "status",
        help="Consulta el último resultado de ejecución y los archivos generados.",
    )
    status_cmd.add_argument(
        "--output-dir",
        type=Path,
        default=root_dir / "output",
        help="Directorio de salida que contiene pipeline_summary.json.",
    )
    status_cmd.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="Ruta explícita a un archivo pipeline_summary.json.",
    )
    status_cmd.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Imprimir el resumen de estado en formato JSON.",
    )

    # --------------------------------------------------
    # Comando: parse-job (compatibilidad Sprint 0 / Inc 1)
    # --------------------------------------------------
    parse_cmd = subparsers.add_parser(
        "parse-job",
        help="Parsea únicamente una oferta laboral a JSON validado (JobParser).",
    )
    parse_cmd.add_argument(
        "--job",
        type=Path,
        default=None,
        help="Ruta a la oferta laboral a parsear (por defecto settings.job_input_file).",
    )
    parse_cmd.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directorio de salida opcional para job_description.json.",
    )

    return parser


def _print_human_summary(result: PipelineExecutionResult) -> None:
    print("=" * 68)
    print(f"RESUMEAI PIPELINE — ESTADO: {result.status.upper()}")
    print("=" * 68)
    print(f"Run ID          : {result.run_id}")
    print(f"Vacante         : {result.job_title or result.job_input_path.name}")
    if result.company_name:
        print(f"Empresa         : {result.company_name}")
    if result.dossier_id:
        print(f"Expediente      : {result.dossier_id} (v{result.dossier_version})")
    print(f"Requisitos      : {result.requirements_count}")
    if result.overall_match_score is not None:
        print(f"Compatibilidad  : {result.overall_match_score:.2f} / 100")
    if result.fulfillment_summary:
        print(f"Clasificación   : {result.fulfillment_summary}")
    print(
        f"Fact Checking   : respaldados={result.supported_claims_count}, "
        f"pendientes={result.pending_claims_count}, no_respaldados={result.unsupported_claims_count}"
    )
    print(f"Entregable DOCX : {'SÍ' if result.is_deliverable else 'NO'} ({result.docx_delivery_status.value if result.docx_delivery_status else 'N/A'})")
    print("-" * 68)
    print("Archivos generados:")
    for label, path_val in (
        ("  job_description.json   ", result.job_description_path),
        ("  matching_report.json   ", result.matching_report_json_path),
        ("  compatibility_report.md", result.compatibility_report_md_path),
        ("  tailored_proposal.json ", result.tailored_proposal_json_path),
        ("  fact_check_audit.json  ", result.fact_check_audit_json_path),
        ("  resume_adapted.docx    ", result.docx_path),
        ("  pipeline_summary.json  ", result.summary_path),
    ):
        print(f"{label}: {path_val if path_val is not None else 'No generado'}")
    if result.warnings:
        print("-" * 68)
        print("Advertencias:")
        for w in result.warnings:
            print(f"  - {w}")
    if result.error_message:
        print("-" * 68)
        print(f"Detalle de bloqueo/error: {result.error_message}")
    print("=" * 68)


def _handle_run(args: argparse.Namespace) -> int:
    job_path: Path = args.job
    dossier_path: Path = args.dossier
    output_dir: Path = args.output_dir

    if not job_path.is_file():
        print(f"Error: el archivo de vacante no existe: '{job_path}'", file=sys.stderr)
        return EXIT_ERROR
    if not dossier_path.exists():
        print(f"Error: la ruta del expediente profesional no existe: '{dossier_path}'", file=sys.stderr)
        return EXIT_ERROR

    orchestrator = ResumePipelineOrchestrator(logs_dir=args.logs_dir)
    result = orchestrator.run(
        job_path=job_path,
        dossier_path=dossier_path,
        output_dir=output_dir,
        docx_filename=args.filename,
        only_verified=args.only_verified,
        require_all_verified=args.strict_verified,
        raise_on_error=False,
    )

    if args.json_output:
        print(result.model_dump_json(indent=2))
    else:
        _print_human_summary(result)

    if result.status == "success":
        return EXIT_OK
    if result.status == "blocked_fact_check":
        return EXIT_BLOCKED_FACT_CHECK
    return EXIT_ERROR


def _handle_status(args: argparse.Namespace) -> int:
    target = args.summary if args.summary is not None else args.output_dir
    try:
        result = ResumePipelineOrchestrator.load_summary(target)
    except (FileNotFoundError, ValueError) as ex:
        print(f"Error al consultar el estado: {ex}", file=sys.stderr)
        return EXIT_ERROR

    if args.json_output:
        print(result.model_dump_json(indent=2))
    else:
        _print_human_summary(result)
    return EXIT_OK


def _handle_parse_job(args: argparse.Namespace) -> int:
    try:
        settings = Settings()
    except ValueError as ex:
        print(f"Error de configuración LLM: {ex}", file=sys.stderr)
        return EXIT_ERROR

    if args.output_dir is not None:
        settings.output_dir = Path(args.output_dir)
        settings.job_output_file = settings.output_dir / "job_description.json"
    settings.create_directories()

    input_file = Path(args.job) if args.job is not None else settings.job_input_file
    if not input_file.is_file():
        print(f"Error: el archivo de vacante no existe: '{input_file}'", file=sys.stderr)
        return EXIT_ERROR

    try:
        job = JobParser(settings).parse(input_file)
    except Exception as ex:
        print(f"Error al procesar la vacante: {ex}", file=sys.stderr)
        return EXIT_ERROR

    print("=" * 60)
    print("JOB PARSED SUCCESSFULLY")
    print("=" * 60)
    print(f"Title      : {job['job_title']}")
    print(f"Company    : {job['company']}")
    print(f"Location   : {job['location']}")
    print(f"Skills     : {len(job['required_skills'])}")
    print(f"Keywords   : {len(job['keywords'])}")
    print(f"Output     : {settings.job_output_file}")
    print("=" * 60)
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto de entrada principal de CLI."""
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return _handle_run(args)
    if args.command == "status":
        return _handle_status(args)
    if args.command == "parse-job":
        return _handle_parse_job(args)

    parser.print_help()
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
