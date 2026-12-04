"""
test_parsers_prompt_integration.py

Integration tests demonstrating that both JobParser and ResumeParser
properly construct their prompts from their respective prompt template files
without raising ValueError or placeholder mismatch errors.
All tests use mocks with zero external API calls and isolated temporary directories.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from config import Settings
from modules.job_parser import JobParser
from modules.resume_parser import ResumeParser


@pytest.mark.integration
def test_job_parser_constructs_prompt_from_template(mock_env_vars: None, tmp_path: Path) -> None:
    """Verifies that JobParser instantiates and builds prompts with default placeholder."""
    settings = Settings()
    settings.logs_dir = tmp_path / "logs"
    settings.output_dir = tmp_path / "output"
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    settings.output_dir.mkdir(parents=True, exist_ok=True)

    parser = JobParser(settings)

    assert parser.prompt_builder.placeholder == "{{JOB_DESCRIPTION}}"

    built_prompt = parser.prompt_builder.build("Backend Engineer Opportunity")
    assert "Backend Engineer Opportunity" in built_prompt
    assert "{{JOB_DESCRIPTION}}" not in built_prompt


@pytest.mark.integration
def test_resume_parser_constructs_prompt_from_template(mock_env_vars: None, tmp_path: Path) -> None:
    """Verifies that ResumeParser instantiates and builds prompts with {{RESUME}} placeholder."""
    settings = Settings()
    settings.logs_dir = tmp_path / "logs"
    settings.output_dir = tmp_path / "output"
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    settings.output_dir.mkdir(parents=True, exist_ok=True)

    parser = ResumeParser(settings)

    assert parser.prompt_builder.placeholder == "{{RESUME}}"

    built_prompt = parser.prompt_builder.build("Resume of Senior Data Architect")
    assert "Resume of Senior Data Architect" in built_prompt
    assert "{{RESUME}}" not in built_prompt


@pytest.mark.integration
def test_resume_parser_e2e_prompt_building_and_parsing(
    mock_env_vars: None,
    fixtures_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verifies that ResumeParser.parse() executes end-to-end prompt building
    with {{RESUME}} and passes the rendered prompt to the LLM client without errors.
    """
    settings = Settings()
    settings.logs_dir = tmp_path / "logs"
    settings.output_dir = tmp_path / "output"
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "resume_output_file", tmp_path / "output" / "resume_output.json")

    parser = ResumeParser(settings)

    # Synthetic input resume file
    dummy_input = tmp_path / "test_resume.txt"
    dummy_input.write_text("Candidate: Alex Mercer\nRole: Lead Developer", encoding="utf-8")

    # Load synthetic valid resume response
    sample_resume_json = (fixtures_dir / "sample_resume_response.json").read_text(encoding="utf-8")

    # Mock LLM generation to return synthetic valid response
    captured_prompts: list[str] = []

    def mock_generate(prompt: str) -> str:
        captured_prompts.append(prompt)
        return sample_resume_json

    parser.llm_client.generate = MagicMock(side_effect=mock_generate)

    result = parser.parse(dummy_input)

    assert result["profile"]["full_name"] == "Alex Mercer"
    assert len(captured_prompts) == 1
    # Verify the captured prompt sent to the LLM was constructed with the actual template
    assert "Candidate: Alex Mercer" in captured_prompts[0]
    assert "{{RESUME}}" not in captured_prompts[0]
    assert "You are an expert Resume Parser." in captured_prompts[0]
