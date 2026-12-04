"""
test_cleaner.py

Unit tests for LLM response cleaning utilities in cleaner.py.
Validates markdown fence removal (including uppercase/lowercase JSON tags),
pure JSON preservation, and edge cases.
"""

from __future__ import annotations

import json
import pytest
from cleaner import clean_llm_response, ResponseCleaner


@pytest.mark.unit
def test_clean_response_with_lowercase_json_code_fence() -> None:
    """Verifies that ```json ... ``` lowercase markdown block is properly stripped."""
    raw = '```json\n{\n    "job_title": "Software Engineer"\n}\n```'
    cleaned = clean_llm_response(raw)

    assert not cleaned.startswith("```")
    assert not cleaned.endswith("```")
    parsed = json.loads(cleaned)
    assert parsed["job_title"] == "Software Engineer"


@pytest.mark.unit
def test_clean_response_with_uppercase_json_code_fence() -> None:
    """Verifies that ```JSON ... ``` uppercase markdown block is properly stripped."""
    raw = '```JSON\n{\n    "job_title": "Lead Architect"\n}\n```'
    cleaned = clean_llm_response(raw)

    assert not cleaned.startswith("```")
    assert not cleaned.endswith("```")
    parsed = json.loads(cleaned)
    assert parsed["job_title"] == "Lead Architect"


@pytest.mark.unit
def test_clean_response_with_mixed_case_json_code_fence() -> None:
    """Verifies that ```Json ... ``` mixed-case markdown block is properly stripped."""
    raw = '```Json\n{\n    "job_title": "DevOps Engineer"\n}\n```'
    cleaned = clean_llm_response(raw)

    assert not cleaned.startswith("```")
    assert not cleaned.endswith("```")
    parsed = json.loads(cleaned)
    assert parsed["job_title"] == "DevOps Engineer"


@pytest.mark.unit
def test_clean_response_with_generic_code_fence() -> None:
    """Verifies that ``` ... ``` markdown block without 'json' tag is properly stripped."""
    raw = '```\n{\n    "job_title": "Data Engineer"\n}\n```'
    cleaned = clean_llm_response(raw)

    assert not cleaned.startswith("```")
    assert not cleaned.endswith("```")
    parsed = json.loads(cleaned)
    assert parsed["job_title"] == "Data Engineer"


@pytest.mark.unit
def test_clean_response_with_pure_json() -> None:
    """Verifies that pure JSON without markdown fences is preserved unchanged."""
    raw = '{\n    "job_title": "Cloud Architect",\n    "skills": ["AWS", "Terraform"]\n}'
    cleaned = clean_llm_response(raw)

    assert cleaned == raw
    parsed = json.loads(cleaned)
    assert parsed["job_title"] == "Cloud Architect"
    assert parsed["skills"] == ["AWS", "Terraform"]


@pytest.mark.unit
def test_clean_response_with_surrounding_whitespace() -> None:
    """Verifies that extra whitespace around markdown fences is handled properly."""
    raw = '   \n\n```json\n{"company": "Globant"}\n```\n\n   '
    cleaned = clean_llm_response(raw)

    parsed = json.loads(cleaned)
    assert parsed["company"] == "Globant"


@pytest.mark.unit
def test_clean_response_empty_and_none() -> None:
    """Verifies handling of empty, None, and whitespace-only inputs."""
    assert clean_llm_response("") == ""
    assert clean_llm_response(None) == ""
    assert clean_llm_response("    \n\t   ") == ""


@pytest.mark.unit
def test_clean_response_preserves_internal_json_structure() -> None:
    """Verifies that complex nested JSON structures are not altered or corrupted."""
    complex_json = {
        "profile": {
            "full_name": "Jane Doe",
            "roles": ["Engineer", "Lead"]
        },
        "experience": [
            {
                "company": "Tech Corp",
                "responsibilities": ["Design `APIs`", "Manage DBs"]
            }
        ]
    }
    raw = f"```json\n{json.dumps(complex_json, indent=4)}\n```"
    cleaned = clean_llm_response(raw)

    parsed = json.loads(cleaned)
    assert parsed == complex_json


@pytest.mark.unit
def test_response_cleaner_class_interface() -> None:
    """Verifies that ResponseCleaner.clean static method delegates correctly."""
    raw = '```json\n{"status": "ok"}\n```'
    assert ResponseCleaner.clean(raw) == '{"status": "ok"}'
    assert ResponseCleaner.clean("") == ""
    assert ResponseCleaner.clean(None) == ""
