"""从 DOCX 按文档顺序提取段落与图片占位块。"""

import logging
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from docx import Document


logger = logging.getLogger(__name__)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

NS = {"w": W_NS, "a": A_NS, "r": R_NS}


def extract_docx_ordered_blocks(source_path: Path) -> tuple[list[dict], list[str]]:
    """
    按 Word 文档顺序返回 skeleton blocks：
    - type=text：段落文字
    - type=table：结构化表格（plain_text/markdown/structured_table_json）
    - type=image_placeholder：内嵌图片（含 image_index，与 extract_docx_images 顺序一致）
    """
    warnings: list[str] = []
    try:
        blocks = _extract_with_python_docx(source_path)
        if blocks:
            return blocks, warnings
    except Exception as exc:
        warnings.append(f"python-docx 顺序解析失败，回退 XML：{exc}")

    blocks = _extract_with_xml(source_path)
    if not blocks:
        warnings.append("未能从 DOCX 提取有序块，将使用低置信度顺序。")
    return blocks, warnings


def _extract_with_python_docx(source_path: Path) -> list[dict]:
    document = Document(str(source_path))
    blocks: list[dict] = []
    position = 0
    image_index = 0
    table_index = 0

    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        if tag == "p":
            text = _paragraph_text(child)
            embed_ids = _paragraph_embed_ids(child)
            if text:
                position += 1
                blocks.append(
                    {
                        "type": "text",
                        "text": text,
                        "heading_level": _paragraph_heading_level(child),
                        "position_order": position,
                        "position_confidence": "high",
                    }
                )
            for _ in embed_ids:
                image_index += 1
                position += 1
                blocks.append(
                    {
                        "type": "image_placeholder",
                        "image_index": image_index,
                        "position_order": position,
                        "position_confidence": "high",
                    }
                )
        elif tag == "tbl":
            table_data = _table_text_from_element(child)
            if table_data["plain_text"]:
                table_index += 1
                position += 1
                blocks.append(
                    {
                        "type": "table",
                        "table_id": f"docx-table-{table_index:03d}",
                        "title": table_data["title"],
                        "plain_text": table_data["plain_text"],
                        "markdown_table": table_data["markdown_table"],
                        "structured_table_json": table_data["structured_table_json"],
                        "position_order": position,
                        "position_confidence": "medium",
                        "allow_as_title": False,
                    }
                )

    return blocks


def _extract_with_xml(source_path: Path) -> list[dict]:
    blocks: list[dict] = []
    position = 0
    image_index = 0
    table_index = 0

    with zipfile.ZipFile(source_path) as docx_zip:
        xml_bytes = docx_zip.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = root.find("w:body", NS)
    if body is None:
        return blocks

    for child in list(body):
        tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        if tag == "p":
            text = _paragraph_text(child)
            embed_ids = _paragraph_embed_ids(child)
            if text:
                position += 1
                blocks.append(
                    {
                        "type": "text",
                        "text": text,
                        "heading_level": _paragraph_heading_level(child),
                        "position_order": position,
                        "position_confidence": "medium",
                    }
                )
            for _ in embed_ids:
                image_index += 1
                position += 1
                blocks.append(
                    {
                        "type": "image_placeholder",
                        "image_index": image_index,
                        "position_order": position,
                        "position_confidence": "medium",
                    }
                )
        elif tag == "tbl":
            table_data = _table_text_from_element(child)
            if table_data["plain_text"]:
                table_index += 1
                position += 1
                blocks.append(
                    {
                        "type": "table",
                        "table_id": f"docx-table-{table_index:03d}",
                        "title": table_data["title"],
                        "plain_text": table_data["plain_text"],
                        "markdown_table": table_data["markdown_table"],
                        "structured_table_json": table_data["structured_table_json"],
                        "position_order": position,
                        "position_confidence": "low",
                        "allow_as_title": False,
                    }
                )

    return blocks


def _paragraph_text(element) -> str:
    parts = []
    for node in element.iter():
        if node.tag.endswith("}t") and node.text:
            parts.append(node.text)
    return "".join(parts).strip()


def _paragraph_heading_level(element) -> int | None:
    style = element.find("./w:pPr/w:pStyle", NS)
    if style is None:
        return None
    value = style.attrib.get(f"{{{W_NS}}}val", "")
    match = re.search(r"(?:Heading|标题)([1-9])$", value, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _paragraph_embed_ids(element) -> list[str]:
    ids = []
    for node in element.iter():
        if node.tag.endswith("}blip"):
            embed = node.attrib.get(f"{{{R_NS}}}embed")
            if embed:
                ids.append(embed)
    return ids


def _table_text_from_element(tbl_element) -> dict[str, Any]:
    rows_grid: list[list[str]] = []
    merged_cells: list[dict[str, Any]] = []
    rows_struct: list[dict[str, Any]] = []
    image_ref_map: dict[tuple[int, int], list[str]] = {}
    active_vmerge: dict[int, dict[str, Any]] = {}
    max_col = 0

    table_rows = tbl_element.findall("./w:tr", NS)
    for row_idx, tr in enumerate(table_rows, start=1):
        row_values: list[str] = []
        row_cells: list[dict[str, Any]] = []
        col_idx = 1
        row_tc_list = tr.findall("./w:tc", NS)
        for tc in row_tc_list:
            tc_pr = tc.find("./w:tcPr", NS)
            grid_span = 1
            if tc_pr is not None:
                grid_span_node = tc_pr.find("./w:gridSpan", NS)
                if grid_span_node is not None:
                    try:
                        grid_span = max(1, int(grid_span_node.attrib.get(f"{{{W_NS}}}val", "1")))
                    except Exception:
                        grid_span = 1

            v_merge_state = None
            if tc_pr is not None:
                v_merge = tc_pr.find("./w:vMerge", NS)
                if v_merge is not None:
                    v_merge_state = v_merge.attrib.get(f"{{{W_NS}}}val", "continue") or "continue"

            raw_value = _paragraph_text(tc)
            embed_ids = _paragraph_embed_ids(tc)
            for offset in range(grid_span):
                current_col = col_idx + offset
                current_value = raw_value
                if v_merge_state == "continue":
                    previous = active_vmerge.get(current_col)
                    if previous:
                        current_value = previous["value"]
                if v_merge_state in {"restart", "continue"}:
                    seed_value = current_value or raw_value
                    if seed_value:
                        start_row = row_idx if v_merge_state == "restart" else active_vmerge.get(current_col, {}).get("start_row", row_idx)
                        active_vmerge[current_col] = {"start_row": start_row, "value": seed_value}
                elif current_col in active_vmerge:
                    start_row = int(active_vmerge[current_col]["start_row"])
                    if row_idx - 1 > start_row:
                        merged_cells.append(
                            {
                                "range": f"{_column_letter(current_col)}{start_row}:{_column_letter(current_col)}{row_idx - 1}",
                                "value": active_vmerge[current_col]["value"],
                            }
                        )
                    active_vmerge.pop(current_col, None)

                normalized = (current_value or "").strip()
                row_values.append(normalized)
                row_cells.append(
                    {
                        "row_index": row_idx,
                        "col_index": current_col,
                        "coordinate": f"{_column_letter(current_col)}{row_idx}",
                        "value": normalized,
                    }
                )
                if embed_ids:
                    image_ref_map[(row_idx, current_col)] = list(embed_ids)

            if grid_span > 1:
                merged_cells.append(
                    {
                        "range": f"{_column_letter(col_idx)}{row_idx}:{_column_letter(col_idx + grid_span - 1)}{row_idx}",
                        "value": raw_value.strip(),
                    }
                )
            col_idx += grid_span

        max_col = max(max_col, len(row_values))
        rows_grid.append(row_values)
        rows_struct.append({"row_index": row_idx, "cells": row_cells})

    total_rows = len(rows_grid)
    for col, meta in list(active_vmerge.items()):
        start_row = int(meta["start_row"])
        if total_rows > start_row:
            merged_cells.append(
                {
                    "range": f"{_column_letter(col)}{start_row}:{_column_letter(col)}{total_rows}",
                    "value": meta["value"],
                }
            )

    normalized_rows: list[list[str]] = []
    for row in rows_grid:
        normalized_rows.append(row + [""] * max(0, max_col - len(row)))
    header_levels = _infer_docx_header_levels(normalized_rows)
    title = _infer_docx_table_title(header_levels, normalized_rows)
    rows_with_headers = _build_docx_rows_with_header_path(
        normalized_rows,
        header_levels,
        start_row_index=len(header_levels) + 1,
        image_ref_map=image_ref_map,
    )
    markdown_table = _build_markdown_table(normalized_rows)
    plain_text = _build_table_plain_text(title=title, rows=rows_with_headers)

    return {
        "title": title,
        "markdown_table": markdown_table,
        "plain_text": plain_text,
        "structured_table_json": {
            "source_type": "docx",
            "title": title,
            "headers": header_levels,
            "merged_cells": merged_cells,
            "rows": rows_with_headers,
            "raw_rows": rows_struct,
            "structure_confidence": "medium",
        },
    }


def _column_letter(col_idx: int) -> str:
    quotient = col_idx
    letters = []
    while quotient > 0:
        quotient, remainder = divmod(quotient - 1, 26)
        letters.append(chr(65 + remainder))
    return "".join(reversed(letters))


def _infer_docx_header_levels(rows: list[list[str]]) -> list[list[str]]:
    if not rows:
        return []
    # A second physical row may be the first scoring row even when it looks
    # header-like. Preserve it for downstream semantic classification.
    return [rows[0]]


def _infer_docx_table_title(header_levels: list[list[str]], rows: list[list[str]]) -> str:
    if header_levels:
        first = next((item for item in header_levels[0] if item), "")
        if first:
            return first
    if rows and rows[0]:
        first = next((item for item in rows[0] if item), "")
        if first:
            return first
    return "DOCX表格"


def _build_docx_rows_with_header_path(
    rows: list[list[str]],
    header_levels: list[list[str]],
    *,
    start_row_index: int,
    image_ref_map: dict[tuple[int, int], list[str]] | None = None,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    body = rows[len(header_levels):] if len(rows) > len(header_levels) else []
    rows_out: list[dict[str, Any]] = []
    for offset, row in enumerate(body):
        row_index = start_row_index + offset
        cells = []
        for col_idx, value in enumerate(row, start=1):
            image_refs = (image_ref_map or {}).get((row_index, col_idx), [])
            if not value and not image_refs:
                continue
            header_path = []
            for level in header_levels:
                if len(level) >= col_idx and level[col_idx - 1]:
                    header_path.append(level[col_idx - 1])
            cells.append(
                {
                    "col_index": col_idx,
                    "coordinate": f"{_column_letter(col_idx)}{row_index}",
                    "header_path": header_path,
                    "value": value,
                    "images": [],
                    "image_embed_ids": image_refs,
                }
            )
        if cells:
            rows_out.append({"row_index": row_index, "cells": cells})
    return rows_out


def _build_markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    max_columns = max(len(row) for row in rows)
    normalized = [row + [""] * max(0, max_columns - len(row)) for row in rows]
    header = normalized[0]
    lines = [
        "| " + " | ".join(_escape_markdown(item) for item in header) + " |",
        "| " + " | ".join(["---"] * max_columns) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(_escape_markdown(item) for item in row) + " |")
    return "\n".join(lines)


def _escape_markdown(value: str) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", "<br>")


def _build_table_plain_text(*, title: str, rows: list[dict[str, Any]]) -> str:
    lines = [f"表格：{title}"]
    for row in rows:
        lines.append(f"第{row['row_index']}行：")
        for cell in row.get("cells") or []:
            header_path = cell.get("header_path") or []
            field = " > ".join(header_path) if header_path else f"列{cell.get('col_index')}"
            lines.append(f"{field}：{cell.get('value')}")
    return "\n".join(lines).strip()
