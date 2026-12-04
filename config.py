"""
config.py

Central configuration for the Resume AI Pipeline.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class Settings:
    """
    Central configuration class.

    Every module in the application obtains its configuration from this class.
    """

    def __init__(self) -> None:

        # ==================================================
        # Root Directories and Aliases
        # ==================================================

        self.root_dir = Path(__file__).resolve().parent
        self.project_root = self.root_dir  # Retrocompatible alias

        self.input_dir = self.root_dir / "input"
        self.output_dir = self.root_dir / "output"
        self.logs_dir = self.root_dir / "logs"
        self.schemas_dir = self.root_dir / "schemas"
        self.prompts_dir = self.root_dir / "prompts"
        self.data_dir = self.root_dir / "data"      # Retrocompatible alias
        self.tests_dir = self.root_dir / "tests"    # Retrocompatible alias

        # ==================================================
        # Job Parser Files
        # ==================================================

        self.job_input_file = (
            self.input_dir / "job_offer.txt"
        )

        self.job_prompt_file = (
            self.prompts_dir / "job_parser_prompt.txt"
        )

        self.job_schema_file = (
            self.schemas_dir / "job_schema.json"
        )

        self.job_output_file = (
            self.output_dir / "job_description.json"
        )

        # ==================================================
        # Resume Parser Files
        # ==================================================

        self.resume_prompt_file = (
            self.prompts_dir / "resume_parser_prompt.txt"
        )

        self.resume_schema_file = (
            self.schemas_dir / "resume_schema.json"
        )

        self.resume_output_file = (
            self.output_dir / "resume.json"
        )

        # ==================================================
        # Provider
        # ==================================================

        self.provider = os.getenv(
            "LLM_PROVIDER",
            "GEMINI"
        ).upper()

        # ==================================================
        # Gemini
        # ==================================================

        self.gemini_api_key = os.getenv(
            "GEMINI_API_KEY",
            ""
        )

        self.gemini_model = os.getenv(
            "GEMINI_MODEL",
            "gemini-2.5-flash"
        )

        # ==================================================
        # OpenAI
        # ==================================================

        self.openai_api_key = os.getenv(
            "OPENAI_API_KEY",
            ""
        )

        self.openai_model = os.getenv(
            "OPENAI_MODEL",
            "gpt-5"
        )

        # ==================================================
        # Future Providers
        # ==================================================

        self.bedrock_model = os.getenv(
            "BEDROCK_MODEL",
            ""
        )

        # ==================================================
        # Generation
        # ==================================================

        self.temperature = float(
            os.getenv(
                "TEMPERATURE",
                "0.2"
            )
        )

        self.max_tokens = int(
            os.getenv(
                "MAX_TOKENS",
                "4000"
            )
        )

        # ==================================================
        # Logging
        # ==================================================

        self.log_level = os.getenv(
            "LOG_LEVEL",
            "INFO"
        ).upper()

        # ==================================================
        # Validation
        # ==================================================

        self._validate()

    # ==================================================

    def create_directories(self) -> None:
        """
        Creates all required working directories if they do not exist.
        Must be called explicitly by execution flows, not on module import.
        """
        directories = [
            self.input_dir,
            self.output_dir,
            self.logs_dir,
            self.data_dir,
        ]

        for directory in directories:
            directory.mkdir(
                parents=True,
                exist_ok=True
            )

    # ==================================================

    def _validate(self) -> None:
        """
        Validates LLM configuration and required API keys.
        """
        supported = {
            "GEMINI",
            "OPENAI",
            "BEDROCK"
        }

        if self.provider not in supported:
            raise ValueError(
                f"Unsupported LLM provider: {self.provider}"
            )

        if (
            self.provider == "GEMINI"
            and not self.gemini_api_key
        ):
            raise ValueError(
                "GEMINI_API_KEY is not configured."
            )

        if (
            self.provider == "OPENAI"
            and not self.openai_api_key
        ):
            raise ValueError(
                "OPENAI_API_KEY is not configured."
            )

    # ==================================================

    @property
    def model(self) -> str:
        """
        Returns the active model identifier based on current provider.
        """
        if self.provider == "GEMINI":
            return self.gemini_model

        if self.provider == "OPENAI":
            return self.openai_model

        if self.provider == "BEDROCK":
            return self.bedrock_model

        raise ValueError(
            f"Unknown provider: {self.provider}"
        )

    # ==================================================

    def __repr__(self) -> str:
        return (
            f"Settings("
            f"provider='{self.provider}', "
            f"model='{self.model}', "
            f"log_level='{self.log_level}')"
        )
