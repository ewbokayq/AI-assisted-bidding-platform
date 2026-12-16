import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.project import Project
from app.services.score_rule_query_service import score_rule_query_service
from app.utils.response import error_response, success_response


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/score-rule-nodes", tags=["score-rule-nodes"])


@router.get("/project/{project_id}")
def get_project_score_rule_nodes(
    project_id: int,
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    evaluation_task_id: int | None = Query(None, description="评标任务 ID，优先于 selection_hash"),
    file_id: int | None = Query(None, description="招标文件 ID（source_file_id）"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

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
    except Exception as exc:
        logger.exception("查询评分规则树失败：project_id=%s", project_id)
        return error_response(f"查询评分规则失败：{exc}", code=500, status_code=500)

    return success_response(tree)


@router.get("/task/{evaluation_task_id}")
def get_task_score_rule_nodes(
    evaluation_task_id: int,
    file_id: int | None = Query(None, description="招标文件 ID（source_file_id）"),
    db: Session = Depends(get_db),
):
    try:
        tree = score_rule_query_service.load_score_rule_tree(
            db,
            evaluation_task_id=evaluation_task_id,
            file_id=file_id,
        )
    except ValueError as exc:
        status_code = 404 if str(exc) == "评标任务不存在" else 400
        return error_response(str(exc), code=status_code, status_code=status_code)
    except Exception as exc:
        logger.exception("查询评分规则树失败：evaluation_task_id=%s", evaluation_task_id)
        return error_response(f"查询评分规则失败：{exc}", code=500, status_code=500)

    return success_response(tree)
