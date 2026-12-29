"""使用 PyMuPDF + pdfplumber 提取 PDF 正文与原生表格（不识别图片文字）。"""

from __future__ import annotations

import logging
from bisect import bisect_left
from pathlib import Path
from typing import Any

import fitz
import pdfplumber

from app.utils.content_blocks import blocks_to_merged_text, make_table_block, make_text_block


logger = logging.getLogger(__name__)


def parse_pdf_text_and_tables(source_path: Path) -> dict[str, Any]:
    """提取 PDF 正文与表格，忽略图片。"""
    warnings: list[str] = []
    pages: list[dict[str, Any]] = []
    structured_tables: list[dict[str, Any]] = []
    text_page_count = 0
    table_page_count = 0
    empty_page_count = 0
    table_counter = 0

    with fitz.open(source_path) as pdf_doc, pdfplumber.open(source_path) as pdf_tables:
        total_pages = len(pdf_doc)
        for page_idx in range(total_pages):
            page_no = page_idx + 1
            fitz_page = pdf_doc[page_idx]
            page_text = (fitz_page.get_text("text") or "").strip()

            plumber_page = pdf_tables.pages[page_idx] if page_idx < len(pdf_tables.pages) else None
            raw_tables = plumber_page.find_tables() if plumber_page is not None else []
            page_blocks: list[dict[str, Any]] = []
            position_order = 0
            tables_text_parts: list[str] = []

            if page_text:
                position_order += 1
                page_blocks.append(
                    make_text_block(
                        page_text,
                        position_order,
                        page_no=page_no,
                        allow_as_title=True,
                    )
                )

            for table in raw_tables or []:
                normalized_rows = _normalize_table_rows(table.extract())
                if not any(any(row) for row in normalized_rows):
                    continue
                table_counter += 1
                table_id = f"pdf-table-{table_counter:03d}"
                structured = _build_structured_table(
                    table_id=table_id,
                    page_no=page_no,
                    rows=normalized_rows,
                )
                structured["structured_table_json"]["merged_cells"] = _merged_ranges(table, normalized_rows)
                plain_text = structured.get("plain_text") or ""
                markdown_table = structured.get("markdown_table") or ""
                title = structured.get("title") or f"PDF表格{table_counter}"
                position_order += 1
                page_blocks.append(
                    make_table_block(
                        plain_text,
                        position_order,
                        page_no=page_no,
                        table_id=table_id,
                        title=title,
                        markdown_table=markdown_table,
                        structured_table_json=structured.get("structured_table_json") or {},
                    )
                )
                tables_text_parts.append(plain_text)
                structured_tables.append(structured.get("structured_table_json") or {})

            merged_text = blocks_to_merged_text(page_blocks)
            has_text = bool(page_text)
            has_tables = bool(tables_text_parts)
            if has_text:
                text_page_count += 1
            if has_tables:
                table_page_count += 1
            if not has_text and not has_tables:
                empty_page_count += 1

            pages.append(
                {
                    "page_no": page_no,
                    "text": page_text,
                    "tables_text": "\n\n".join(part for part in tables_text_parts if part).strip(),
                    "merged_text": merged_text,
                    "blocks": page_blocks,
                    "blocks_fusion": bool(page_blocks),
                    "images": [],
                }
            )

    if total_pages == 0:
        warnings.append("PDF 未包含任何页面。")

    return {
        "parser": "pymupdf_pdfplumber",
        "table_geometry": True,
        "file_type": "pdf",
        "document_type": "pdf",
        "total_pages": total_pages,
        "summary": {
            "text_pages": text_page_count,
            "image_pages": 0,
            "empty_pages": empty_page_count,
            "table_pages": table_page_count,
            "table_count": len(structured_tables),
        },
        "pages": pages,
        "tables": structured_tables,
        "images": [],
        "warnings": warnings,
    }


def build_pdf_parse_artifacts(source_path: Path, output_dir: Path) -> tuple[Path, Path, Path, str]:
    """写入 result.json / result.md / result.txt，返回路径与预览文本。"""
    payload = parse_pdf_text_and_tables(source_path)
    result_json = output_dir / "result.json"
    result_md = output_dir / "result.md"
    result_txt = output_dir / "result.txt"

    markdown_sections = [
        "# 文档解析结果",
        "解析方式：pymupdf_pdfplumber",
        "文档类型：pdf",
        "说明：仅提取正文与原生表格，不识别图片文字。",
    ]
    for page in payload.get("pages") or []:
        page_no = page.get("page_no")
        merged = str(page.get("merged_text") or "").strip()
        if merged:
            markdown_sections.append(f"## 第 {page_no} 页\n\n{merged}")

    text_content = "\n\n".join(
        str(page.get("merged_text") or page.get("text") or "").strip()
        for page in payload.get("pages") or []
        if str(page.get("merged_text") or page.get("text") or "").strip()
    ).strip()

    import json

    result_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    result_md.write_text("\n\n".join(markdown_sections).strip(), encoding="utf-8")
    result_txt.write_text(text_content, encoding="utf-8")
    return result_json, result_md, result_txt, text_content[:2000]


def _normalize_table_rows(table_rows: list[list[Any | None]]) -> list[list[str]]:
    normalized: list[list[str]] = []
    for row in table_rows or []:
        if not isinstance(row, list):
            continue
        values = [str(cell or "").strip() for cell in row]
        normalized.append(values)  # Preserve physical row numbers for merged cells and citations.
    return normalized


def _merged_ranges(table, rows: list[list[str]]) -> list[dict]:
    """Use actual borders: an empty PDF cell alone does not prove a merge."""
    xs = sorted({cell[0] for cell in table.cells})
    ys = sorted({cell[1] for cell in table.cells})
    merged = []
    for y, row in enumerate(table.rows):
        for x, cell in enumerate(row.cells):
            if not cell:
                continue
            right = bisect_left(xs, cell[2] - 0.1)
            bottom = bisect_left(ys, cell[3] - 0.1)
            if right > x + 1 or bottom > y + 1:
                merged.append({
                    "range": f"{_column_letter(x + 1)}{y + 1}:{_column_letter(right)}{bottom}",
                    "value": rows[y][x],
                })
    return merged


def _build_structured_table(*, table_id: str, page_no: int, rows: list[list[str]]) -> dict[str, Any]:
    headers = [rows[0]] if rows else []
    body_rows = rows[1:] if len(rows) > 1 else []
    title = _infer_table_title(headers, rows)
    markdown_table = _build_markdown_table(rows)
    structured_rows = _build_rows_with_header_path(body_rows, headers, start_row_index=len(headers) + 1)
    plain_text = _build_table_plain_text(title=title, rows=structured_rows)

    return {
        "title": title,
        "markdown_table": markdown_table,
        "plain_text": plain_text,
        "structured_table_json": {
            "table_id": table_id,
            "source_type": "pdf",
            "page_no": page_no,
            "title": title,
            "headers": headers,
            "merged_cells": [],
            "rows": structured_rows,
            "structure_confidence": "medium",
        },
    }


def _infer_table_title(headers: list[list[str]], rows: list[list[str]]) -> str:
    if headers and headers[0]:
        first = next((item for item in headers[0] if item), "")
        if first:
            return first
    if rows and rows[0]:
        first = next((item for item in rows[0] if item), "")
        if first:
            return first
    return "PDF表格"


def _build_rows_with_header_path(
    rows: list[list[str]],
    header_levels: list[list[str]],
    *,
    start_row_index: int,
) -> list[dict[str, Any]]:
    rows_out: list[dict[str, Any]] = []
    for offset, row in enumerate(rows):
        row_index = start_row_index + offset
        cells: list[dict[str, Any]] = []
        for col_idx, value in enumerate(row, start=1):
            if not value:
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
                }
            )
        if cells:
            rows_out.append({"row_index": row_index, "cells": cells})
    return rows_out


def _build_table_plain_text(*, title: str, rows: list[dict[str, Any]]) -> str:
    lines = [f"表格：{title}"]
    for row in rows:
        lines.append(f"第{row['row_index']}行：")
        for cell in row.get("cells") or []:
            header_path = cell.get("header_path") or []
            field = " > ".join(header_path) if header_path else f"列{cell.get('col_index')}"
            lines.append(f"{field}：{cell.get('value')}")
    return "\n".join(lines).strip()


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


def _column_letter(col_idx: int) -> str:
    quotient = col_idx
    letters: list[str] = []
    while quotient > 0:
        quotient, remainder = divmod(quotient - 1, 26)
        letters.append(chr(65 + remainder))
    return "".join(reversed(letters))
