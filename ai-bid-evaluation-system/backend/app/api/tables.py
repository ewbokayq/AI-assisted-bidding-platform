import json
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.utils.response import error_response, success_response

router = APIRouter(prefix="/api/tables", tags=["tables"])


@router.get("/file/{file_id}")
def get_file_tables(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
    if not parsed_document or parsed_document.parse_status != "success" or not parsed_document.json_path:
        return success_response(
            {
                "file_id": file_id,
                "filename": uploaded_file.original_filename,
                "tables": [],
            }
        )

    metadata = _read_metadata(parsed_document.json_path)
    raw_tables = metadata.get("tables") or []
    tables = [_normalize_table(table, index) for index, table in enumerate(raw_tables, start=1)]
    return success_response(
        {
            "file_id": file_id,
            "filename": uploaded_file.original_filename,
            "tables": tables,
        }
    )


def _read_metadata(json_path: str) -> dict:
    path = Path(json_path)
    if not path.exists():
        return {}
    try:
        content = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return {}
    return content if isinstance(content, dict) else {}


def _normalize_table(table: dict, index: int) -> dict:
    item = table if isinstance(table, dict) else {}
    headers = item.get("headers") or []
    rows = item.get("rows") or []
    merged_cells = item.get("merged_cells") or []
    structured = item.get("structured_table_json") or {}
    source_type = str(item.get("source_type") or structured.get("source_type") or "unknown")
    structure_confidence = str(item.get("structure_confidence") or structured.get("structure_confidence") or "low")
    warning = str(item.get("warning") or "")
    if structure_confidence == "low" and not warning:
        warning = "该表格结构识别置信度较低，请人工复核。"
    chunk_text = _build_chunk_text_from_rows(rows, title=item.get("title"))
    plain_text = str(item.get("plain_text") or structured.get("plain_text") or "").strip()
    if not plain_text:
        plain_text = chunk_text
    return {
        "table_id": item.get("table_id") or f"table_{index:03d}",
        "source_type": source_type,
        "source_sheet": item.get("source_sheet") or item.get("sheet_name") or "",
        "sheet_name": item.get("sheet_name") or item.get("source_sheet") or "",
        "page_no": item.get("page_no"),
        "title": item.get("title") or structured.get("title") or f"表格{index}",
        "structure_confidence": structure_confidence,
        "warning": warning,
        "merged_cells_count": len(merged_cells),
        "row_count": len(rows),
        "headers": headers,
        "merged_cells": merged_cells,
        "rows": rows,
        "markdown_table": item.get("markdown_table") or structured.get("markdown_table") or "",
        "structured_table_json": structured if structured else item,
        "chunk_text": chunk_text or plain_text,
        "plain_text": plain_text,
    }


def _build_chunk_text_from_rows(rows: list, title: str | None = None) -> str:
    lines = [f"表格：{title or '未命名表格'}"]
    for row in rows or []:
        row_index = row.get("row_index")
        cells = row.get("cells") or []
        if not cells:
            continue
        lines.append(f"第{row_index}行：")
        for cell in cells:
            value = str(cell.get("value") or "").strip()
            header_path = [str(part).strip() for part in (cell.get("header_path") or []) if str(part).strip()]
            field = " > ".join(header_path) if header_path else f"列{cell.get('col_index')}"
            if value:
                lines.append(f"{field}：{value}")
    return "\n".join(lines).strip()
