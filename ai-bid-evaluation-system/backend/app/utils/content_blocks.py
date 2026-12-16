"""结构化页面内容块：文本 / 表格，用于融合与切片。"""

import re
from typing import Any

_LEGACY_IMAGE_TEXT_BLOCK_START = "【图片OCR内容开始】"
_LEGACY_IMAGE_TEXT_BLOCK_END = "【图片OCR内容结束】"

_LEGACY_IMAGE_TEXT_SEGMENT_RE = re.compile(
    rf"{re.escape(_LEGACY_IMAGE_TEXT_BLOCK_START)}(.*?){re.escape(_LEGACY_IMAGE_TEXT_BLOCK_END)}",
    re.DOTALL,
)


def make_text_block(
    text: str,
    position_order: int,
    *,
    page_no: int | None = None,
    allow_as_title: bool = True,
) -> dict[str, Any]:
    return {
        "type": "text",
        "page_no": page_no,
        "text": text.strip(),
        "position_order": position_order,
        "allow_as_title": allow_as_title,
    }


def make_table_block(
    text: str,
    position_order: int,
    *,
    page_no: int | None = None,
    table_id: str | None = None,
    title: str | None = None,
    markdown_table: str | None = None,
    structured_table_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "type": "table",
        "page_no": page_no,
        "text": text.strip(),
        "position_order": position_order,
        "allow_as_title": False,
        "table_id": table_id,
        "title": title or "",
        "markdown_table": markdown_table or "",
        "structured_table_json": structured_table_json or {},
    }


def blocks_to_merged_text(blocks: list[dict]) -> str:
    parts: list[str] = []
    for block in sorted(blocks, key=lambda item: item.get("position_order", 0)):
        btype = block.get("type")
        if btype == "text":
            if block.get("text"):
                parts.append(block["text"])
        elif btype == "table":
            if block.get("text"):
                parts.append(block["text"])
    return "\n\n".join(parts).strip()


def blocks_to_chunk_lines(blocks: list[dict]) -> list[str]:
    """生成切片用行列表，仅保留正文与表格内容。"""
    lines: list[str] = []
    for block in sorted(blocks, key=lambda item: item.get("position_order", 0)):
        btype = block.get("type")
        if btype in {"image_ocr", "image"}:
            continue
        if btype == "table":
            structured = block.get("structured_table_json") or {}
            formatted = structured_table_to_chunk_text(structured, fallback_text=block.get("text") or "")
            if formatted:
                lines.extend(formatted)
            continue
        text = block.get("text") or ""
        if text.strip():
            lines.extend(text.splitlines())
    return [line for line in lines if line is not None]


def structured_table_to_chunk_text(structured: dict[str, Any], *, fallback_text: str = "") -> list[str]:
    if not isinstance(structured, dict):
        return fallback_text.splitlines() if fallback_text.strip() else []

    table_title = str(structured.get("title") or "").strip()
    rows = structured.get("rows") or []
    out: list[str] = []
    if table_title:
        out.append(f"表格：{table_title}")
    if not isinstance(rows, list):
        return out or (fallback_text.splitlines() if fallback_text.strip() else [])

    for row in rows:
        row_index = row.get("row_index")
        cells = row.get("cells") or []
        if not cells:
            continue
        if row_index is not None:
            out.append(f"第{row_index}行：")
        else:
            out.append("表格行：")
        for cell in cells:
            value = str(cell.get("value") or "").strip()
            header_path = [str(part).strip() for part in (cell.get("header_path") or []) if str(part).strip()]
            field = " > ".join(header_path) if header_path else f"列{cell.get('col_index')}"
            if value:
                out.append(f"{field}：{value}")

    if out:
        return out
    return fallback_text.splitlines() if fallback_text.strip() else []


def page_has_blocks(page: dict) -> bool:
    return bool(page.get("blocks"))


def build_legacy_blocks_from_page(page: dict) -> list[dict]:
    """从旧版 text/tables/images 字段构建 blocks。"""
    blocks: list[dict] = []
    order = 0

    text = str(page.get("text") or "").strip()
    if text:
        order += 1
        blocks.append(make_text_block(text, order, page_no=page.get("page_no"), allow_as_title=True))

    tables_text = str(page.get("tables_text") or "").strip()
    if tables_text:
        order += 1
        blocks.append(make_table_block(tables_text, order, page_no=page.get("page_no")))

    return blocks


def iter_merged_text_segments(merged_text: str):
    """将 merged_text 拆成 (allow_as_title, segment) 用于无 blocks 时的兼容切片。"""
    if not merged_text:
        return

    last = 0
    for match in _LEGACY_IMAGE_TEXT_SEGMENT_RE.finditer(merged_text):
        if match.start() > last:
            plain = merged_text[last:match.start()].strip()
            if plain:
                yield True, plain
        last = match.end()

    tail = merged_text[last:].strip()
    if tail:
        yield True, tail
