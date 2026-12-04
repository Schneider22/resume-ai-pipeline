"""
test_stage1_setup.py

Verification tests for Stage 1: Testing environment isolation,
fixtures integrity, schema adherence, and live LLM safety guard.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from jsonschema import validate
from jsonschema.exceptions import ValidationError


@pytest.mark.unit
def test_pytest_ini_exists() -> None:
    """Verifies that pytest.ini exists in project root and specifies testpaths."""
    ini_path = Path("pytest.ini")
    assert ini_path.exists(), "pytest.ini must exist in the root directory"

    content = ini_path.read_text(encoding="utf-8")
    assert "testpaths = tests" in content, "pytest.ini must restrict discovery to tests/"
    assert "markers =" in content, "pytest.ini must register custom markers"
    assert "not live" in content, "pytest.ini must exclude live tests by default"


@pytest.mark.unit
def test_fixtures_directory_and_files(
    fixtures_dir: Path,
    sample_job_path: Path,
    sample_job_response_path: Path,
) -> None:
    """Verifies that the fixtures directory and sample files exist."""
    assert fixtures_dir.is_dir(), "fixtures directory must exist"
    assert sample_job_path.is_file(), "sample_job.txt must exist"
    assert sample_job_response_path.is_file(), "sample_job_response.json must exist"


@pytest.mark.unit
def test_sample_job_content(sample_job_text: str) -> None:
    """Verifies that sample_job.txt contains realistic, non-empty text."""
    assert len(sample_job_text.strip()) > 100, "sample_job.txt must contain descriptive text"
    assert "Python" in sample_job_text, "sample_job.txt should reference required skills"
    assert "Senior Python Engineer" in sample_job_text


@pytest.mark.unit
def test_sample_job_response_conforms_to_production_schema(
    sample_job_dict: dict[str, Any],
) -> None:
    """
    Verifies that sample_job_response.json conforms strictly to the
    production schemas/job_schema.json without any modification to the schema.
    """
    schema_path = Path("schemas/job_schema.json")
    assert schema_path.is_file(), "schemas/job_schema.json must exist in project"

    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    # Must validate without raising jsonschema.exceptions.ValidationError
    validate(instance=sample_job_dict, schema=schema)

    # Check that all 16 required fields are present
    required_fields = schema.get("required", [])
    assert len(required_fields) == 16, f"Expected 16 required fields, found {len(required_fields)}"
    for field in required_fields:
        assert field in sample_job_dict, f"Missing required field: {field}"


@pytest.mark.unit
def test_mock_env_vars_fixture(mock_env_vars: None) -> None:
    """Verifies that mock_env_vars sets dummy keys in the environment."""
    import os

    assert os.getenv("LLM_PROVIDER") == "GEMINI"
    assert os.getenv("GEMINI_API_KEY") == "mock-gemini-key-test-12345"
    assert os.getenv("OPENAI_API_KEY") == "mock-openai-key-test-12345"


@pytest.mark.unit
def test_mock_llm_client_returns_synthetic_response(
    mock_llm_client: MagicMock,
    sample_job_json_str: str,
) -> None:
    """Verifies that mock_llm_client returns pre-configured response without network."""
    result = mock_llm_client.generate("Test prompt")
    assert result == sample_job_json_str
    mock_llm_client.generate.assert_called_once_with("Test prompt")


@pytest.mark.unit
def test_mock_llm_client_with_markdown(
    mock_llm_client_with_markdown: MagicMock,
) -> None:
    """Verifies that the markdown-wrapped mock LLM client returns fenced text."""
    result = mock_llm_client_with_markdown.generate("Test prompt")
    assert result.startswith("```json\n")
    assert result.endswith("\n```")


@pytest.mark.unit
def test_safety_guard_blocks_unmocked_live_llm_call(mock_env_vars: None) -> None:
    """
    Verifies that any unmocked call to LLMClient.generate is intercepted by
    guard_against_live_llm_calls and raises RuntimeError instead of calling the network.
    """
    from config import Settings
    from modules.llm_client import LLMClient

    settings = Settings()
    client = LLMClient(settings)

    with pytest.raises(RuntimeError) as exc_info:
        client.generate("Should be blocked")

    assert "CRITICAL SAFETY VIOLATION" in str(exc_info.value)
