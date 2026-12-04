"""
test_cleaner_integration.py

Integration tests verifying the actual connection and usage of the shared cleaner
utility (clean_llm_response) within both JobParser and ResumeParser.
All tests use mocks to ensure zero network connections and zero API costs,
and ensure strict filesystem isolation preventing writes to the project root logs/ or output/.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from config import Settings
from modules.job_parser import JobParser
from modules.resume_parser import ResumeParser


@pytest.fixture
def cleaner_test_settings(mock_env_vars: None, tmp_path: Path) -> Settings:
    """Provides a Settings instance isolated to temporary test directories."""
    settings = Settings()
    settings.output_dir = tmp_path / "output"
    settings.logs_dir = tmp_path / "logs"
    settings.job_output_file = settings.output_dir / "job_description.json"
    settings.resume_output_file = settings.output_dir / "resume.json"
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    return settings


# ==============================================================================
# JobParser Cleaner Integration Tests
# ==============================================================================


@pytest.mark.integration
def test_job_parser_integration_pure_json(
    cleaner_test_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that JobParser parses pure JSON without markdown fences."""
    monkeypatch.setattr(cleaner_test_settings, "job_output_file", tmp_path / "output" / "job_out_pure.json")

    parser = JobParser(cleaner_test_settings)
    parser.llm_client.generate = MagicMock(return_value=sample_job_json_str)

    result = parser.parse(sample_job_path)

    assert result["job_title"] == "Senior Python Engineer"
    assert result["company"] == "Acme Tech Solutions"
    assert (tmp_path / "output" / "job_out_pure.json").is_file()
    assert (cleaner_test_settings.logs_dir / "raw_llm_response.txt").is_file()
    assert (cleaner_test_settings.logs_dir / "raw_llm_response.txt").is_relative_to(tmp_path)


@pytest.mark.integration
def test_job_parser_integration_markdown_json(
    cleaner_test_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that JobParser sanitizes lowercase ```json ... ``` markdown block."""
    monkeypatch.setattr(cleaner_test_settings, "job_output_file", tmp_path / "output" / "job_out_md.json")

    parser = JobParser(cleaner_test_settings)
    raw_markdown = f"```json\n{sample_job_json_str}\n```"
    parser.llm_client.generate = MagicMock(return_value=raw_markdown)

    result = parser.parse(sample_job_path)

    assert result["job_title"] == "Senior Python Engineer"
    assert (tmp_path / "output" / "job_out_md.json").is_file()
    assert (cleaner_test_settings.logs_dir / "raw_llm_response.txt").is_relative_to(tmp_path)


@pytest.mark.integration
def test_job_parser_integration_uppercase_markdown_json(
    cleaner_test_settings: Settings,
    sample_job_path: Path,
    sample_job_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that JobParser sanitizes uppercase ```JSON ... ``` markdown block."""
    monkeypatch.setattr(cleaner_test_settings, "job_output_file", tmp_path / "output" / "job_out_upper.json")

    parser = JobParser(cleaner_test_settings)
    raw_markdown = f"```JSON\n{sample_job_json_str}\n```"
    parser.llm_client.generate = MagicMock(return_value=raw_markdown)

    result = parser.parse(sample_job_path)

    assert result["job_title"] == "Senior Python Engineer"
    assert (tmp_path / "output" / "job_out_upper.json").is_file()
    assert (cleaner_test_settings.logs_dir / "raw_llm_response.txt").is_relative_to(tmp_path)


# ==============================================================================
# ResumeParser Cleaner Integration Tests
# ==============================================================================


@pytest.mark.integration
def test_resume_parser_integration_pure_json(
    cleaner_test_settings: Settings,
    sample_resume_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that ResumeParser handles pure JSON without markdown fences."""
    monkeypatch.setattr(cleaner_test_settings, "resume_output_file", tmp_path / "output" / "resume_out_pure.json")

    parser = ResumeParser(cleaner_test_settings)
    parser.extractor.extract = MagicMock(return_value="Mock resume text")
    parser.prompt_builder.build = MagicMock(return_value="Mock prompt")
    parser.llm_client.generate = MagicMock(return_value=sample_resume_json_str)

    dummy_input = tmp_path / "dummy_resume.txt"
    dummy_input.write_text("Mock resume text", encoding="utf-8")

    result = parser.parse(dummy_input)

    assert result["profile"]["full_name"] == "Alex Mercer"
    assert len(result["experience"]) >= 1
    assert (tmp_path / "output" / "resume_out_pure.json").is_file()
    assert (cleaner_test_settings.logs_dir / "resume_ai.log").is_relative_to(tmp_path)


@pytest.mark.integration
def test_resume_parser_integration_markdown_json(
    cleaner_test_settings: Settings,
    sample_resume_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that ResumeParser strips lowercase ```json ... ``` markdown fences."""
    monkeypatch.setattr(cleaner_test_settings, "resume_output_file", tmp_path / "output" / "resume_out_md.json")

    parser = ResumeParser(cleaner_test_settings)
    parser.extractor.extract = MagicMock(return_value="Mock resume text")
    parser.prompt_builder.build = MagicMock(return_value="Mock prompt")
    raw_markdown = f"```json\n{sample_resume_json_str}\n```"
    parser.llm_client.generate = MagicMock(return_value=raw_markdown)

    dummy_input = tmp_path / "dummy_resume.txt"
    dummy_input.write_text("Mock resume text", encoding="utf-8")

    result = parser.parse(dummy_input)

    assert result["profile"]["full_name"] == "Alex Mercer"
    assert (tmp_path / "output" / "resume_out_md.json").is_file()


@pytest.mark.integration
def test_resume_parser_integration_uppercase_markdown_json(
    cleaner_test_settings: Settings,
    sample_resume_json_str: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies that ResumeParser strips uppercase ```JSON ... ``` markdown fences."""
    monkeypatch.setattr(cleaner_test_settings, "resume_output_file", tmp_path / "output" / "resume_out_upper.json")

    parser = ResumeParser(cleaner_test_settings)
    parser.extractor.extract = MagicMock(return_value="Mock resume text")
    parser.prompt_builder.build = MagicMock(return_value="Mock prompt")
    raw_markdown = f"```JSON\n{sample_resume_json_str}\n```"
    parser.llm_client.generate = MagicMock(return_value=raw_markdown)

    dummy_input = tmp_path / "dummy_resume.txt"
    dummy_input.write_text("Mock resume text", encoding="utf-8")

    result = parser.parse(dummy_input)

    assert result["profile"]["full_name"] == "Alex Mercer"
    assert (tmp_path / "output" / "resume_out_upper.json").is_file()


@pytest.mark.integration
def test_resume_parser_integration_invalid_response_raises_value_error(
    cleaner_test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Verifies that ResumeParser cleanly raises ValueError when LLM returns invalid JSON."""
    parser = ResumeParser(cleaner_test_settings)
    parser.extractor.extract = MagicMock(return_value="Mock resume text")
    parser.prompt_builder.build = MagicMock(return_value="Mock prompt")
    parser.llm_client.generate = MagicMock(return_value="```\nI am sorry, I cannot parse this resume.\n```")

    dummy_input = tmp_path / "dummy_resume.txt"
    dummy_input.write_text("Mock resume text", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid JSON received from LLM"):
        parser.parse(dummy_input)
