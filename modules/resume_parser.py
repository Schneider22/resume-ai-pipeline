"""
resume_parser.py

Main Resume Parser module for Resume AI Pipeline.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from config import Settings
from cleaner import clean_llm_response
from modules.logger import LoggerManager
from modules.prompt_builder import PromptBuilder
from modules.extractor import TextExtractor
from modules.llm_client import LLMClient
from modules.validator import JsonValidator
from modules.utils import save_json


class ResumeParser:
    """
    Parses a resume into a validated JSON structure.
    """

    def __init__(self, settings: Settings) -> None:

        self.settings = settings

        self.logger = LoggerManager(
            settings.logs_dir,
            settings.log_level
        ).get_logger()

        self.extractor = TextExtractor()

        self.prompt_builder = PromptBuilder(
            settings.resume_prompt_file,
            placeholder="{{RESUME}}",
        )

        self.llm_client = LLMClient(settings)

        self.validator = JsonValidator(
            settings.resume_schema_file
        )

    # ==================================================

    def parse(
        self,
        input_file: Path
    ) -> dict[str, Any]:
        """
        Parse a resume.

        Parameters
        ----------
        input_file : Path

        Returns
        -------
        dict
        """

        self.logger.info("Starting Resume Parser...")

        # -----------------------------------------------
        # Read Resume
        # -----------------------------------------------

        self.logger.info("Reading resume...")

        resume_text = self.extractor.extract(
            input_file
        )

        # -----------------------------------------------
        # Build Prompt
        # -----------------------------------------------

        self.logger.info("Building prompt...")

        prompt = self.prompt_builder.build(
            resume_text
        )

        # -----------------------------------------------
        # Call LLM
        # -----------------------------------------------

        self.logger.info("Calling LLM...")

        response = self.llm_client.generate(
            prompt
        )

        # -----------------------------------------------
        # Clean Markdown
        # -----------------------------------------------

        response = clean_llm_response(response)

        # -----------------------------------------------
        # Parse JSON
        # -----------------------------------------------

        self.logger.info("Parsing JSON response...")

        try:

            result = json.loads(response)

        except json.JSONDecodeError as ex:

            self.logger.error(
                "LLM returned invalid JSON."
            )

            raise ValueError(
                "Invalid JSON received from LLM."
            ) from ex

        # -----------------------------------------------
        # Validate JSON
        # -----------------------------------------------

        self.logger.info("Validating schema...")

        self.validator.validate(result)

        # -----------------------------------------------
        # Save JSON
        # -----------------------------------------------

        self.logger.info("Saving output...")

        save_json(
            self.settings.resume_output_file,
            result
        )

        self.logger.info(
            "Resume Parser completed successfully."
        )

        return result
