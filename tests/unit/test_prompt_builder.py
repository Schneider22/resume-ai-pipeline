"""
test_prompt_builder.py

Unit tests for PromptBuilder in modules/prompt_builder.py.
Validates default and custom placeholders, content replacement, error handling,
edge cases (empty content, empty templates), and compatibility with JobParser and ResumeParser.
"""

from __future__ import annotations

from pathlib import Path
import pytest

from config import Settings
from modules.prompt_builder import PromptBuilder


@pytest.mark.unit
def test_prompt_builder_default_placeholder(tmp_path: Path) -> None:
    """Verifies that PromptBuilder defaults to {{JOB_DESCRIPTION}} placeholder."""
    template_file = tmp_path / "prompt_default.txt"
    template_file.write_text("Header\n{{JOB_DESCRIPTION}}\nFooter", encoding="utf-8")

    builder = PromptBuilder(template_file)

    assert builder.placeholder == "{{JOB_DESCRIPTION}}"
    assert builder.placeholder == PromptBuilder.DEFAULT_PLACEHOLDER
    assert PromptBuilder.PLACEHOLDER == "{{JOB_DESCRIPTION}}"


@pytest.mark.unit
def test_prompt_builder_custom_placeholder(tmp_path: Path) -> None:
    """Verifies that PromptBuilder accepts custom placeholders like {{RESUME}}."""
    template_file = tmp_path / "prompt_custom.txt"
    template_file.write_text("Header\n{{RESUME}}\nFooter", encoding="utf-8")

    builder = PromptBuilder(template_file, placeholder="{{RESUME}}")

    assert builder.placeholder == "{{RESUME}}"


@pytest.mark.unit
def test_prompt_builder_content_replacement(tmp_path: Path) -> None:
    """Verifies that build() replaces the placeholder with stripped content."""
    template_file = tmp_path / "prompt.txt"
    template_file.write_text("START >>> {{JOB_DESCRIPTION}} <<< END", encoding="utf-8")

    builder = PromptBuilder(template_file)
    result = builder.build("  Senior Software Engineer with Python skills.  ")

    assert result == "START >>> Senior Software Engineer with Python skills. <<< END"
    assert "{{JOB_DESCRIPTION}}" not in result


@pytest.mark.unit
def test_prompt_builder_missing_placeholder_raises_value_error(tmp_path: Path) -> None:
    """Verifies that build() raises ValueError when the configured placeholder is absent."""
    template_file = tmp_path / "prompt_mismatch.txt"
    template_file.write_text("Template contains {{OTHER_TAG}} but not expected tag.", encoding="utf-8")

    builder = PromptBuilder(template_file, placeholder="{{JOB_DESCRIPTION}}")

    with pytest.raises(ValueError) as exc_info:
        builder.build("Some content")

    assert "Placeholder '{{JOB_DESCRIPTION}}' was not found" in str(exc_info.value)


@pytest.mark.unit
def test_prompt_builder_empty_content_replacement(tmp_path: Path) -> None:
    """Verifies that passing empty or whitespace content replaces placeholder with empty string."""
    template_file = tmp_path / "prompt_empty.txt"
    template_file.write_text("START[{{JOB_DESCRIPTION}}]END", encoding="utf-8")

    builder = PromptBuilder(template_file)

    # Empty string
    result_empty = builder.build("")
    assert result_empty == "START[]END"

    # Whitespace only
    result_whitespace = builder.build("   \n\t  ")
    assert result_whitespace == "START[]END"


@pytest.mark.unit
def test_prompt_builder_empty_template_raises_value_error(tmp_path: Path) -> None:
    """Verifies that an empty template file raises ValueError since placeholder cannot be found."""
    template_file = tmp_path / "empty_template.txt"
    template_file.write_text("", encoding="utf-8")

    builder = PromptBuilder(template_file)

    with pytest.raises(ValueError) as exc_info:
        builder.build("Some content")

    assert "was not found in the prompt template" in str(exc_info.value)


@pytest.mark.unit
def test_prompt_builder_production_job_template_compatibility(mock_env_vars: None) -> None:
    """Verifies that JobParser's production prompt file works seamlessly with default interface."""
    settings = Settings()
    builder = PromptBuilder(settings.job_prompt_file)

    prompt = builder.build("Test Job Description for Python Developer")

    assert "{{JOB_DESCRIPTION}}" not in prompt
    assert "Test Job Description for Python Developer" in prompt
    assert "You are an expert Talent Acquisition Specialist" in prompt


@pytest.mark.unit
def test_prompt_builder_production_resume_template_compatibility(mock_env_vars: None) -> None:
    """Verifies that ResumeParser's production prompt file works seamlessly with {{RESUME}}."""
    settings = Settings()
    builder = PromptBuilder(settings.resume_prompt_file, placeholder="{{RESUME}}")

    prompt = builder.build("Test Resume text for Jane Doe")

    assert "{{RESUME}}" not in prompt
    assert "Test Resume text for Jane Doe" in prompt
    assert "You are an expert Resume Parser." in prompt
