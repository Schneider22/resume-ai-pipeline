"""
conftest.py

Shared Pytest fixtures, mock definitions, and environment controls for ResumeAI.
Guarantees zero-cost, deterministic testing without live LLM calls,
and strict filesystem and logger isolation across test executions.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Generator
from unittest.mock import MagicMock

import pytest


@pytest.fixture(scope="session")
def tests_root() -> Path:
    """Returns the tests root directory."""
    return Path(__file__).resolve().parent


@pytest.fixture(scope="session")
def fixtures_dir(tests_root: Path) -> Path:
    """Returns the fixtures directory containing synthetic test data."""
    return tests_root / "fixtures"


@pytest.fixture(scope="session")
def sample_job_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic job description fixture."""
    return fixtures_dir / "sample_job.txt"


@pytest.fixture(scope="session")
def sample_job_text(sample_job_path: Path) -> str:
    """Reads and returns the synthetic job description text."""
    return sample_job_path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def sample_job_response_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic structured job JSON fixture."""
    return fixtures_dir / "sample_job_response.json"


@pytest.fixture(scope="session")
def sample_job_json_str(sample_job_response_path: Path) -> str:
    """Reads and returns the synthetic job JSON string."""
    return sample_job_response_path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def sample_job_dict(sample_job_json_str: str) -> dict[str, Any]:
    """Parses and returns the synthetic job response dictionary."""
    return json.loads(sample_job_json_str)


@pytest.fixture(scope="session")
def sample_resume_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic resume text fixture."""
    return fixtures_dir / "sample_resume.txt"


@pytest.fixture(scope="session")
def sample_resume_text(sample_resume_path: Path) -> str:
    """Reads and returns the synthetic resume text."""
    return sample_resume_path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def sample_resume_response_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic structured resume JSON fixture."""
    return fixtures_dir / "sample_resume_response.json"


@pytest.fixture(scope="session")
def sample_resume_json_str(sample_resume_response_path: Path) -> str:
    """Reads and returns the synthetic resume JSON string."""
    return sample_resume_response_path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def sample_resume_dict(sample_resume_json_str: str) -> dict[str, Any]:
    """Parses and returns the synthetic resume response dictionary."""
    return json.loads(sample_resume_json_str)


@pytest.fixture(scope="session")
def sample_docx_tables_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic DOCX fixture with tables."""
    return fixtures_dir / "sample_docx_tables.docx"


@pytest.fixture(scope="session")
def sample_scanned_pdf_path(fixtures_dir: Path) -> Path:
    """Returns the path to the synthetic image-only scanned PDF fixture."""
    return fixtures_dir / "sample_scanned_page.pdf"


@pytest.fixture
def mock_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Sets fake environment variables to allow Settings initialization
    in isolated environments without requiring live API keys.
    """
    monkeypatch.setenv("LLM_PROVIDER", "GEMINI")
    monkeypatch.setenv("GEMINI_API_KEY", "mock-gemini-key-test-12345")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai-key-test-12345")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5")
    monkeypatch.setenv("TEMPERATURE", "0.2")
    monkeypatch.setenv("MAX_TOKENS", "4000")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")


@pytest.fixture
def mock_llm_client(sample_job_json_str: str) -> MagicMock:
    """
    Provides a pre-configured mock of LLMClient that returns the synthetic
    job JSON string without making any network calls.
    """
    mock = MagicMock()
    mock.provider = "MOCK"
    mock.generate.return_value = sample_job_json_str
    return mock


@pytest.fixture
def mock_llm_client_with_markdown(sample_job_json_str: str) -> MagicMock:
    """
    Provides a mock LLMClient that returns the JSON wrapped inside
    markdown code fences (```json ... ```) to test sanitization.
    """
    mock = MagicMock()
    mock.provider = "MOCK"
    mock.generate.return_value = f"```json\n{sample_job_json_str}\n```"
    return mock


@pytest.fixture
def mock_resume_llm_client(sample_resume_json_str: str) -> MagicMock:
    """
    Provides a pre-configured mock of LLMClient that returns the synthetic
    resume JSON string without making any network calls.
    """
    mock = MagicMock()
    mock.provider = "MOCK"
    mock.generate.return_value = sample_resume_json_str
    return mock


@pytest.fixture
def mock_resume_llm_client_with_markdown(sample_resume_json_str: str) -> MagicMock:
    """
    Provides a mock LLMClient that returns the resume JSON wrapped inside
    markdown code fences (```json ... ```) to test sanitization.
    """
    mock = MagicMock()
    mock.provider = "MOCK"
    mock.generate.return_value = f"```json\n{sample_resume_json_str}\n```"
    return mock


@pytest.fixture(autouse=True)
def guard_against_live_llm_calls(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """
    Safety guard fixture: blocks any direct call to live LLM generation
    unless the test is explicitly marked with @pytest.mark.live.
    """
    if "live" in request.keywords:
        return

    from modules.llm_client import LLMClient

    def blocked_generate(self, prompt: str) -> str:
        raise RuntimeError(
            "CRITICAL SAFETY VIOLATION: Live LLM call was attempted during test execution! "
            "All unit and integration tests must use mock_llm_client or patched responses."
        )

    monkeypatch.setattr(LLMClient, "generate", blocked_generate)


@pytest.fixture(autouse=True)
def isolate_logging() -> Generator[None, None, None]:
    """
    Cleans and closes handlers on the shared 'ResumeAI' logger before and after each test.
    Prevents handler leakage across tests and ensures subsequent LoggerManager calls
    bind correctly to their specified test directories without writing to the project logs/ directory.
    """
    logger = logging.getLogger("ResumeAI")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    yield
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
