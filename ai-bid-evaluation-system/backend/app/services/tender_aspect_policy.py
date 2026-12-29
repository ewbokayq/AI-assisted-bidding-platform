"""Tender-file upload policy and aspect naming helpers.

Each tender file is identified by file ID, independently of its display name.
Bid-file formats are intentionally unconstrained here.
"""

from __future__ import annotations

from pathlib import Path

TENDER_EXCEL_EXTENSIONS = {".xlsx", ".xls"}
TENDER_EXTENSIONS = TENDER_EXCEL_EXTENSIONS | {".doc", ".docx", ".pdf"}
TENDER_UPLOAD_HINT = "支持 Excel（.xlsx、.xls）、Word（.docx、.doc）和 PDF（.pdf）"
TENDER_UNSUPPORTED_MESSAGE = f"招标文件格式不支持，{TENDER_UPLOAD_HINT}"


def normalize_extension(filename: str | None, *, file_ext: str | None = None) -> str:
    ext = (file_ext or "").strip().lower()
    if not ext:
        ext = Path(filename or "").suffix.lower()
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    return ext


def is_allowed_tender_excel(filename: str | None, *, file_ext: str | None = None) -> bool:
    return normalize_extension(filename, file_ext=file_ext) in TENDER_EXCEL_EXTENSIONS


def validate_tender_upload_filename(filename: str | None, *, file_ext: str | None = None) -> str:
    """Return normalized extension or raise ValueError for unsupported tender formats."""
    ext = normalize_extension(filename, file_ext=file_ext)
    if ext not in TENDER_EXTENSIONS:
        raise ValueError(TENDER_UNSUPPORTED_MESSAGE)
    return ext


def aspect_name_from_filename(filename: str | None, *, tender_file_id: int | None = None) -> str:
    """Display name for the scoring aspect: filename without extension."""
    raw = (filename or "").strip()
    stem = Path(raw).stem.strip() if raw else ""
    if stem:
        return stem
    if tender_file_id is not None:
        return f"招标文件{tender_file_id}"
    return "未命名评分方面"


def aspect_id_from_tender_file_id(tender_file_id: int) -> str:
    """Stable aspect identifier based on tender file ID, not the display name."""
    return f"tender-file-{int(tender_file_id)}"
