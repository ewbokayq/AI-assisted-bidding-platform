from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.evaluation_task import EvaluationTask
from app.models.project import Project
from app.models.uploaded_file import UploadedFile
from app.schemas.project import ProjectCreate, ProjectOut
from app.services.project_delete_service import (
    ProjectDeleteBusyError,
    project_delete_service,
)
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.post("")
def create_project(project_in: ProjectCreate, db: Session = Depends(get_db)):
    project = Project(**project_in.model_dump())
    db.add(project)
    db.commit()
    db.refresh(project)
    return success_response(ProjectOut.model_validate(project).model_dump(mode="json"))


@router.get("")
def list_projects(
    keyword: str | None = Query(None, description="按项目名称、招标单位或备注模糊搜索"),
    db: Session = Depends(get_db),
    limit: int | None = Query(None, ge=1, le=100),
):
    query = db.query(Project)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        query = query.filter(
            or_(
                Project.project_name.like(pattern),
                Project.tender_unit.like(pattern),
                Project.remark.like(pattern),
            )
        )
    query = query.order_by(Project.create_time.desc(), Project.id.desc())
    if limit is not None:
        query = query.limit(limit)
    projects = query.all()
    data = [ProjectOut.model_validate(project).model_dump(mode="json") for project in projects]
    return success_response(data)


@router.get("/stats")
def get_project_stats(db: Session = Depends(get_db)):
    project_count = db.query(Project).count()
    uploaded_files_count = db.query(UploadedFile).count()
    completed_evaluations = (
        db.query(EvaluationTask)
        .filter(EvaluationTask.status == "completed")
        .count()
    )
    pending_tasks = (
        db.query(EvaluationTask)
        .filter(EvaluationTask.status.in_(["pending", "running", "awaiting_confirmation"]))
        .count()
    )
    return success_response(
        {
            "project_count": project_count,
            "uploaded_files_count": uploaded_files_count,
            "completed_evaluations": completed_evaluations,
            "pending_tasks": pending_tasks,
        }
    )


@router.get("/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    return success_response(ProjectOut.model_validate(project).model_dump(mode="json"))


@router.get("/{project_id}/delete-preview")
def preview_delete_project(project_id: int, db: Session = Depends(get_db)):
    """Independent of evaluation workflow health — used only for delete confirmation copy."""
    try:
        preview = project_delete_service.preview_delete(db, project_id)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    return success_response(preview)


@router.delete("/{project_id}")
def delete_project(project_id: int, db: Session = Depends(get_db)):
    """Delete a whole project regardless of evaluation task success/failure/interrupt.

    Does not require resetting evaluation flow state. May return 409 if workers
    are still stopping; client should retry without any workflow reset.
    """
    try:
        result = project_delete_service.delete_project(db, project_id)
    except ProjectDeleteBusyError as exc:
        return error_response(str(exc), code=409, status_code=409)
    except ValueError as exc:
        # Keep technical message — never remap to "请重置流程状态".
        return error_response(str(exc), code=400, status_code=400)
    message = result.get("message") or "项目已删除"
    return success_response(result, message=message)


@router.post("/{project_id}/cleanup-orphaned-files")
def cleanup_orphaned_project_files(project_id: int, db: Session = Depends(get_db)):
    """Retry disk/vector cleanup after DB row is already gone."""
    try:
        result = project_delete_service.cleanup_orphaned_project_files(db, project_id)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    return success_response(result, message="残留文件清理完成")
