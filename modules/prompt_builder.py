"""
prompt_builder.py

Builds the final prompt that will be sent to the LLM.
"""

from __future__ import annotations

from pathlib import Path

from modules.utils import read_text_file


class PromptBuilder:
    """
    Builds prompts from template files.

    Replaces a configurable placeholder with extracted content.
    Defaults to {{JOB_DESCRIPTION}} for backward compatibility with JobParser.
    """

    DEFAULT_PLACEHOLDER = "{{JOB_DESCRIPTION}}"
    PLACEHOLDER = DEFAULT_PLACEHOLDER  # Class-level backward compatibility

    def __init__(
        self,
        prompt_file: Path,
        placeholder: str = DEFAULT_PLACEHOLDER,
    ) -> None:
        self.prompt_file = prompt_file
        self.placeholder = placeholder

    def build(self, content: str) -> str:
        """
        Build the final prompt by replacing the configured placeholder with content.

        Parameters
        ----------
        content : str
            Extracted text to insert into the prompt template.

        Returns
        -------
        str
            Final prompt ready to send to the LLM.

        Raises
        ------
        ValueError
            If the configured placeholder is not found in the prompt template.
        """
        template = read_text_file(self.prompt_file)

        if self.placeholder not in template:
            raise ValueError(
                f"Placeholder '{self.placeholder}' was not found in the prompt template."
            )

        sanitized_content = content.strip() if content else ""
        return template.replace(
            self.placeholder,
            sanitized_content,
        )
