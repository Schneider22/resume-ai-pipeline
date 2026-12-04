"""
test_config.py

Unit tests for Settings configuration in config.py.
Validates paths, aliases, ResumeParser integration, provider validation,
and credential requirements for production.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from config import Settings


@pytest.mark.unit
def test_settings_paths_and_aliases(mock_env_vars: None) -> None:
    """Verifies all required directory paths and retrocompatible aliases."""
    settings = Settings()

    assert isinstance(settings.root_dir, Path)
    assert settings.project_root == settings.root_dir
    assert settings.data_dir == settings.root_dir / "data"
    assert settings.tests_dir == settings.root_dir / "tests"

    assert settings.input_dir == settings.root_dir / "input"
    assert settings.output_dir == settings.root_dir / "output"
    assert settings.logs_dir == settings.root_dir / "logs"
    assert settings.schemas_dir == settings.root_dir / "schemas"
    assert settings.prompts_dir == settings.root_dir / "prompts"


@pytest.mark.unit
def test_job_parser_files_configuration(mock_env_vars: None) -> None:
    """Verifies that job_input_file is restored and matches expected file paths."""
    settings = Settings()

    assert settings.job_input_file == settings.input_dir / "job_offer.txt"
    assert settings.job_prompt_file == settings.prompts_dir / "job_parser_prompt.txt"
    assert settings.job_schema_file == settings.schemas_dir / "job_schema.json"
    assert settings.job_output_file == settings.output_dir / "job_description.json"


@pytest.mark.unit
def test_resume_parser_files_preservation(mock_env_vars: None) -> None:
    """Verifies that all ResumeParser paths are preserved correctly."""
    settings = Settings()

    assert settings.resume_prompt_file == settings.prompts_dir / "resume_parser_prompt.txt"
    assert settings.resume_schema_file == settings.schemas_dir / "resume_schema.json"
    assert settings.resume_output_file == settings.output_dir / "resume.json"


@pytest.mark.unit
def test_settings_active_model_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies active model property when provider is GEMINI."""
    monkeypatch.setenv("LLM_PROVIDER", "GEMINI")
    monkeypatch.setenv("GEMINI_API_KEY", "valid-key-gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")

    settings = Settings()
    assert settings.provider == "GEMINI"
    assert settings.model == "gemini-2.5-flash"


@pytest.mark.unit
def test_settings_active_model_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies active model property when provider is OPENAI."""
    monkeypatch.setenv("LLM_PROVIDER", "OPENAI")
    monkeypatch.setenv("OPENAI_API_KEY", "valid-key-openai")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5")

    settings = Settings()
    assert settings.provider == "OPENAI"
    assert settings.model == "gpt-5"


@pytest.mark.unit
def test_settings_active_model_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies active model property when provider is BEDROCK."""
    monkeypatch.setenv("LLM_PROVIDER", "BEDROCK")
    monkeypatch.setenv("BEDROCK_MODEL", "anthropic.claude-v2")

    settings = Settings()
    assert settings.provider == "BEDROCK"
    assert settings.model == "anthropic.claude-v2"


@pytest.mark.unit
def test_validation_fails_on_missing_gemini_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies production enforcement: missing GEMINI_API_KEY raises ValueError."""
    monkeypatch.setenv("LLM_PROVIDER", "GEMINI")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    with pytest.raises(ValueError, match="GEMINI_API_KEY is not configured"):
        Settings()


@pytest.mark.unit
def test_validation_fails_on_missing_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies production enforcement: missing OPENAI_API_KEY raises ValueError."""
    monkeypatch.setenv("LLM_PROVIDER", "OPENAI")
    monkeypatch.setenv("OPENAI_API_KEY", "")

    with pytest.raises(ValueError, match="OPENAI_API_KEY is not configured"):
        Settings()


@pytest.mark.unit
def test_validation_fails_on_unsupported_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies that an unsupported provider raises ValueError."""
    monkeypatch.setenv("LLM_PROVIDER", "UNSUPPORTED_PROVIDER")

    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        Settings()


@pytest.mark.unit
def test_create_directories_method(mock_env_vars: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies that create_directories creates input, output, logs, and data directories."""
    settings = Settings()
    # Point directories to a temporary test path to avoid touching real directories
    monkeypatch.setattr(settings, "input_dir", tmp_path / "input")
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    monkeypatch.setattr(settings, "logs_dir", tmp_path / "logs")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")

    settings.create_directories()

    assert (tmp_path / "input").is_dir()
    assert (tmp_path / "output").is_dir()
    assert (tmp_path / "logs").is_dir()
    assert (tmp_path / "data").is_dir()


@pytest.mark.unit
def test_settings_repr(mock_env_vars: None) -> None:
    """Verifies readable representation of Settings."""
    settings = Settings()
    repr_str = repr(settings)
    assert "Settings(" in repr_str
    assert "provider=" in repr_str
    assert "model=" in repr_str
