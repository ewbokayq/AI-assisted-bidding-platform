import logging
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.document_chunk import DocumentChunk
from app.services.chunk_versions import chunk_filter
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.schemas.document_chunk import DocumentChunkOut
from app.services.chunk_service import chunk_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/chunks", tags=["chunks"])
logger = logging.getLogger(__name__)


@router.post("/regenerate/{file_id}")
def regenerate_chunks(file_id: int, db: Session = Depends(get_db)):
    return generate_chunks(file_id, db)


@router.post("/generate/{file_id}")
def generate_chunks(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
    if not parsed_document or parsed_document.parse_status != "success":
        return error_response("请先解析文件，再生成切片", code=400, status_code=400)

    if not parsed_document.json_path or not Path(parsed_document.json_path).exists():
        return error_response("解析结果 result.json 不存在，请重新解析文件", code=400, status_code=400)

    try:
        chunks, chunks_path = chunk_service.generate_chunks(
            project_id=uploaded_file.project_id,
            file_id=uploaded_file.id,
            result_json_path=parsed_document.json_path,
        )
    except FileNotFoundError:
        return error_response("解析结果 result.json 不存在，请重新解析文件", code=400, status_code=400)
    except Exception as exc:
        return error_response(f"生成切片失败：{exc}", code=500, status_code=500)

    if not chunks:
        return error_response("未识别到有效章节，已按页生成切片", code=400, status_code=400)

    try:
        payload = chunk_service.replace_file_chunks(
            db,
            uploaded_file,
            chunks,
            chunks_path,
            selection_hash=None,
        )
    except ValueError as exc:
        return error_response(str(exc), code=409, status_code=409)
    except Exception as exc:
        logger.exception("生成切片事务失败：file_id=%s", file_id)
        return error_response(f"生成切片失败：{exc}", code=500, status_code=500)

    return success_response(
        {
            "file_id": payload["file_id"],
            "project_id": payload["project_id"],
            "chunk_count": payload["chunk_count"],
            "chunks_path": payload["chunks_path"],
            "cleanup": payload["cleanup"],
        },
        message=payload["message"],
    )


@router.get("/file/{file_id}")
def get_file_chunks(file_id: int, db: Session = Depends(get_db), selection_hash: str | None = None):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    chunks = (
        db.query(DocumentChunk)
        .filter(chunk_filter(db, [file_id], selection_hash))
        .order_by(DocumentChunk.chunk_index.asc())
        .all()
    )
    data = [DocumentChunkOut.model_validate(chunk).model_dump(mode="json") for chunk in chunks]
    return success_response(data)


@router.get("/{chunk_id}")
def get_chunk_detail(chunk_id: int, db: Session = Depends(get_db)):
    chunk = db.query(DocumentChunk).filter(DocumentChunk.id == chunk_id).first()
    if not chunk:
        return error_response("切片不存在", code=404, status_code=404)

    return success_response(DocumentChunkOut.model_validate(chunk).model_dump(mode="json"))
