"""页面文本与 MinerU JSON 结构转换工具。"""


def extract_pages_from_mineru_json(data: dict) -> list[dict]:
    """从 MinerU 输出的 pdf_info 结构提取 pages。"""
    pdf_info = data.get("pdf_info") or []
    if not pdf_info:
        return []

    pages: list[dict] = []
    for entry in pdf_info:
        page_idx = entry.get("page_idx", len(pages))
        page_no = int(page_idx) + 1
        text = _extract_mineru_page_text(entry)
        pages.append(
            {
                "page_no": page_no,
                "text": text,
                "tables_text": "",
                "merged_text": text,
            }
        )

    if not pages:
        return []

    pages.sort(key=lambda item: item["page_no"])
    return pages


def _extract_mineru_page_text(page_entry: dict) -> str:
    parts: list[str] = []
    for block in page_entry.get("para_blocks") or []:
        block_type = block.get("type")
        for line in block.get("lines") or []:
            line_parts = []
            for span in line.get("spans") or []:
                content = span.get("content") or span.get("text") or ""
                if content:
                    line_parts.append(str(content).strip())
            if line_parts:
                parts.append("".join(line_parts) if block_type == "title" else " ".join(line_parts))
    return "\n".join(part for part in parts if part).strip()


def merge_page_text_parts(text: str, tables_text: str) -> str:
    """合并页级文本：正文 + 表格。"""
    parts = [str(part).strip() for part in (text, tables_text) if part and str(part).strip()]
    return "\n".join(parts)


def page_text_for_chunk(page: dict) -> str:
    """切片用页文本，优先级：blocks > merged_text > text+tables_text > text。"""
    blocks = page.get("blocks") or []
    if blocks:
        from app.utils.content_blocks import blocks_to_chunk_lines

        return "\n".join(blocks_to_chunk_lines(blocks)).strip()

    merged = page.get("merged_text")
    if merged and str(merged).strip():
        return str(merged).strip()

    text = str(page.get("text") or "").strip()
    tables_text = str(page.get("tables_text") or "").strip()

    if text and tables_text:
        return merge_page_text_parts(text, tables_text)
    return text or tables_text
