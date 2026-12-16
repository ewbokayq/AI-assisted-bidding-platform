from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.project import Project
from app.models.score_item import ScoreItem
from app.services.review_workbench_service import review_workbench_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/review-workbench", tags=["review-workbench"])


def _parse_id_list(value: str | None) -> list[int] | None:
    if not value:
        return None
    ids = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        ids.append(int(part))
    return ids or None


@router.get("/project/{project_id}")
def get_review_workbench(
    project_id: int,
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    light: bool = Query(True, description="轻量模式：不返回 evidence_map 与大段预览文本"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    try:
        data = review_workbench_service.get_project_workbench(
            db,
            project_id,
            bid_file_ids=_parse_id_list(bid_file_ids),
            tender_file_ids=_parse_id_list(tender_file_ids),
            light=light,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(f"加载评审工作台失败：{exc}", code=500, status_code=500)
    return success_response(data)


@router.get("/score-item/{score_item_id}")
def get_score_item_workbench_detail(
    score_item_id: int,
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID，用于计算 selection_hash"),
    selection_hash: str | None = Query(None, description="文件组合哈希，优先于 tender/bid 参数"),
    db: Session = Depends(get_db),
):
    resolved_hash = selection_hash
    if not resolved_hash:
        tender_ids = _parse_id_list(tender_file_ids) or []
        bid_ids = _parse_id_list(bid_file_ids) or []
        if tender_ids and bid_ids:
            score_item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
            if score_item:
                from app.services.evaluation_workflow_service import evaluation_workflow_service

                resolved_hash = evaluation_workflow_service.compute_selection_hash(
                    score_item.project_id,
                    tender_ids,
                    bid_ids,
                )
    try:
        data = review_workbench_service.get_score_item_detail(
            db,
            score_item_id,
            bid_file_ids=_parse_id_list(bid_file_ids),
            selection_hash=resolved_hash,
        )
    except ValueError as exc:
        status_code = 404 if str(exc) == "评分项不存在" else 400
        return error_response(str(exc), code=status_code, status_code=status_code)
    except Exception as exc:
        return error_response(f"加载评分项详情失败：{exc}", code=500, status_code=500)
    return success_response(data)
