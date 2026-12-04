"""
cleaner.py

Response cleaning utilities for LLM outputs in ResumeAI Pipeline.
Removes markdown code fences and cleans structured JSON responses.
"""

from __future__ import annotations


def clean_llm_response(response: str | None) -> str:
    """
    Removes Markdown code fences from LLM responses (e.g. ```json ... ``` or ```JSON ... ```).

    Parameters
    ----------
    response : str | None
        Raw string output from the LLM.

    Returns
    -------
    str
        Sanitized string containing the raw JSON content without markdown wrapper.
        Returns an empty string if input is None, empty, or whitespace-only.
    """
    if not response:
        return ""

    text = response.strip()

    if text.startswith("```"):
        if text[:7].lower() == "```json":
            text = text[7:]
        else:
            text = text[3:]

    if text.endswith("```"):
        text = text[:-3]

    return text.strip()


class ResponseCleaner:
    """
    Class-based interface for LLM response cleaning.
    """

    @staticmethod
    def clean(response: str | None) -> str:
        """Sanitizes LLM response string by delegating to clean_llm_response."""
        return clean_llm_response(response)
