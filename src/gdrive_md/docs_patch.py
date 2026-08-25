"""Structural Google Docs diffing and revision-preserving patch operations."""

from __future__ import annotations

import difflib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from gdrive_md.google_api import DocsClient

logger = logging.getLogger(__name__)


class PatchError(RuntimeError):
    """Raised when a document cannot be patched safely."""


_PARAGRAPH_STYLE_FIELDS = {
    "namedStyleType",
    "alignment",
    "lineSpacing",
    "direction",
    "spacingMode",
    "spaceAbove",
    "spaceBelow",
    "borderTop",
    "borderBottom",
    "borderLeft",
    "borderRight",
    "borderBetween",
    "indentFirstLine",
    "indentStart",
    "indentEnd",
    "keepLinesTogether",
    "keepWithNext",
    "avoidWidowAndOrphan",
    "pageBreakBefore",
}
_TEXT_STYLE_FIELDS = {
    "bold",
    "italic",
    "underline",
    "strikethrough",
    "smallCaps",
    "backgroundColor",
    "foregroundColor",
    "fontSize",
    "weightedFontFamily",
    "baselineOffset",
    "link",
}
_CELL_STYLE_FIELDS = {
    "backgroundColor",
    "paddingLeft",
    "paddingRight",
    "paddingTop",
    "paddingBottom",
    "contentAlignment",
}
_RESET_TEXT_STYLE = {
    "bold": False,
    "italic": False,
    "underline": False,
    "strikethrough": False,
    "smallCaps": False,
    "baselineOffset": "NONE",
}
_RESET_TEXT_FIELDS = ",".join(sorted(_TEXT_STYLE_FIELDS))


def utf16_length(value: str) -> int:
    """Return the number of UTF-16 code units used by Google Docs indexes."""
    return len(value.encode("utf-16-le")) // 2


def _filtered(value: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key in allowed}


def _field_mask(value: dict[str, Any]) -> str:
    return ",".join(value)


def _paragraph_text(paragraph: dict[str, Any]) -> str:
    parts: list[str] = []
    for element in paragraph.get("elements", []):
        if "textRun" not in element:
            raise PatchError(
                "Inline images, equations, and non-text paragraph elements are unsupported"
            )
        parts.append(element["textRun"].get("content", ""))
    return "".join(parts)


def _is_blank_paragraph(block: Block) -> bool:
    return block.kind == "paragraph" and _paragraph_text(block.data) == "\n"


def _list_signature(document: dict[str, Any], paragraph: dict[str, Any]) -> dict[str, Any] | None:
    bullet = paragraph.get("bullet")
    if not bullet:
        return None
    nesting_level = bullet.get("nestingLevel", 0)
    list_data = document.get("lists", {}).get(bullet.get("listId"), {})
    levels = list_data.get("listProperties", {}).get("nestingLevels", [])
    level = levels[nesting_level] if nesting_level < len(levels) else {}
    return {
        "nestingLevel": nesting_level,
        "glyphSymbol": level.get("glyphSymbol"),
        "glyphType": level.get("glyphType"),
        "glyphFormat": level.get("glyphFormat"),
    }


def _text_runs_signature(paragraph: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for element in paragraph.get("elements", []):
        text_run = element.get("textRun")
        if text_run is None:
            result.append({"unsupported": sorted(element)})
            continue
        result.append(
            {
                "content": text_run.get("content", ""),
                "style": _filtered(text_run.get("textStyle", {}), _TEXT_STYLE_FIELDS),
            }
        )
    return result


def _paragraph_signature(document: dict[str, Any], paragraph: dict[str, Any]) -> dict[str, Any]:
    style = _filtered(paragraph.get("paragraphStyle", {}), _PARAGRAPH_STYLE_FIELDS)
    if style.get("lineSpacing") == 100:
        style.pop("lineSpacing")
    return {
        "kind": "paragraph",
        "style": style,
        "bullet": _list_signature(document, paragraph),
        "runs": _text_runs_signature(paragraph),
    }


def _table_signature(document: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for row in table.get("tableRows", []):
        cells: list[list[dict[str, Any]]] = []
        for cell in row.get("tableCells", []):
            cell_blocks: list[dict[str, Any]] = []
            for content in cell.get("content", []):
                if "paragraph" not in content:
                    cell_blocks.append({"unsupported": sorted(content)})
                else:
                    cell_blocks.append(_paragraph_signature(document, content["paragraph"]))
            cells.append(cell_blocks)
        rows.append(
            {"header": row.get("tableRowStyle", {}).get("tableHeader", False), "cells": cells}
        )
    return {"kind": "table", "rows": rows}


@dataclass(frozen=True)
class Block:
    kind: str
    start: int
    end: int
    data: dict[str, Any]
    signature: str


def document_blocks(document: dict[str, Any]) -> list[Block]:
    """Return supported top-level body blocks, excluding the initial section marker."""
    result: list[Block] = []
    for element in document.get("body", {}).get("content", []):
        if "sectionBreak" in element and element.get("startIndex") is None:
            continue
        if "paragraph" in element:
            kind = "paragraph"
            data = element["paragraph"]
            signature = _paragraph_signature(document, data)
        elif "table" in element:
            kind = "table"
            data = element["table"]
            signature = _table_signature(document, data)
        else:
            raise PatchError(
                "Top-level section breaks, tables of contents, and unsupported objects "
                "cannot be patched"
            )
        result.append(
            Block(
                kind=kind,
                start=element["startIndex"],
                end=element["endIndex"],
                data=data,
                signature=json.dumps(signature, sort_keys=True, separators=(",", ":")),
            )
        )
    return result


@dataclass
class PatchRegion:
    target_start: int
    target_end: int
    source_start: int
    source_end: int

    def summary(self, target: list[Block], source: list[Block]) -> str:
        old_kinds = ", ".join(block.kind for block in target[self.target_start : self.target_end])
        new_kinds = ", ".join(block.kind for block in source[self.source_start : self.source_end])
        return (
            f"target blocks {self.target_start}:{self.target_end} [{old_kinds or 'nothing'}] "
            f"→ source blocks {self.source_start}:{self.source_end} [{new_kinds or 'nothing'}]"
        )


def _contains_table(blocks: list[Block], start: int, end: int) -> bool:
    return any(block.kind == "table" for block in blocks[start:end])


def plan_regions(target: list[Block], source: list[Block]) -> list[PatchRegion]:
    """Plan block-level replacements and include paragraph anchors around tables."""
    matcher = difflib.SequenceMatcher(
        a=[block.signature for block in target],
        b=[block.signature for block in source],
        autojunk=False,
    )
    regions = [
        PatchRegion(i1, i2, j1, j2)
        for operation, i1, i2, j1, j2 in matcher.get_opcodes()
        if operation != "equal"
    ]

    for region in regions:
        has_table = _contains_table(
            target, region.target_start, region.target_end
        ) or _contains_table(source, region.source_start, region.source_end)
        if not has_table:
            continue
        if region.target_start == 0 or region.source_start == 0:
            raise PatchError("A changed table requires a preceding paragraph anchor")
        region.target_start -= 1
        region.source_start -= 1
        if region.target_end < len(target) and _is_blank_paragraph(target[region.target_end]):
            region.target_end += 1
        if region.source_end < len(source) and _is_blank_paragraph(source[region.source_end]):
            region.source_end += 1

    regions.sort(key=lambda item: (item.target_start, item.source_start))
    merged: list[PatchRegion] = []
    for region in regions:
        if (
            merged
            and region.target_start <= merged[-1].target_end
            and region.source_start <= merged[-1].source_end
        ):
            previous = merged[-1]
            previous.target_end = max(previous.target_end, region.target_end)
            previous.source_end = max(previous.source_end, region.source_end)
        else:
            merged.append(region)
    return merged


def _bullet_preset(document: dict[str, Any], paragraph: dict[str, Any]) -> str:
    signature = _list_signature(document, paragraph) or {}
    if signature.get("nestingLevel", 0) != 0:
        raise PatchError("Nested lists are not yet supported by structural patching")
    if signature.get("glyphSymbol"):
        return "BULLET_DISC_CIRCLE_SQUARE"
    return "NUMBERED_DECIMAL_ALPHA_ROMAN"


def _paragraph_requests(
    document: dict[str, Any],
    paragraph: dict[str, Any],
    *,
    start: int,
    inserted_text: str,
) -> list[dict[str, Any]]:
    length = utf16_length(inserted_text)
    end = start + length
    requests: list[dict[str, Any]] = []

    if paragraph.get("bullet"):
        requests.append(
            {
                "createParagraphBullets": {
                    "range": {"startIndex": start, "endIndex": end},
                    "bulletPreset": _bullet_preset(document, paragraph),
                }
            }
        )

    paragraph_style = _filtered(paragraph.get("paragraphStyle", {}), _PARAGRAPH_STYLE_FIELDS)
    if paragraph_style:
        requests.append(
            {
                "updateParagraphStyle": {
                    "range": {"startIndex": start, "endIndex": end},
                    "paragraphStyle": paragraph_style,
                    "fields": _field_mask(paragraph_style),
                }
            }
        )

    visible_end = end
    if visible_end > start:
        requests.append(
            {
                "updateTextStyle": {
                    "range": {"startIndex": start, "endIndex": visible_end},
                    "textStyle": _RESET_TEXT_STYLE,
                    "fields": _RESET_TEXT_FIELDS,
                }
            }
        )

    offset = 0
    for element in paragraph.get("elements", []):
        text_run = element.get("textRun")
        if text_run is None:
            raise PatchError("Only text runs are supported in changed paragraphs")
        content = text_run.get("content", "")
        run_length = utf16_length(content)
        style = _filtered(text_run.get("textStyle", {}), _TEXT_STYLE_FIELDS)
        style_end = start + offset + run_length
        if style_end > start + offset:
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {"startIndex": start + offset, "endIndex": style_end},
                        "textStyle": style or _RESET_TEXT_STYLE,
                        "fields": _field_mask(style) if style else _RESET_TEXT_FIELDS,
                    }
                }
            )
        offset += run_length

    return requests


@dataclass
class _ParagraphInsertion:
    block: Block
    text: str
    start_offset: int = 0


@dataclass
class _TableInsertion:
    block: Block
    marker: str


def _build_insertions(
    source_blocks: list[Block],
) -> tuple[str, list[_ParagraphInsertion], list[_TableInsertion]]:
    paragraphs: list[_ParagraphInsertion] = []
    tables: list[_TableInsertion] = []
    skip_next_blank = False

    for block in source_blocks:
        if skip_next_blank and _is_blank_paragraph(block):
            skip_next_blank = False
            continue
        skip_next_blank = False
        if block.kind == "paragraph":
            paragraphs.append(_ParagraphInsertion(block=block, text=_paragraph_text(block.data)))
            continue

        if not paragraphs or not paragraphs[-1].text.endswith("\n"):
            raise PatchError("A table must follow a paragraph in a changed region")
        marker = f"GDRIVE_MD_TABLE_{uuid.uuid4().hex}"
        previous = paragraphs[-1]
        previous.text = f"{previous.text[:-1]}{marker}\n"
        tables.append(_TableInsertion(block=block, marker=marker))
        skip_next_blank = True

    offset = 0
    pieces: list[str] = []
    for paragraph in paragraphs:
        paragraph.start_offset = offset
        pieces.append(paragraph.text)
        offset += utf16_length(paragraph.text)
    return "".join(pieces), paragraphs, tables


def _find_text(document: dict[str, Any], needle: str) -> int:
    matches: list[int] = []

    def inspect(elements: list[dict[str, Any]]) -> None:
        for structural in elements:
            paragraph = structural.get("paragraph")
            if paragraph:
                for element in paragraph.get("elements", []):
                    text_run = element.get("textRun")
                    if not text_run:
                        continue
                    content = text_run.get("content", "")
                    character_offset = content.find(needle)
                    if character_offset >= 0:
                        prefix = content[:character_offset]
                        matches.append(element["startIndex"] + utf16_length(prefix))
            table = structural.get("table")
            if table:
                for row in table.get("tableRows", []):
                    for cell in row.get("tableCells", []):
                        inspect(cell.get("content", []))

    inspect(document.get("body", {}).get("content", []))
    if len(matches) != 1:
        raise PatchError(f"Expected one structural marker, found {len(matches)}")
    return matches[0]


def _table_at(document: dict[str, Any], start: int) -> dict[str, Any]:
    for element in document.get("body", {}).get("content", []):
        if element.get("startIndex") == start and "table" in element:
            return element
    raise PatchError(f"Unable to locate inserted table at document index {start}")


def _validate_table(table: dict[str, Any]) -> tuple[int, int]:
    rows = table.get("tableRows", [])
    if not rows:
        raise PatchError("Empty tables are unsupported")
    columns = len(rows[0].get("tableCells", []))
    if not columns or any(len(row.get("tableCells", [])) != columns for row in rows):
        raise PatchError("Irregular tables are unsupported")
    for row in rows:
        for cell in row.get("tableCells", []):
            style = cell.get("tableCellStyle", {})
            if style.get("rowSpan", 1) != 1 or style.get("columnSpan", 1) != 1:
                raise PatchError("Merged table cells are unsupported")
            content = cell.get("content", [])
            if len(content) != 1 or "paragraph" not in content[0]:
                raise PatchError("Only one paragraph per table cell is currently supported")
            _paragraph_text(content[0]["paragraph"])
    return len(rows), columns


class StructuralPatcher:
    """Apply planned block replacements with localized Google Docs operations."""

    def __init__(
        self,
        client: DocsClient,
        *,
        target_document_id: str,
        source_document: dict[str, Any],
    ) -> None:
        self.client = client
        self.target_document_id = target_document_id
        self.source_document = source_document
        self.source_blocks = document_blocks(source_document)

    def apply(self, regions: list[PatchRegion]) -> None:
        for region in reversed(regions):
            self._apply_region(region)

        current = self.client.get_document(self.target_document_id)
        current_signatures = [block.signature for block in document_blocks(current)]
        source_signatures = [block.signature for block in self.source_blocks]
        if current_signatures != source_signatures:
            matcher = difflib.SequenceMatcher(
                a=current_signatures, b=source_signatures, autojunk=False
            )
            remaining = sum(1 for operation, *_ in matcher.get_opcodes() if operation != "equal")
            raise PatchError(
                f"Patch requests completed, but {remaining} structural difference region(s) remain"
            )

    def _apply_region(self, region: PatchRegion) -> None:
        current = self.client.get_document(self.target_document_id)
        target_blocks = document_blocks(current)
        if region.target_start >= len(target_blocks):
            raise PatchError("Appending after the final document block is not yet supported")
        if region.target_end >= len(target_blocks):
            raise PatchError("Replacing the final required document paragraph is not supported")

        insertion_index = target_blocks[region.target_start].start
        if target_blocks[region.target_start].kind != "paragraph":
            raise PatchError("A changed region must begin at a paragraph anchor")

        selected_source = self.source_blocks[region.source_start : region.source_end]
        inserted_text, paragraphs, tables = _build_insertions(selected_source)

        requests: list[dict[str, Any]] = []
        if region.target_end > region.target_start:
            requests.append(
                {
                    "deleteContentRange": {
                        "range": {
                            "startIndex": insertion_index,
                            "endIndex": target_blocks[region.target_end - 1].end,
                        }
                    }
                }
            )

        if not inserted_text:
            if not requests:
                raise PatchError("The planned region contains no content change")
            logger.info("Applying localized block deletion at index %d", insertion_index)
            self.client.batch_update(
                self.target_document_id,
                requests,
                revision_id=current["revisionId"],
            )
            return

        requests.append(
            {"insertText": {"location": {"index": insertion_index}, "text": inserted_text}}
        )
        inserted_end = insertion_index + utf16_length(inserted_text)
        requests.append(
            {
                "deleteParagraphBullets": {
                    "range": {"startIndex": insertion_index, "endIndex": inserted_end}
                }
            }
        )
        for paragraph in paragraphs:
            requests.extend(
                _paragraph_requests(
                    self.source_document,
                    paragraph.block.data,
                    start=insertion_index + paragraph.start_offset,
                    inserted_text=paragraph.text,
                )
            )

        logger.info("Applying localized paragraph patch at index %d", insertion_index)
        self.client.batch_update(
            self.target_document_id,
            requests,
            revision_id=current["revisionId"],
        )

        for table in tables:
            self._replace_marker_with_table(table)

    def _replace_marker_with_table(self, insertion: _TableInsertion) -> None:
        rows, columns = _validate_table(insertion.block.data)
        current = self.client.get_document(self.target_document_id)
        marker_index = _find_text(current, insertion.marker)
        requests = [
            {
                "deleteContentRange": {
                    "range": {
                        "startIndex": marker_index,
                        "endIndex": marker_index + utf16_length(insertion.marker),
                    }
                }
            },
            {
                "insertTable": {
                    "rows": rows,
                    "columns": columns,
                    "location": {"index": marker_index},
                }
            },
        ]
        logger.info("Inserting a %dx%d table at index %d", rows, columns, marker_index)
        self.client.batch_update(
            self.target_document_id,
            requests,
            revision_id=current["revisionId"],
        )
        self._populate_table(insertion.block.data, marker_index + 1)

    def _populate_table(self, source_table: dict[str, Any], table_start: int) -> None:
        current = self.client.get_document(self.target_document_id)
        target_element = _table_at(current, table_start)
        target_table = target_element["table"]
        source_rows = source_table["tableRows"]
        target_rows = target_table["tableRows"]

        insert_requests: list[dict[str, Any]] = []
        for row_index in reversed(range(len(source_rows))):
            for column_index in reversed(range(len(source_rows[row_index]["tableCells"]))):
                source_cell = source_rows[row_index]["tableCells"][column_index]
                target_cell = target_rows[row_index]["tableCells"][column_index]
                paragraph = source_cell["content"][0]["paragraph"]
                content = _paragraph_text(paragraph)
                text = content[:-1] if content.endswith("\n") else content
                if text:
                    location = target_cell["content"][0]["startIndex"]
                    insert_requests.append(
                        {"insertText": {"location": {"index": location}, "text": text}}
                    )

        if insert_requests:
            self.client.batch_update(
                self.target_document_id,
                insert_requests,
                revision_id=current["revisionId"],
            )

        current = self.client.get_document(self.target_document_id)
        target_table = _table_at(current, table_start)["table"]
        style_requests: list[dict[str, Any]] = []
        header_rows = 0
        for row_index, (source_row, target_row) in enumerate(
            zip(source_rows, target_table["tableRows"], strict=True)
        ):
            if source_row.get("tableRowStyle", {}).get("tableHeader", False):
                header_rows += 1
            for column_index, (source_cell, target_cell) in enumerate(
                zip(source_row["tableCells"], target_row["tableCells"], strict=True)
            ):
                source_paragraph = source_cell["content"][0]["paragraph"]
                target_paragraph_element = target_cell["content"][0]
                target_paragraph = target_paragraph_element["paragraph"]
                target_text = _paragraph_text(target_paragraph)
                style_requests.extend(
                    _paragraph_requests(
                        self.source_document,
                        source_paragraph,
                        start=target_paragraph_element["startIndex"],
                        inserted_text=target_text,
                    )
                )
                cell_style = _filtered(source_cell.get("tableCellStyle", {}), _CELL_STYLE_FIELDS)
                if cell_style:
                    style_requests.append(
                        {
                            "updateTableCellStyle": {
                                "tableRange": {
                                    "tableCellLocation": {
                                        "tableStartLocation": {"index": table_start},
                                        "rowIndex": row_index,
                                        "columnIndex": column_index,
                                    },
                                    "rowSpan": 1,
                                    "columnSpan": 1,
                                },
                                "tableCellStyle": cell_style,
                                "fields": _field_mask(cell_style),
                            }
                        }
                    )

        if header_rows:
            style_requests.append(
                {
                    "pinTableHeaderRows": {
                        "tableStartLocation": {"index": table_start},
                        "pinnedHeaderRowsCount": header_rows,
                    }
                }
            )
        if style_requests:
            self.client.batch_update(
                self.target_document_id,
                style_requests,
                revision_id=current["revisionId"],
            )


def build_plan(
    target_document: dict[str, Any], source_document: dict[str, Any]
) -> tuple[list[Block], list[Block], list[PatchRegion]]:
    target = document_blocks(target_document)
    source = document_blocks(source_document)
    return target, source, plan_regions(target, source)
