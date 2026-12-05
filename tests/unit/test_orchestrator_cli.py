"""Pruebas unitarias para ResumePipelineOrchestrator y CLI (app.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import app as cli_app
from modules.ats_docx_builder import DocxDeliveryStatus, UnsupportedClaimsError
from modules.dossier_repository import MasterDossierRepository
from modules.models import (
    Achievement,
    DocumentSource,
    Evidence,
    MasterDossier,
    ProfessionalIdentity,
    Skill,
    WorkExperience,
)
from modules.orchestrator import PipelineExecutionResult, ResumePipelineOrchestrator


def _write_minimal_dossier(dossier_dir: Path, *, with_pending_skill: bool = False) -> Path:
    repo = MasterDossierRepository(data_dir=dossier_dir)
    dossier = MasterDossier(dossier_id="dossier_unit_01", version="1.0.0")
    dossier.add_source(
        DocumentSource(
            document_id="doc_cv",
            filename="cv_unit.docx",
            file_hash_sha256="sha256_unit_cv",
            page_count=2,
        )
    )

    ident = ProfessionalIdentity(
        full_name="Alex Mercer",
        professional_headline="Senior Python Engineer",
        primary_summary="Backend engineer building Python microservices and FastAPI systems on AWS.",
        email="alex.mercer@example.com",
    )
    ident.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Alex Mercer Senior Python Engineer"))
    ident.traceability.verify(validated_by="Auditor")
    dossier.set_identity(ident)

    ach = Achievement(
        achievement_id="ach_api_latency",
        description="Reduced FastAPI endpoint latency by 45% on AWS",
        quantifiable_result="45% latency reduction",
        technologies=["Python", "FastAPI", "PostgreSQL", "AWS"],
    )
    ach.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Reduced FastAPI endpoint latency by 45%"))
    ach.traceability.verify(validated_by="Auditor")

    exp = WorkExperience(
        experience_id="exp_acme",
        company="CloudScale Tech",
        position="Senior Python Engineer",
        start_date="2020-01",
        end_date="2024-11",
        responsibilities=["Design scalable REST APIs using Python, FastAPI, PostgreSQL and Docker"],
        achievements=[ach],
        technologies_used=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
    )
    exp.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Senior Python Engineer at CloudScale Tech"))
    exp.traceability.verify(validated_by="Auditor")
    dossier.add_experience(exp)

    for idx, skill_name in enumerate(["Python", "FastAPI", "PostgreSQL", "Docker", "AWS", "REST APIs", "SQL"], start=1):
        sk = Skill(skill_id=f"sk_{idx}", name=skill_name)
        sk.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt=skill_name))
        sk.traceability.verify(validated_by="Auditor")
        dossier.add_skill(sk)

    if with_pending_skill:
        pending_sk = Skill(skill_id="sk_pending_redis", name="Redis")
        pending_sk.traceability.add_evidence(Evidence(document_id="doc_cv", excerpt="Redis"))
        dossier.add_skill(pending_sk)

    repo.save(dossier, bump=None)
    return repo.dossier_path


@pytest.mark.unit
class TestCliAndOrchestratorUnit:
    def test_cli_help_succeeds_without_api_keys(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        with pytest.raises(SystemExit) as exc_info:
            cli_app.main(["--help"])

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "run" in captured.out
        assert "status" in captured.out
        assert "parse-job" in captured.out

    def test_cli_run_and_status_offline_with_json_job(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        dossier_file = _write_minimal_dossier(tmp_path / "dossier")
        out_dir = tmp_path / "output"
        logs_dir = tmp_path / "logs"

        exit_code = cli_app.main(
            [
                "run",
                "--job",
                str(sample_job_response_path),
                "--dossier",
                str(dossier_file),
                "--output-dir",
                str(out_dir),
                "--logs-dir",
                str(logs_dir),
                "--filename",
                "unit_resume.docx",
                "--json",
            ]
        )

        assert exit_code == cli_app.EXIT_OK
        run_stdout = capsys.readouterr().out
        parsed = PipelineExecutionResult.model_validate_json(run_stdout)
        assert parsed.status == "success"
        assert parsed.is_deliverable is True
        assert parsed.docx_path is not None and parsed.docx_path.is_file()
        assert parsed.docx_path.name == "unit_resume.docx"
        assert (out_dir / "pipeline_summary.json").is_file()

        status_code = cli_app.main(["status", "--output-dir", str(out_dir), "--json"])
        assert status_code == cli_app.EXIT_OK
        status_stdout = capsys.readouterr().out
        loaded = PipelineExecutionResult.model_validate_json(status_stdout)
        assert loaded.run_id == parsed.run_id
        assert loaded.docx_delivery_status == DocxDeliveryStatus.APPROVED

    def test_cli_run_strict_verified_blocks_pending_claims_with_exit_code_3(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        dossier_file = _write_minimal_dossier(tmp_path / "dossier", with_pending_skill=True)
        out_dir = tmp_path / "output_blocked"
        logs_dir = tmp_path / "logs"

        exit_code = cli_app.main(
            [
                "run",
                "--job",
                str(sample_job_response_path),
                "--dossier",
                str(dossier_file),
                "--output-dir",
                str(out_dir),
                "--logs-dir",
                str(logs_dir),
                "--strict-verified",
            ]
        )

        assert exit_code == cli_app.EXIT_BLOCKED_FACT_CHECK
        out_text = capsys.readouterr().out
        assert "BLOCKED_FACT_CHECK" in out_text
        assert list(out_dir.glob("*.docx")) == []

        summary = ResumePipelineOrchestrator.load_summary(out_dir)
        assert summary.status == "blocked_fact_check"
        assert summary.is_deliverable is False
        assert summary.pending_claims_count >= 1

    def test_cli_validation_errors_return_exit_error(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr("config._ENV_LOADED", True, raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        missing_job = cli_app.main(
            ["run", "--job", str(tmp_path / "nope.json"), "--dossier", str(tmp_path)]
        )
        assert missing_job == cli_app.EXIT_ERROR

        missing_dossier = cli_app.main(
            [
                "run",
                "--job",
                str(sample_job_response_path),
                "--dossier",
                str(tmp_path / "missing_dossier.json"),
            ]
        )
        assert missing_dossier == cli_app.EXIT_ERROR

        missing_status = cli_app.main(["status", "--output-dir", str(tmp_path / "empty_out")])
        assert missing_status == cli_app.EXIT_ERROR

        parse_no_key = cli_app.main(["parse-job", "--job", str(sample_job_response_path)])
        assert parse_no_key == cli_app.EXIT_ERROR
        assert capsys.readouterr().err

    def test_orchestrator_rejects_invalid_and_schema_broken_job_json(
        self,
        tmp_path: Path,
    ) -> None:
        dossier_file = _write_minimal_dossier(tmp_path / "dossier")
        orchestrator = ResumePipelineOrchestrator(logs_dir=tmp_path / "logs")

        bad_json = tmp_path / "broken.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        res_bad = orchestrator.run(
            job_path=bad_json,
            dossier_path=dossier_file,
            output_dir=tmp_path / "out_bad_json",
            raise_on_error=False,
        )
        assert res_bad.status == "failed"
        assert list((tmp_path / "out_bad_json").glob("*.docx")) == []

        schema_broken = tmp_path / "schema_broken.json"
        schema_broken.write_text(json.dumps({"job_title": "Only title"}), encoding="utf-8")
        res_schema = orchestrator.run(
            job_path=schema_broken,
            dossier_path=dossier_file,
            output_dir=tmp_path / "out_bad_schema",
            raise_on_error=False,
        )
        assert res_schema.status == "failed"
        assert list((tmp_path / "out_bad_schema").glob("*.docx")) == []

    def test_orchestrator_handles_corrupted_dossier(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        corrupted = tmp_path / "master_dossier.json"
        corrupted.write_text("{invalid dossier json", encoding="utf-8")
        orchestrator = ResumePipelineOrchestrator(logs_dir=tmp_path / "logs")

        res = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=corrupted,
            output_dir=tmp_path / "out_corrupt",
            raise_on_error=False,
        )
        assert res.status == "failed"
        assert res.is_deliverable is False
        assert list((tmp_path / "out_corrupt").glob("*.docx")) == []

    def test_orchestrator_cleans_up_partial_or_temp_docx_on_build_failure(
        self,
        tmp_path: Path,
        sample_job_response_path: Path,
    ) -> None:
        dossier_file = _write_minimal_dossier(tmp_path / "dossier")
        out_dir = tmp_path / "out_fail_docx"
        out_dir.mkdir(parents=True, exist_ok=True)

        class FailingBuilder:
            def build(
                self,
                proposal: Any,
                dossier: MasterDossier,
                *,
                output_dir: Path,
                filename: str | None = None,
                **kwargs: Any,
            ) -> Any:
                # Simular residuo temporal y DOCX parcial antes del fallo
                (output_dir / ".tmp_partial.docx").write_bytes(b"corrupt")
                (output_dir / (filename or "broken.docx")).write_bytes(b"partial")
                raise OSError("Simulated disk write failure during DOCX assembly")

        orchestrator = ResumePipelineOrchestrator(
            logs_dir=tmp_path / "logs",
            docx_builder=FailingBuilder(),  # type: ignore[arg-type]
        )
        res = orchestrator.run(
            job_path=sample_job_response_path,
            dossier_path=dossier_file,
            output_dir=out_dir,
            docx_filename="broken.docx",
            raise_on_error=False,
        )

        assert res.status == "failed"
        assert res.docx_path is None
        assert res.is_deliverable is False
        assert list(out_dir.glob("*.docx")) == []
        assert list(out_dir.glob(".tmp_*.docx")) == []

    def test_cli_parse_job_subcommand_succeeds_with_mocked_parser(
        self,
        tmp_path: Path,
        sample_job_path: Path,
        sample_job_dict: dict[str, Any],
        mock_env_vars: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        out_dir = tmp_path / "parsed_job_only"

        def fake_parse(self: Any, input_file: Path) -> dict[str, Any]:
            out_file = self.settings.job_output_file
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(json.dumps(sample_job_dict), encoding="utf-8")
            return dict(sample_job_dict)

        monkeypatch.setattr(cli_app.JobParser, "parse", fake_parse)
        monkeypatch.setattr(cli_app.JobParser, "__init__", lambda self, settings: setattr(self, "settings", settings))

        exit_code = cli_app.main(
            [
                "parse-job",
                "--job",
                str(sample_job_path),
                "--output-dir",
                str(out_dir),
            ]
        )

        assert exit_code == cli_app.EXIT_OK
        assert (out_dir / "job_description.json").is_file()
        assert "JOB PARSED SUCCESSFULLY" in capsys.readouterr().out
