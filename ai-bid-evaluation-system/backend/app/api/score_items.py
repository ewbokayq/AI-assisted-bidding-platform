from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.models.uploaded_file import UploadedFile
from app.schemas.score_item import ScoreItemOut
from app.schemas.score_rule_node import ScoreRuleNodeOut
from app.services.score_item_extract_service import SCORE_RULES_CLEANUP_HINT, score_item_extract_service
from app.services.score_rule_query_service import score_rule_query_service
from app.services.score_rule_tree_builder import build_rule_tree, build_tree_from_score_items, format_node_label
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/score-items", tags=["score-items"])


@router.post("/extract/{file_id}")
def extract_score_items(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)
    if uploaded_file.file_type != "tender":
        return error_response("只有招标文件可以提取评分项", code=400, status_code=400)

    try:
        items, cleanup = score_item_extract_service.extract(
            db=db,
            project_id=uploaded_file.project_id,
            tender_file_id=file_id,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(f"评分项抽取失败：{exc}", code=500, status_code=500)

    data = [ScoreItemOut.model_validate(item).model_dump(mode="json") for item in items]
    message = "success"
    if cleanup.get("had_existing"):
        message = SCORE_RULES_CLEANUP_HINT
    if cleanup.get("quality_warnings"):
        message = f"提取完成，有 {len(cleanup['quality_warnings'])} 条质量提示；可继续评标，请核对原始表格"
    return success_response({"total": len(data), "items": data, "cleanup": cleanup}, message=message)


@router.get("/project/{project_id}")
def get_project_score_items(project_id: int, db: Session = Depends(get_db)):
    items = (
        db.query(ScoreItem)
        .filter(ScoreItem.project_id == project_id, ScoreItem.live_clause())
        .order_by(ScoreItem.file_id.asc(), ScoreItem.item_index.asc())
        .all()
    )
    data = [ScoreItemOut.model_validate(item).model_dump(mode="json") for item in items]
    return success_response(data)


@router.get("/file/{file_id}")
def get_file_score_items(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    items = (
        db.query(ScoreItem)
        .filter(ScoreItem.file_id == file_id, ScoreItem.live_clause())
        .order_by(ScoreItem.item_index.asc())
        .all()
    )
    data = [ScoreItemOut.model_validate(item).model_dump(mode="json") for item in items]
    return success_response(data)


@router.get("/tree/file/{file_id}")
def get_file_score_rule_tree(
    file_id: int,
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    evaluation_task_id: int | None = Query(None, description="评标任务 ID"),
    db: Session = Depends(get_db),
):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    try:
        tree = score_rule_query_service.load_score_rule_tree(
            db,
            project_id=uploaded_file.project_id,
            evaluation_task_id=evaluation_task_id,
            selection_hash=selection_hash,
            file_id=file_id,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    return success_response(tree)


@router.get("/tree/project/{project_id}")
def get_project_score_rule_tree(
    project_id: int,
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    evaluation_task_id: int | None = Query(None, description="评标任务 ID"),
    file_id: int | None = Query(None, description="招标文件 ID"),
    db: Session = Depends(get_db),
):
    try:
        tree = score_rule_query_service.load_score_rule_tree(
            db,
            project_id=project_id,
            evaluation_task_id=evaluation_task_id,
            selection_hash=selection_hash,
            file_id=file_id,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    return success_response(tree)


@router.delete("/file/{file_id}")
def delete_file_score_items(file_id: int, db: Session = Depends(get_db)):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)

    try:
        cleanup = score_item_extract_service.clear_score_rules_and_downstream(
            db,
            uploaded_file.project_id,
            file_id,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        return error_response(f"删除评分规则失败：{exc}", code=500, status_code=500)
    return success_response(cleanup, message="评分规则及下游数据已清理")


_build_rule_tree = build_rule_tree
_build_tree_from_score_items = build_tree_from_score_items
_format_node_label = format_node_label
