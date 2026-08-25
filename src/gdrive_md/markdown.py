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
_BOLD_LABEL = re.compile(r"^\*\*[^*]+:\*\*$")
_ESCAPED_NUMBERED_LIST_MARKER = re.compile(r"^\s*\d+\\\.\s")
logger = logging.getLogger(__name__)


def _remove_backslash_hard_break(line: str) -> str:
    """Remove one trailing backslash when it is a Markdown hard-break marker."""
    trailing_backslashes = len(line) - len(line.rstrip("\\"))
    if trailing_backslashes % 2:
        return line[:-1]
    return line


def normalize_markdown(content: str) -> str:
    """Remove known Google Docs serialization noise from Markdown for comparison."""
    normalized: list[str] = []

    for original_line in content.splitlines():
        line = _remove_backslash_hard_break(original_line.rstrip()).replace(r"\#", "#")
        if not _ESCAPED_NUMBERED_LIST_MARKER.match(line):
            line = line.replace(r"\.", ".")

        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            cells = ["---" if _TABLE_DELIMITER.fullmatch(cell) else cell for cell in cells]
            line = f"| {' | '.join(cells)} |"

        if normalized and line and _BOLD_LABEL.fullmatch(normalized[-1]):
            normalized[-1] = f"{normalized[-1]} {line}"
        else:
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
