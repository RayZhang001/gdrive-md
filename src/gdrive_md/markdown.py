"""Markdown comparison helpers.

Google Docs changes some Markdown serialization details during import and export.
The normalization in this module is used only for comparison; transferred files are
never rewritten through it.
"""

from __future__ import annotations

import difflib
import logging
import re

_TABLE_DELIMITER = re.compile(r"^:?-+:?$")
logger = logging.getLogger(__name__)


def normalize_markdown(content: str) -> str:
    """Remove known Google Docs serialization noise from Markdown for comparison."""
    normalized: list[str] = []

    for original_line in content.splitlines():
        line = original_line.rstrip().replace(r"\#", "#")

        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            cells = ["---" if _TABLE_DELIMITER.fullmatch(cell) else cell for cell in cells]
            line = f"| {' | '.join(cells)} |"

        normalized.append(line)

    while normalized and not normalized[-1]:
        normalized.pop()

    return "\n".join(normalized) + ("\n" if normalized else "")


def markdown_diff(
    before: str,
    after: str,
    *,
    before_label: str,
    after_label: str,
    normalize: bool = True,
    context: int = 2,
) -> list[str]:
    """Return a unified Markdown diff, optionally ignoring Docs formatting noise."""
    if normalize:
        logger.debug("Normalizing both Markdown documents before comparison")
        before = normalize_markdown(before)
        after = normalize_markdown(after)

    result = list(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=before_label,
            tofile=after_label,
            n=context,
            lineterm="",
        )
    )
    logger.debug("Diff generated %d output line(s)", len(result))
    return result
