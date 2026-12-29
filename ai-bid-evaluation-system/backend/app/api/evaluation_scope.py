"""Bind evaluation HTTP requests to one evaluation project, including legacy tools."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria

from app.core.database import get_db
from app.models import (
    AIScoreResult, DocumentChunk, EvaluationHistoryRun, EvaluationTask, EvidenceCandidate,
    Project, ScoreItem, ScoreRuleNode, StructuredScoreRule, UploadedFile,
)
from app.services.project_scope import project_type
from app.workflow.lifecycle import COMPARISON_PREFIX, evaluation_only

# Some tools address resources directly rather than taking a project ID.
_RESOURCES = {
    "project_id": Project,
    "file_id": UploadedFile,
    "chunk_id": DocumentChunk,
    "score_item_id": ScoreItem,
    "rule_id": StructuredScoreRule,
    "result_id": AIScoreResult,
    "evaluation_task_id": EvaluationTask,
    "history_run_id": EvaluationHistoryRun,
}

# Older projects may contain both types of records. Keep broad evaluation
# queries (including bulk changes) away from comparison rows in those projects.
_EVALUATION_ROWS = tuple(
    with_loader_criteria(model, evaluation_only(model.selection_hash), include_aliases=True)
    for model in (EvaluationTask, EvaluationHistoryRun, ScoreItem, StructuredScoreRule,
                  ScoreRuleNode, EvidenceCandidate, AIScoreResult)
)


def _exclude_comparisons(state):
    if state.is_select or state.is_update or state.is_delete:
        state.statement = state.statement.options(*_EVALUATION_ROWS)


def require_evaluation_scope(request: Request, db: Session = Depends(get_db)):
    path, query = request.path_params, request.query_params
    if not path:  # Shared model catalog, health and title formats.
        yield
        return
    if query.get("selection_hash", "").strip().lower().startswith(COMPARISON_PREFIX):
        raise HTTPException(400, "对标记录不能用于评标")

    # Join only on IDs. Never load documents or history snapshots for this check.
    params = {k: query[k] for k in ("file_id", "evaluation_task_id", "history_run_id") if k in query}
    params.update(path)
    if "task_id" in path:
        params["evaluation_task_id"] = path["task_id"]
    if "history_run_id" in path:
        # These item IDs refer to the frozen snapshot, not necessarily a live row.
        params.pop("score_item_id", None)
    owner = db.query(Project)
    for key, model in _RESOURCES.items():
        if key not in params:
            continue
        value = str(params[key])
        if not value.isdecimal() or len(value) > 18:
            raise HTTPException(400, "无效的评标资源编号")
        if model is not Project:
            owner = owner.join(model, model.project_id == Project.id)
        owner = owner.filter(model.id == int(value))

    event.listen(db, "do_orm_execute", _exclude_comparisons)
    try:
        project = owner.first()
        if not project:
            raise HTTPException(404, "评标项目或相关记录不存在")
        if project_type(project) != "evaluation":
            raise HTTPException(400, "该项目仅支持 AI 对标，请进入评标项目执行此操作")
        yield
    finally:
        event.remove(db, "do_orm_execute", _exclude_comparisons)
