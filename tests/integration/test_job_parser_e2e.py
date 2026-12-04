"""
test_job_parser_e2e.py

End-to-End integration tests for JobParser with mocked LLM interactions.
Validates the complete pipeline:
extraction -> prompt building -> LLM generation -> Markdown cleaning ->
JSON parsing -> schema validation -> output persistence.
Guarantees strict filesystem isolation to tmp_path for all output and log files.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from config import Settings
from modules.job_parser import JobParser


@pytest.fixture
def test_job_settings(mock_env_vars: None, tmp_path: Path) -> Settings:
    """Provides a Settings instance strictly isolated to temporary test directories."""
    settings = Settings()
    # Explicitly redirect directories and individual output files to tmp_path
    settings.output_dir = tmp_path / "output"
    settings.logs_dir = tmp_path / "logs"
    settings.job_output_file = settings.output_dir / "job_description.json"
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    return settings


@pytest.mark.integration
def test_job_parser_e2e_successful_flow(
    test_job_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    sample_job_dict: dict,
    tmp_path: Path,
) -> None:
    """
    Validates end-to-end JobParser pipeline execution:
    - Text extraction from synthetic job file
    - Prompt construction with {{JOB_DESCRIPTION}}
    - Mocked LLM call (zero external network requests)
    - Raw LLM response persistence strictly in tmp_path logs
    - Markdown fence cleaning via cleaner.py
    - JSON parsing and schema validation
    - Final structured output persistence strictly in tmp_path output
    """
    parser = JobParser(test_job_settings)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = sample_job_json_str
    parser.llm_client = mock_llm

    result = parser.parse(sample_job_path)

    # 1. Assert result content
    assert result == sample_job_dict
    assert result["job_title"] == "Senior Python Engineer"
    assert result["company"] == "Acme Tech Solutions"
    assert "Python" in result["required_skills"]

    # 2. Assert raw LLM response was saved strictly to tmp_path logs
    raw_log = test_job_settings.logs_dir / "raw_llm_response.txt"
    assert raw_log.exists()
    assert raw_log.is_relative_to(tmp_path)
    assert raw_log.read_text(encoding="utf-8") == sample_job_json_str

    # 3. Assert application log was written to tmp_path
    app_log = test_job_settings.logs_dir / "resume_ai.log"
    assert app_log.exists()
    assert app_log.is_relative_to(tmp_path)

    # 4. Assert output JSON was persisted strictly inside tmp_path
    output_file = test_job_settings.job_output_file
    assert output_file.exists()
    assert output_file.is_relative_to(tmp_path)
    saved_data = json.loads(output_file.read_text(encoding="utf-8"))
    assert saved_data == result

    # 5. Assert LLM was invoked with prompt containing job description
    mock_llm.generate.assert_called_once()
    called_prompt = mock_llm.generate.call_args[0][0]
    assert "Senior Python Engineer" in called_prompt
    assert "{{JOB_DESCRIPTION}}" not in called_prompt


@pytest.mark.integration
def test_job_parser_e2e_with_markdown_fences(
    test_job_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    sample_job_dict: dict,
    tmp_path: Path,
) -> None:
    """Verifies that JobParser seamlessly handles LLM responses enclosed in markdown fences."""
    parser = JobParser(test_job_settings)

    markdown_response = f"```json\n{sample_job_json_str}\n```"
    mock_llm = MagicMock()
    mock_llm.generate.return_value = markdown_response
    parser.llm_client = mock_llm

    result = parser.parse(sample_job_path)
    assert result == sample_job_dict
    assert test_job_settings.job_output_file.exists()
    assert test_job_settings.job_output_file.is_relative_to(tmp_path)


@pytest.mark.integration
def test_job_parser_e2e_invalid_json_raises_value_error(
    test_job_settings: Settings,
    sample_job_path: Path,
) -> None:
    """Verifies controlled handling when LLM returns malformed JSON."""
    parser = JobParser(test_job_settings)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = "This is not valid JSON content from the model."
    parser.llm_client = mock_llm

    with pytest.raises(ValueError, match="Invalid JSON received from LLM"):
        parser.parse(sample_job_path)


@pytest.mark.integration
def test_job_parser_e2e_schema_violation_raises_value_error(
    test_job_settings: Settings,
    sample_job_path: Path,
) -> None:
    """Verifies controlled handling when LLM returns JSON missing required schema properties."""
    parser = JobParser(test_job_settings)

    # Valid JSON but missing required fields (job_title, company, etc.)
    incomplete_json = json.dumps({"notes": "Missing required fields"})
    mock_llm = MagicMock()
    mock_llm.generate.return_value = incomplete_json
    parser.llm_client = mock_llm

    with pytest.raises(ValueError, match="JSON validation failed"):
        parser.parse(sample_job_path)


@pytest.mark.integration
def test_job_parser_e2e_missing_input_file_raises_filenotfound(
    test_job_settings: Settings,
    tmp_path: Path,
) -> None:
    """Verifies that a nonexistent input file raises FileNotFoundError before LLM invocation."""
    parser = JobParser(test_job_settings)
    missing_file = tmp_path / "nonexistent_job.txt"

    with pytest.raises(FileNotFoundError):
        parser.parse(missing_file)
