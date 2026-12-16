import json
import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.schemas.parsed_document import ParsedDocumentOut
from app.services.document_parse_service import document_parse_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/parse", tags=["parse"])
logger = logging.getLogger(__name__)


@router.post("/file/{file_id}")
def parse_file(file_id: int, db: Session = Depends(get_db)):
    logger.info("收到 file_id：%s", file_id)
    logger.info("查询 uploaded_file 前：UploadedFile.id == %s", file_id)
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    logger.info("查询 uploaded_file 后：uploaded_file is None = %s", uploaded_file is None)
    if not uploaded_file:
        logger.warning("文件不存在：file_id=%s", file_id)
        return error_response("文件不存在或已被删除", code=404, status_code=404)

    logger.info(
        "uploaded_file 信息：id=%s original_filename=%s saved_filename=%s file_path=%s project_id=%s",
        uploaded_file.id,
        uploaded_file.original_filename,
        uploaded_file.saved_filename,
        uploaded_file.file_path,
        uploaded_file.project_id,
    )

    parsed_document = _get_or_create_parsed_document(db, uploaded_file)
    if parsed_document is None:
        logger.error("parsed_document 创建或查询失败：file_id=%s", uploaded_file.id)
        return error_response("解析记录创建失败", code=500, status_code=500)

    uploaded_file.parse_status = "parsing"
    parsed_document.parse_status = "parsing"
    parsed_document.error_message = None
    db.commit()

    try:
        parse_result = document_parse_service.parse_file(
            project_id=uploaded_file.project_id,
            file_id=uploaded_file.id,
            file_path=uploaded_file.file_path,
        )
        if parse_result is None:
            raise RuntimeError("DocumentParseService.parse_file 返回 None")
        _apply_parse_result(parsed_document, parse_result)
    except Exception as exc:
        parsed_document.parse_status = "failed"
        parsed_document.markdown_path = None
        parsed_document.json_path = None
        parsed_document.text_path = None
        parsed_document.content_preview = None
        parsed_document.error_message = f"文档解析异常：{exc}"
        parsed_document.parse_time = datetime.now()

    uploaded_file.parse_status = parsed_document.parse_status
    db.commit()
    db.refresh(parsed_document)

    return success_response(_serialize_parsed_document(parsed_document))


@router.get("/file/{file_id}")
def get_file_parse_result(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    logger.info(
        "查看解析结果：file_id=%s filename=%s project_id=%s parse_status=%s",
        file_id,
        uploaded_file.original_filename,
        uploaded_file.project_id,
        uploaded_file.parse_status,
    )

    parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
    if not parsed_document:
        return success_response(
            {
                "file_id": file_id,
                "parse_status": uploaded_file.parse_status,
                "markdown_path": None,
                "json_path": None,
                "text_path": None,
                "content_preview": None,
                "error_message": None,
                "parse_time": None,
                "parser": None,
                "document_type": None,
                "total_pages": None,
                "text_pages": None,
                "image_pages": None,
                "empty_pages": None,
            }
        )

    return success_response(_serialize_parsed_document(parsed_document))


@router.get("/project/{project_id}")
def get_project_parse_results(project_id: int, db: Session = Depends(get_db)):
    uploaded_files = (
        db.query(UploadedFile)
        .filter(UploadedFile.project_id == project_id)
        .order_by(UploadedFile.upload_time.desc())
        .all()
    )

    data = []
    for uploaded_file in uploaded_files:
        parsed_document = uploaded_file.parsed_document
        if parsed_document:
            item = _serialize_parsed_document(parsed_document)
        else:
            item = {
                "file_id": uploaded_file.id,
                "project_id": uploaded_file.project_id,
                "parse_status": uploaded_file.parse_status,
                "markdown_path": None,
                "json_path": None,
                "text_path": None,
                "content_preview": None,
                "error_message": None,
                "parse_time": None,
                "parser": None,
                "document_type": None,
                "total_pages": None,
                "text_pages": None,
                "image_pages": None,
                "empty_pages": None,
            }
        item["original_filename"] = uploaded_file.original_filename
        item["file_type"] = uploaded_file.file_type
        data.append(item)

    return success_response(data)


def _get_or_create_parsed_document(db: Session, uploaded_file: UploadedFile) -> ParsedDocument:
    parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == uploaded_file.id).first()
    if parsed_document:
        return parsed_document

    parsed_document = ParsedDocument(
        project_id=uploaded_file.project_id,
        file_id=uploaded_file.id,
        parse_status="pending",
    )
    db.add(parsed_document)
    db.commit()
    db.refresh(parsed_document)
    return parsed_document


def _apply_parse_result(parsed_document: ParsedDocument, parse_result: ParsedDocument) -> None:
    parsed_document.parse_status = parse_result.parse_status
    parsed_document.markdown_path = parse_result.markdown_path
    parsed_document.json_path = parse_result.json_path
    parsed_document.text_path = parse_result.text_path
    parsed_document.content_preview = parse_result.content_preview
    parsed_document.error_message = parse_result.error_message
    parsed_document.parse_time = parse_result.parse_time


def _serialize_parsed_document(parsed_document: ParsedDocument) -> dict:
    data = ParsedDocumentOut.model_validate(parsed_document).model_dump(mode="json")
    metadata = _read_parse_metadata(parsed_document.json_path)
    data["parser"] = metadata.get("parser")
    data["document_type"] = metadata.get("document_type")
    data["total_pages"] = metadata.get("total_pages")
    summary = metadata.get("summary") or {}
    data["text_pages"] = summary.get("text_pages")
    data["image_pages"] = summary.get("image_pages")
    data["empty_pages"] = summary.get("empty_pages")
    if parsed_document.parse_status == "success" and not data["parser"]:
        data["parser"] = "mineru"
    pages = metadata.get("pages") or []
    preview_page = pages[0] if pages else {}
    data["merged_text_preview"] = str(preview_page.get("merged_text") or "")[:800]
    data["table_count"] = len(metadata.get("tables") or [])
    data["tables"] = metadata.get("tables") or []
    return data


def _read_parse_metadata(json_path: str | None) -> dict:
    if not json_path:
        return {}

    path = Path(json_path)
    if not path.exists():
        return {}

    try:
        content = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return {}

    if isinstance(content, dict):
        return {
            "parser": content.get("parser"),
            "document_type": content.get("document_type"),
            "total_pages": content.get("total_pages"),
            "summary": content.get("summary") or {},
            "pages": content.get("pages") or [],
            "merged_text_preview": _page_field_preview(content.get("pages") or [], "merged_text"),
            "tables": content.get("tables") or [],
        }
    return {}


def _page_field_preview(pages: list, field: str, limit: int = 800) -> str:
    for page in pages:
        value = str(page.get(field) or "").strip()
        if value:
            return value[:limit]
    return ""


