"""
test_validator.py

Unit tests for SchemaValidator (and JsonValidator alias) in modules/validator.py.
Validates loading, schema checking against job and resume schemas,
missing required fields, invalid types, and error handling.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from modules.validator import SchemaValidator, JsonValidator


@pytest.fixture
def job_schema_path() -> Path:
    """Returns the path to the production job JSON schema."""
    return Path(__file__).resolve().parent.parent.parent / "schemas" / "job_schema.json"


@pytest.fixture
def resume_schema_path() -> Path:
    """Returns the path to the production resume JSON schema."""
    return Path(__file__).resolve().parent.parent.parent / "schemas" / "resume_schema.json"


@pytest.mark.unit
def test_validator_backward_compatibility_alias() -> None:
    """Verifies that JsonValidator is an exact alias for SchemaValidator."""
    assert JsonValidator is SchemaValidator


@pytest.mark.unit
def test_validator_init_with_valid_schema(job_schema_path: Path, resume_schema_path: Path) -> None:
    """Verifies successful initialization with production schemas."""
    job_val = SchemaValidator(job_schema_path)
    assert job_val.schema_path == job_schema_path
    assert isinstance(job_val.schema, dict)

    resume_val = SchemaValidator(resume_schema_path)
    assert resume_val.schema_path == resume_schema_path
    assert isinstance(resume_val.schema, dict)


@pytest.mark.unit
def test_validator_init_nonexistent_schema_raises_filenotfound(tmp_path: Path) -> None:
    """Verifies that missing schema path raises FileNotFoundError."""
    missing = tmp_path / "nonexistent_schema.json"
    with pytest.raises(FileNotFoundError, match="Schema not found"):
        SchemaValidator(missing)


@pytest.mark.unit
def test_validator_valid_job_document_returns_true(
    job_schema_path: Path,
    sample_job_dict: dict[str, Any],
) -> None:
    """Verifies that a conformant job dictionary validates to True."""
    validator = SchemaValidator(job_schema_path)
    assert validator.validate(sample_job_dict) is True


@pytest.mark.unit
def test_validator_valid_resume_document_returns_true(
    resume_schema_path: Path,
    sample_resume_dict: dict[str, Any],
) -> None:
    """Verifies that a conformant resume dictionary validates to True."""
    validator = SchemaValidator(resume_schema_path)
    assert validator.validate(sample_resume_dict) is True


@pytest.mark.unit
def test_validator_missing_required_property_raises_value_error(
    job_schema_path: Path,
    sample_job_dict: dict[str, Any],
) -> None:
    """Verifies that omitting a required field raises ValueError."""
    validator = SchemaValidator(job_schema_path)
    invalid_data = copy.deepcopy(sample_job_dict)
    del invalid_data["job_title"]

    with pytest.raises(ValueError, match="JSON validation failed"):
        validator.validate(invalid_data)


@pytest.mark.unit
def test_validator_invalid_field_type_raises_value_error(
    job_schema_path: Path,
    sample_job_dict: dict[str, Any],
) -> None:
    """Verifies that supplying the wrong data type raises ValueError."""
    validator = SchemaValidator(job_schema_path)
    invalid_data = copy.deepcopy(sample_job_dict)
    invalid_data["required_skills"] = "Python, SQL"  # Must be an array, not string

    with pytest.raises(ValueError, match="JSON validation failed"):
        validator.validate(invalid_data)


@pytest.mark.unit
def test_validator_empty_dictionary_raises_value_error(job_schema_path: Path) -> None:
    """Verifies that an empty dictionary fails schema validation."""
    validator = SchemaValidator(job_schema_path)
    with pytest.raises(ValueError, match="JSON validation failed"):
        validator.validate({})


@pytest.mark.unit
def test_validator_custom_schema(tmp_path: Path) -> None:
    """Verifies SchemaValidator works with custom schemas created at runtime."""
    custom_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "age": {"type": "integer", "minimum": 18},
        },
        "required": ["name", "age"],
    }
    schema_file = tmp_path / "custom_schema.json"
    schema_file.write_text(json.dumps(custom_schema), encoding="utf-8")

    validator = SchemaValidator(schema_file)
    assert validator.validate({"name": "Alice", "age": 30}) is True

    with pytest.raises(ValueError, match="JSON validation failed"):
        validator.validate({"name": "Bob", "age": 15})  # Below minimum
