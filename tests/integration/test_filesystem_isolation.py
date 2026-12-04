"""
test_filesystem_isolation.py

Mandatory filesystem isolation tests for ResumeAI pipeline.
Proves that:
1. Output files of JobParser remain strictly inside tmp_path.
2. Output files of ResumeParser remain strictly inside tmp_path.
3. Log files (raw_llm_response.txt and resume_ai.log) remain strictly inside tmp_path.
4. Cleaner integration tests do not contaminate real logs/ or output/ directories.
5. Repeated pipeline executions do not alter, overwrite, or delete project files.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from config import Settings
from modules.job_parser import JobParser
from modules.resume_parser import ResumeParser


def _hash_file(path: Path) -> str:
    """Computes SHA256 of a file if it exists, otherwise empty string."""
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def project_root() -> Path:
    """Returns project root directory."""
    return Path(__file__).resolve().parent.parent.parent


@pytest.fixture
def isolated_pipeline_settings(mock_env_vars: None, tmp_path: Path) -> Settings:
    """Provides a Settings instance completely isolated to tmp_path."""
    settings = Settings()
    settings.output_dir = tmp_path / "output"
    settings.logs_dir = tmp_path / "logs"
    settings.job_output_file = settings.output_dir / "job_description.json"
    settings.resume_output_file = settings.output_dir / "resume.json"
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    return settings


@pytest.mark.integration
def test_job_parser_output_and_logs_remain_in_tmp_path(
    isolated_pipeline_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    tmp_path: Path,
    project_root: Path,
) -> None:
    """
    Proves that JobParser outputs and logs are written exclusively inside tmp_path,
    and never touch the root output/ or logs/ directories.
    """
    real_output_file = project_root / "output" / "job_description.json"
    initial_real_hash = _hash_file(real_output_file)

    parser = JobParser(isolated_pipeline_settings)
    parser.llm_client.generate = MagicMock(return_value=sample_job_json_str)

    result = parser.parse(sample_job_path)

    # Output file assertions
    isolated_output = isolated_pipeline_settings.job_output_file
    assert isolated_output.is_relative_to(tmp_path)
    assert isolated_output.exists()
    assert json.loads(isolated_output.read_text(encoding="utf-8")) == result

    # Log file assertions
    isolated_raw_log = isolated_pipeline_settings.logs_dir / "raw_llm_response.txt"
    isolated_app_log = isolated_pipeline_settings.logs_dir / "resume_ai.log"
    assert isolated_raw_log.is_relative_to(tmp_path)
    assert isolated_raw_log.exists()
    assert isolated_app_log.is_relative_to(tmp_path)
    assert isolated_app_log.exists()

    # Real project root file must remain untouched
    assert _hash_file(real_output_file) == initial_real_hash


@pytest.mark.integration
def test_resume_parser_output_and_logs_remain_in_tmp_path(
    isolated_pipeline_settings: Settings,
    sample_resume_path: Path,
    sample_resume_json_str: str,
    tmp_path: Path,
    project_root: Path,
) -> None:
    """
    Proves that ResumeParser outputs and logs are written exclusively inside tmp_path,
    and never touch the root output/ or logs/ directories.
    """
    real_resume_file = project_root / "output" / "resume.json"
    initial_real_hash = _hash_file(real_resume_file)

    parser = ResumeParser(isolated_pipeline_settings)
    parser.llm_client.generate = MagicMock(return_value=sample_resume_json_str)

    result = parser.parse(sample_resume_path)

    # Output file assertions
    isolated_output = isolated_pipeline_settings.resume_output_file
    assert isolated_output.is_relative_to(tmp_path)
    assert isolated_output.exists()
    assert json.loads(isolated_output.read_text(encoding="utf-8")) == result

    # Log file assertions
    isolated_app_log = isolated_pipeline_settings.logs_dir / "resume_ai.log"
    assert isolated_app_log.is_relative_to(tmp_path)
    assert isolated_app_log.exists()

    # Real project root file must remain untouched
    assert _hash_file(real_resume_file) == initial_real_hash


@pytest.mark.integration
def test_cleaner_integration_does_not_modify_project_logs_or_output(
    isolated_pipeline_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    tmp_path: Path,
    project_root: Path,
) -> None:
    """
    Proves that cleaner integration tests execute cleanly within tmp_path
    without touching the real logs/ or output/ directories.
    """
    real_log = project_root / "logs" / "resume_ai.log"
    initial_real_hash = _hash_file(real_log)

    parser = JobParser(isolated_pipeline_settings)
    parser.llm_client.generate = MagicMock(return_value=f"```json\n{sample_job_json_str}\n```")

    result = parser.parse(sample_job_path)
    assert result["job_title"] == "Senior Python Engineer"

    # Verify output and log were placed in tmp_path
    assert isolated_pipeline_settings.job_output_file.is_relative_to(tmp_path)
    assert isolated_pipeline_settings.logs_dir.is_relative_to(tmp_path)
    assert (isolated_pipeline_settings.logs_dir / "raw_llm_response.txt").exists()

    # Verify real log file was not modified
    assert _hash_file(real_log) == initial_real_hash


@pytest.mark.integration
def test_repeated_executions_preserve_real_filesystem_integrity(
    isolated_pipeline_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    sample_resume_path: Path,
    sample_resume_json_str: str,
    project_root: Path,
) -> None:
    """
    Proves that multiple consecutive executions of both parsers can be performed
    repeatedly without modifying, creating, or deleting files in project root output/ or logs/.
    """
    real_job_out = project_root / "output" / "job_description.json"
    real_resume_out = project_root / "output" / "resume.json"
    real_raw_log = project_root / "logs" / "raw_llm_response.txt"
    real_app_log = project_root / "logs" / "resume_ai.log"

    initial_hashes = {
        "job_out": _hash_file(real_job_out),
        "resume_out": _hash_file(real_resume_out),
        "raw_log": _hash_file(real_raw_log),
        "app_log": _hash_file(real_app_log),
    }

    # Run 3 consecutive iterations of both parsers
    for _ in range(3):
        job_parser = JobParser(isolated_pipeline_settings)
        job_parser.llm_client.generate = MagicMock(return_value=sample_job_json_str)
        job_parser.parse(sample_job_path)

        resume_parser = ResumeParser(isolated_pipeline_settings)
        resume_parser.llm_client.generate = MagicMock(return_value=sample_resume_json_str)
        resume_parser.parse(sample_resume_path)

    # Verify zero changes in real project files
    assert _hash_file(real_job_out) == initial_hashes["job_out"]
    assert _hash_file(real_resume_out) == initial_hashes["resume_out"]
    assert _hash_file(real_raw_log) == initial_hashes["raw_log"]
    assert _hash_file(real_app_log) == initial_hashes["app_log"]
