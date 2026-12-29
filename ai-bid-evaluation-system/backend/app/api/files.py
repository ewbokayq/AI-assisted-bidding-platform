import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, UploadFile, Query
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.project import Project
from app.models.uploaded_file import UploadedFile
from app.schemas.uploaded_file import UploadedFileOut
from app.services.file_delete_service import FileInUse, file_delete_service
from app.services.attachment_pdf_service import attachment_pdf_service, PreviewError
from app.services.attachment_excel_html_service import attachment_excel_html_service
from app.services.file_preview_service import file_preview_service
from app.services.file_service import file_service
from app.services.project_scope import (
    ComparisonRole, ProjectType, comparison_role as stored_role, project_type as stored_type,
)
from app.services.tender_aspect_policy import validate_tender_upload_filename
from app.utils.response import error_response, success_response

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/api/files", tags=["files"])

ALLOWED_FILE_TYPES = {"tender", "bid"}

_PREVIEW_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; "
    "script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _project_file(db: Session, project_id: int, file_id: int):
    return (db.query(UploadedFile).join(Project, UploadedFile.project_id == Project.id)
            .filter(Project.id == project_id, UploadedFile.id == file_id).first())


@router.get("/{file_id}/attachment-preview-info")
def attachment_preview_info(file_id: int, project_id: int = Query(...), db: Session = Depends(get_db)):
    """Unified preview metadata: PDF/Word → pdf; Excel → html sheets; else unsupported."""
    item = _project_file(db, project_id, file_id)
    if not item:
        return error_response("项目或文件不存在", code=404, status_code=404)
    try:
        data = attachment_excel_html_service.build_info(item)
    except PreviewError as exc:
        logger.warning(
            "attachment_preview_info failed file_id=%s project_id=%s category=%s detail=%s",
            file_id,
            project_id,
            getattr(exc, "category", "unknown"),
            getattr(exc, "detail", "") or "-",
        )
        return error_response(str(exc), code=422, status_code=422)
    return success_response(data)


@router.get("/{file_id}/excel-preview-info")
def excel_preview_info(file_id: int, project_id: int = Query(...), db: Session = Depends(get_db)):
    item = _project_file(db, project_id, file_id)
    if not item:
        return error_response("项目或文件不存在", code=404, status_code=404)
    try:
        data = attachment_excel_html_service.build_info(item)
    except PreviewError as exc:
        return error_response(str(exc), code=422, status_code=422)
    if data.get("preview_kind") != "excel":
        return error_response("该文件不是 Excel，无法提供 HTML 工作表预览", code=422, status_code=422)
    return success_response(data)


@router.get("/{file_id}/excel-preview")
def excel_preview(
    file_id: int,
    project_id: int = Query(...),
    sheet_index: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    item = _project_file(db, project_id, file_id)
    if not item:
        return error_response("项目或文件不存在", code=404, status_code=404)
    try:
        html = attachment_excel_html_service.sheet_html(item, sheet_index)
    except PreviewError as exc:
        logger.warning(
            "excel_preview failed file_id=%s project_id=%s sheet=%s category=%s detail=%s",
            file_id,
            project_id,
            sheet_index,
            getattr(exc, "category", "unknown"),
            getattr(exc, "detail", "") or "-",
        )
        return error_response(str(exc), code=422, status_code=422)
    return HTMLResponse(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": _PREVIEW_CSP,
        },
    )


@router.get("/{file_id}/pdf-preview-info")
def pdf_preview_info(file_id: int, project_id: int = Query(...), db: Session = Depends(get_db)):
    item = _project_file(db, project_id, file_id)
    if not item:
        return error_response("项目或文件不存在", code=404, status_code=404)
    return success_response({"file_id": item.id, "project_id": item.project_id,
                             "original_filename": item.original_filename,
                             "pdf_url": f"/api/files/{file_id}/pdf-preview?project_id={project_id}",
                             "download_url": f"/api/files/{file_id}/download?project_id={project_id}"})


@router.get("/{file_id}/pdf-preview")
def pdf_preview(file_id: int, project_id: int = Query(...), db: Session = Depends(get_db)):
    item = _project_file(db, project_id, file_id)
    if not item:
        return error_response("项目或文件不存在", code=404, status_code=404)
    try:
        path = attachment_pdf_service.pdf_path(item)
    except PreviewError as exc:
        logger.warning(
            "pdf_preview failed file_id=%s project_id=%s category=%s detail=%s",
            file_id,
            project_id,
            getattr(exc, "category", "unknown"),
            getattr(exc, "detail", "") or "-",
        )
        return error_response(str(exc), code=422, status_code=422)
    return FileResponse(path, media_type="application/pdf", content_disposition_type="inline",
                        filename=Path(item.original_filename).stem + ".pdf",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def _file_out(item):
    data = UploadedFileOut.model_validate(item).model_dump(mode="json")
    data["comparison_role"] = stored_role(item.saved_filename)
    return data


@router.post("/upload")
async def upload_file(
    project_id: int = Form(...),
    file_type: str = Form(...),
    file: UploadFile = File(...),
    project_type: ProjectType = Form("evaluation"),
    comparison_role: ComparisonRole | None = Form(None),
    db: Session = Depends(get_db),
):
    if file_type not in ALLOWED_FILE_TYPES:
        return error_response("file_type 仅支持 tender 或 bid")

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    if stored_type(project) != project_type:
        return error_response("项目类型不符，请从对应工作区上传文件", code=400, status_code=400)
    if project_type == "comparison":
        roles = ("tender",) if file_type == "tender" else ("ours", "winner")
        if comparison_role not in roles:
            return error_response("请选择正确的对标文件分组", code=400, status_code=400)
    elif comparison_role is not None:
        return error_response("评标项目不能接收对标文件", code=400, status_code=400)

    if file_type == "tender":
        try:
            validate_tender_upload_filename(file.filename)
        except ValueError as exc:
            return error_response(str(exc), code=400, status_code=400)

    saved_file = await file_service.save_upload_file(project_id=project_id, file=file, role=comparison_role)
    uploaded_file = UploadedFile(
        project_id=project_id,
        file_type=file_type,
        **saved_file,
    )
    try:
        db.add(uploaded_file)
        db.commit()
    except Exception:
        db.rollback()
        Path(saved_file["file_path"]).unlink(missing_ok=True)
        raise
    db.refresh(uploaded_file)

    return success_response(_file_out(uploaded_file))


@router.get("/project/{project_id}")
def list_project_files(project_id: int, db: Session = Depends(get_db), project_type: ProjectType = "evaluation"):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    if stored_type(project) != project_type:
        return error_response("不能跨工作区读取文件列表", code=400, status_code=400)
    files = (
        db.query(UploadedFile)
        .filter(UploadedFile.project_id == project_id)
        .order_by(UploadedFile.upload_time.desc())
        .all()
    )
    data = [_file_out(item) for item in files]
    return success_response(data)


@router.get("/{file_id}/raw")
def raw_file(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    file_path = Path(uploaded_file.file_path)
    if not file_path.exists():
        return error_response("物理文件不存在", code=404, status_code=404)

    return FileResponse(
        path=file_path,
        filename=uploaded_file.original_filename,
        media_type=file_preview_service.get_raw_media_type(uploaded_file),
    )


@router.get("/{file_id}/download")
def download_file(file_id: int, project_id: int | None = None, db: Session = Depends(get_db)):
    uploaded_file = _project_file(db, project_id, file_id) if project_id is not None else db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    try:
        file_path = attachment_pdf_service.source(uploaded_file)
    except PreviewError as exc:
        return error_response(str(exc), code=404, status_code=404)

    return FileResponse(
        path=file_path,
        filename=uploaded_file.original_filename,
        media_type="application/octet-stream",
    )


@router.get("/{file_id}/preview-info")
def preview_info(file_id: int, db: Session = Depends(get_db)):
    try:
        data = file_preview_service.build_preview_info(db, file_id)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    return success_response(data)


@router.get("/{file_id}/preview-pages")
def preview_pages(file_id: int, db: Session = Depends(get_db)):
    try:
        data = file_preview_service.build_preview_pages(db, file_id)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    return success_response(data)


@router.get("/{file_id}/html-preview")
def html_preview(file_id: int, db: Session = Depends(get_db)):
    try:
        html_path = file_preview_service.get_html_preview_path(db, file_id)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    return HTMLResponse(content=html_path.read_text(encoding="utf-8", errors="ignore"))


@router.get("/{file_id}/preview")
def preview_file(file_id: int, db: Session = Depends(get_db)):
    try:
        data = file_preview_service.build_preview_info(db, file_id)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    return success_response(data)


@router.delete("/{file_id}")
def delete_file(file_id: int, db: Session = Depends(get_db), project_id: int | None = None,
                project_type: ProjectType = "evaluation"):
    query = db.query(Project).join(UploadedFile).filter(UploadedFile.id == file_id)
    if project_id is not None:
        query = query.filter(Project.id == project_id)
    project = query.with_for_update().first()
    if not project or stored_type(project) != project_type or (project_type == "comparison" and not project_id):
        return error_response("当前项目中没有该文件", code=404, status_code=404)
    try:
        result = file_delete_service.delete_uploaded_file(db, file_id)
    except FileInUse as exc:
        message = str(exc).replace("评标", "对标") if project_type == "comparison" else str(exc)
        return error_response(message, code=409, status_code=409)
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if message == "文件不存在" else 500
        return error_response(message, code=status_code, status_code=status_code)
    return success_response(result, message="文件已删除，相关数据已同步清理")
