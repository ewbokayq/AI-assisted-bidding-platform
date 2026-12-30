from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.evaluation_task import EvaluationTask
from app.models.project import Project
from app.models.uploaded_file import UploadedFile
from app.schemas.project import ProjectCreate, ProjectOut
from app.services.project_scope import (
    ProjectType, encode_remark, has_comparison_history, is_comparison,
    project_type as stored_type, searchable_remark, visible_remark,
)
from app.services.project_delete_service import (
    ProjectDeleteBusyError,
    project_delete_service,
)
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/projects", tags=["projects"])


def _project_out(project, has_history=False, *, archive=False):
    result = ProjectOut.model_validate(project)
    result.project_type = stored_type(project)
    result.remark = visible_remark(project)
    result.has_comparison_history = bool(has_history)
    result.legacy_comparison = archive and result.project_type == "evaluation" and bool(has_history)
    return result.model_dump(mode="json")


def _add_file_counts(db: Session, projects: list[dict]) -> None:
    # Count only the requested page. Both comparison parties use the bid type.
    rows = (
        db.query(UploadedFile.project_id, UploadedFile.file_type, func.count())
        .filter(UploadedFile.project_id.in_([p["id"] for p in projects]))
        .group_by(UploadedFile.project_id, UploadedFile.file_type)
    )
    counts = {(pid, kind): count for pid, kind, count in rows}
    for project in projects:
        project["tender_file_count"] = counts.get((project["id"], "tender"), 0)
        project["bid_file_count"] = counts.get((project["id"], "bid"), 0)


@router.post("")
def create_project(project_in: ProjectCreate, db: Session = Depends(get_db)):
    project = Project(**project_in.model_dump(exclude={"project_type", "remark"}),
                      remark=encode_remark(project_in.project_type, project_in.remark))
    db.add(project)
    db.commit()
    db.refresh(project)
    return success_response(_project_out(project))


@router.get("")
def list_projects(
    keyword: str | None = Query(None, description="按项目名称、招标单位或备注模糊搜索"),
    db: Session = Depends(get_db),
    limit: int | None = Query(None, ge=1, le=100),
    project_type: ProjectType | None = None,
    include_file_counts: bool = False,
    include_legacy: bool = True,
):
    query = db.query(Project, has_comparison_history)
    if project_type == "comparison":
        # Old mixed projects expose their existing reports as a read-only archive.
        query = query.filter((is_comparison | has_comparison_history) if include_legacy else is_comparison)
    elif project_type == "evaluation":
        query = query.filter(~is_comparison)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        query = query.filter(
            or_(
                Project.project_name.like(pattern),
                Project.tender_unit.like(pattern),
                searchable_remark.like(pattern),
            )
        )
    query = query.order_by(Project.create_time.desc(), Project.id.desc())
    if limit is not None:
        query = query.limit(limit)
    projects = query.all()
    data = [_project_out(project, history, archive=project_type == "comparison")
            for project, history in projects]
    if data and include_file_counts:
        _add_file_counts(db, data)
    return success_response(data)


@router.get("/stats")
def get_project_stats(db: Session = Depends(get_db)):
    project_count = db.query(Project).count()
    comparisons = db.query(Project).filter(is_comparison).count()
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
            "comparison_projects": comparisons,
            "evaluation_projects": project_count - comparisons,
            "uploaded_files_count": uploaded_files_count,
            "completed_evaluations": completed_evaluations,
            "pending_tasks": pending_tasks,
        }
    )


@router.get("/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db)):
    row = db.query(Project, has_comparison_history).filter(Project.id == project_id).first()
    if not row:
        return error_response("项目不存在", code=404, status_code=404)

    return success_response(_project_out(*row))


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
