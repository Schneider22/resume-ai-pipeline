"""
test_resume_parser_e2e.py

End-to-End integration tests for ResumeParser with mocked LLM interactions.
Validates the complete pipeline:
extraction -> prompt building (with {{RESUME}}) -> LLM generation -> Markdown cleaning ->
JSON parsing -> schema validation -> output persistence.
Guarantees strict filesystem isolation to tmp_path for all output and log files.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from config import Settings
from modules.resume_parser import ResumeParser


@pytest.fixture
def test_resume_settings(mock_env_vars: None, tmp_path: Path) -> Settings:
    """Provides a Settings instance strictly isolated to temporary test directories."""
    settings = Settings()
    # Explicitly redirect directories and individual output files to tmp_path
    settings.output_dir = tmp_path / "output"
    settings.logs_dir = tmp_path / "logs"
    settings.resume_output_file = settings.output_dir / "resume.json"
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    return settings


@pytest.mark.integration
def test_resume_parser_e2e_successful_flow(
    test_resume_settings: Settings,
    sample_resume_path: Path,
    sample_resume_json_str: str,
    sample_resume_dict: dict,
    tmp_path: Path,
) -> None:
    """
    Validates end-to-end ResumeParser pipeline execution:
    - Text extraction from synthetic resume file
    - Prompt construction with {{RESUME}} placeholder
    - Mocked LLM call (zero external network requests)
    - Markdown fence cleaning via cleaner.py
    - JSON parsing and schema validation
    - Final structured output persistence strictly in tmp_path output
    - Log persistence strictly in tmp_path logs
    """
    parser = ResumeParser(test_resume_settings)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = sample_resume_json_str
    parser.llm_client = mock_llm

    result = parser.parse(sample_resume_path)

    # 1. Assert result content matches fixture
    assert result == sample_resume_dict
    assert result["profile"]["full_name"] == "Alex Mercer"
    assert "Python" in result["skills"]

    # 2. Assert output JSON was persisted strictly inside tmp_path
    output_file = test_resume_settings.resume_output_file
    assert output_file.exists()
    assert output_file.is_relative_to(tmp_path)
    saved_data = json.loads(output_file.read_text(encoding="utf-8"))
    assert saved_data == result

    # 3. Assert application log was written to tmp_path
    app_log = test_resume_settings.logs_dir / "resume_ai.log"
    assert app_log.exists()
    assert app_log.is_relative_to(tmp_path)

    # 4. Assert LLM was invoked with prompt containing resume text
    mock_llm.generate.assert_called_once()
    called_prompt = mock_llm.generate.call_args[0][0]
    assert "Alex Mercer" in called_prompt
    assert "{{RESUME}}" not in called_prompt


@pytest.mark.integration
def test_resume_parser_e2e_with_markdown_fences(
    test_resume_settings: Settings,
    sample_resume_path: Path,
    sample_resume_json_str: str,
    sample_resume_dict: dict,
    tmp_path: Path,
) -> None:
    """Verifies that ResumeParser seamlessly handles LLM responses enclosed in markdown fences."""
    parser = ResumeParser(test_resume_settings)

    markdown_response = f"```json\n{sample_resume_json_str}\n```"
    mock_llm = MagicMock()
    mock_llm.generate.return_value = markdown_response
    parser.llm_client = mock_llm

    result = parser.parse(sample_resume_path)
    assert result == sample_resume_dict
    assert test_resume_settings.resume_output_file.exists()
    assert test_resume_settings.resume_output_file.is_relative_to(tmp_path)


@pytest.mark.integration
def test_resume_parser_e2e_invalid_json_raises_value_error(
    test_resume_settings: Settings,
    sample_resume_path: Path,
) -> None:
    """Verifies controlled handling when LLM returns malformed JSON."""
    parser = ResumeParser(test_resume_settings)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = "Non-JSON response from LLM"
    parser.llm_client = mock_llm

    with pytest.raises(ValueError, match="Invalid JSON received from LLM"):
        parser.parse(sample_resume_path)


@pytest.mark.integration
def test_resume_parser_e2e_schema_violation_raises_value_error(
    test_resume_settings: Settings,
    sample_resume_path: Path,
) -> None:
    """Verifies controlled handling when LLM returns JSON violating resume schema."""
    parser = ResumeParser(test_resume_settings)

    incomplete_json = json.dumps({"unrelated": "data"})
    mock_llm = MagicMock()
    mock_llm.generate.return_value = incomplete_json
    parser.llm_client = mock_llm

    with pytest.raises(ValueError, match="JSON validation failed"):
        parser.parse(sample_resume_path)


@pytest.mark.integration
def test_resume_parser_e2e_missing_input_file_raises_filenotfound(
    test_resume_settings: Settings,
    tmp_path: Path,
) -> None:
    """Verifies that a nonexistent input file raises FileNotFoundError before LLM invocation."""
    parser = ResumeParser(test_resume_settings)
    missing_file = tmp_path / "nonexistent_resume.txt"

    with pytest.raises(FileNotFoundError):
        parser.parse(missing_file)
