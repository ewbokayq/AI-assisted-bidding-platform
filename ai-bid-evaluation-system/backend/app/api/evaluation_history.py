"""APIs for completed evaluation history runs."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.project import Project
from app.services.evaluation_history_service import evaluation_history_service
from app.services.evaluation_report_service import evaluation_report_service
from app.services.history_manual_score_service import history_manual_score_service
from app.services.improvement_suggestion_service import improvement_suggestion_service
from app.utils.response import error_response, success_response


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/evaluation", tags=["evaluation-history"])


class HistoryManualScoreConfirmRequest(BaseModel):
    final_score: float | int | None = None
    review_status: str | None = None
    reviewer_comment: str | None = None
    evidence_verify_status: str | None = None
    risk_verify_status: str | None = Field(
        default=None,
        description="unchecked / ignored / confirmed",
    )
    expected_version: int | None = Field(
        default=None,
        description="乐观锁版本；冲突时返回错误，避免无提示覆盖",
    )


class ImprovementSuggestionGenerateRequest(BaseModel):
    model_id: str = Field(..., description="用户明确选择的大模型 ID，禁止省略")


class ImprovementSuggestionRetryFailedRequest(BaseModel):
    model_id: str | None = Field(
        default=None,
        description="可选；默认使用该历史记录的评分模型",
    )


def _parse_id_list(value: str | None) -> list[int]:
    if not value:
        return []
    ids: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        ids.append(int(part))
    return ids


@router.get("/project/{project_id}/history")
def list_evaluation_history(
    project_id: int,
    include_all_executions: bool = Query(
        False, description="为 True 时返回同模型配置下全部执行，而不仅最新一次"
    ),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    backfill_created = 0
    try:
        # Best-effort: never let a single failed backfill break the history list.
        backfill_created = evaluation_history_service.backfill_from_existing_completed_tasks(
            db, project_id=project_id
        )
    except Exception:
        logger.exception("历史补录失败（已忽略，继续返回已有历史） project_id=%s", project_id)
        try:
            db.rollback()
        except Exception:
            pass
    try:
        payload = evaluation_history_service.list_project_history_grouped(
            db,
            project_id,
            latest_per_model_config=not include_all_executions,
        )
        payload["backfill_created"] = backfill_created
        payload["include_all_executions"] = include_all_executions
        active_runs = [
            item
            for item in (payload.get("items") or [])
            if item.get("is_active")
        ]
        payload["active_runs"] = active_runs
        return success_response(payload)
    except Exception as exc:
        logger.exception("查询评标历史失败 project_id=%s", project_id)
        return error_response("查询评标历史失败", code=500, status_code=500, data={"error": str(exc)})


@router.get("/project/{project_id}/history-match")
def match_evaluation_history(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    llm_model_id: str | None = Query(None, description="当前待执行 LLM 模型 ID"),
    document_parse_model_id: str | None = Query(None, description="当前待执行文档解析模型 ID"),
    embedding_model_id: str | None = Query(None, description="当前待执行 Embedding 模型 ID"),
    reranker_model_id: str | None = Query(None, description="当前待执行 Reranker 模型 ID"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        try:
            evaluation_history_service.backfill_from_existing_completed_tasks(db, project_id=project_id)
        except Exception:
            logger.exception("历史匹配前补录失败（已忽略） project_id=%s", project_id)
            try:
                db.rollback()
            except Exception:
                pass
        selected = {}
        if llm_model_id:
            selected["llm"] = llm_model_id
        if document_parse_model_id:
            selected["document_parse"] = document_parse_model_id
        if embedding_model_id:
            selected["embedding"] = embedding_model_id
        if reranker_model_id:
            selected["reranker"] = reranker_model_id
        requested = {"selected": selected, "effective": selected} if selected else None
        payload = evaluation_history_service.match_file_combo(
            db,
            project_id,
            _parse_id_list(tender_file_ids),
            _parse_id_list(bid_file_ids),
            requested_model_selection=requested,
        )
        return success_response(payload)
    except Exception as exc:
        logger.exception("匹配评标历史失败 project_id=%s", project_id)
        return error_response("匹配评标历史失败", code=500, status_code=500, data={"error": str(exc)})


@router.get("/project/{project_id}/history/{history_run_id}")
def get_evaluation_history_detail(project_id: int, history_run_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    return success_response(evaluation_history_service.serialize_detail(run, db=db))


@router.get("/project/{project_id}/history/{history_run_id}/results")
def get_evaluation_history_results(project_id: int, history_run_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    payload = evaluation_history_service.serialize_results(run, db=db)
    if payload.get("status") == "missing":
        return error_response(payload.get("message") or "历史评分结果不可用", code=404, status_code=404, data=payload)
    return success_response(payload)


@router.get("/project/{project_id}/history/{history_run_id}/step-views/{step_key}")
def get_evaluation_history_step_view(
    project_id: int,
    history_run_id: int,
    step_key: str,
    db: Session = Depends(get_db),
):
    """Read-only step detail for a history run. Never re-executes workflow steps."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    try:
        payload = evaluation_history_service.get_step_view(db, run, step_key)
        return success_response(payload)
    except Exception as exc:
        logger.exception(
            "查询历史步骤详情失败 project_id=%s history_run_id=%s step_key=%s",
            project_id,
            history_run_id,
            step_key,
        )
        return error_response(
            "查询历史步骤详情失败",
            code=500,
            status_code=500,
            data={"error": str(exc)},
        )


@router.get("/project/{project_id}/history/{history_run_id}/artifacts/{step_key}")
def get_evaluation_history_artifacts(
    project_id: int,
    history_run_id: int,
    step_key: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """Paginated read-only artifacts for a history run step. Never re-executes."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    try:
        from app.services.evaluation_artifact_store import evaluation_artifact_store

        artifacts = evaluation_artifact_store.list_artifacts(
            db, history_run_id=history_run_id, step_key=step_key
        )
        if not artifacts:
            return success_response(
                {
                    "history_run_id": history_run_id,
                    "step_key": step_key,
                    "available": False,
                    "message": "当前历史执行未留存该步骤的详细产物。",
                    "items": [],
                    "total": 0,
                }
            )
        primary = artifacts[0]
        meta = {}
        try:
            import json as _json

            meta = _json.loads(primary.meta_json or "{}")
        except Exception:
            meta = {}
        page = {"total": 0, "offset": offset, "limit": limit, "items": []}
        payload_body = None
        if primary.rel_path.endswith(".jsonl"):
            page = evaluation_artifact_store.read_jsonl_page(
                primary, offset=offset, limit=limit
            )
        elif primary.rel_path.endswith(".json"):
            payload_body = evaluation_artifact_store.read_json_artifact(primary)
        return success_response(
            {
                "history_run_id": history_run_id,
                "run_instance_id": run.run_instance_id,
                "step_key": step_key,
                "available": True,
                "artifact_type": primary.artifact_type,
                "name": primary.name,
                "content_hash": primary.content_hash,
                "byte_size": primary.byte_size,
                "meta": meta,
                "artifacts": [
                    {
                        "id": item.id,
                        "artifact_type": item.artifact_type,
                        "name": item.name,
                        "rel_path": item.rel_path,
                        "content_hash": item.content_hash,
                        "byte_size": item.byte_size,
                    }
                    for item in artifacts
                ],
                "page": page,
                "payload": payload_body,
            }
        )
    except FileNotFoundError:
        return error_response("产物文件不存在或已被清理", code=404, status_code=404)
    except Exception as exc:
        logger.exception(
            "查询历史产物失败 project_id=%s history_run_id=%s step_key=%s",
            project_id,
            history_run_id,
            step_key,
        )
        return error_response(
            "查询历史产物失败",
            code=500,
            status_code=500,
            data={"error": str(exc)},
        )


@router.get("/project/{project_id}/history/{history_run_id}/score-items/{score_item_id}")
def get_evaluation_history_score_item(
    project_id: int,
    history_run_id: int,
    score_item_id: int,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    detail = evaluation_history_service.get_score_item_detail_from_snapshot(run, score_item_id, db=db)
    if not detail or detail.get("status") == "missing":
        return error_response("历史评分项不存在", code=404, status_code=404)
    return success_response(detail)


@router.put("/project/{project_id}/history/{history_run_id}/score-items/{score_item_id}/confirm")
def confirm_history_manual_score(
    project_id: int,
    history_run_id: int,
    score_item_id: int,
    payload: HistoryManualScoreConfirmRequest,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        row = history_manual_score_service.confirm(
            db,
            project_id=project_id,
            history_run_id=history_run_id,
            score_item_id=score_item_id,
            final_score=payload.final_score,
            review_status=payload.review_status,
            reviewer_comment=payload.reviewer_comment,
            evidence_verify_status=payload.evidence_verify_status,
            risk_verify_status=payload.risk_verify_status,
            expected_version=payload.expected_version,
        )
        return success_response(row, message="人工评分已保存")
    except ValueError as exc:
        message = str(exc)
        code = 409 if "版本" in message or "其他人" in message else 400
        return error_response(message, code=code, status_code=code)
    except Exception as exc:
        logger.exception(
            "保存历史人工评分失败 project_id=%s history_run_id=%s score_item_id=%s",
            project_id,
            history_run_id,
            score_item_id,
        )
        return error_response("保存人工评分失败", code=500, status_code=500, data={"error": str(exc)})


@router.get(
    "/project/{project_id}/history/{history_run_id}/score-items/{score_item_id}/improvement-suggestion"
)
def get_history_improvement_suggestion(
    project_id: int,
    history_run_id: int,
    score_item_id: int,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        payload = improvement_suggestion_service.get_for_score_item(
            db,
            project_id=project_id,
            history_run_id=history_run_id,
            score_item_id=score_item_id,
        )
        return success_response(payload)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    except Exception as exc:
        logger.exception(
            "查询补强建议失败 project_id=%s history_run_id=%s score_item_id=%s",
            project_id,
            history_run_id,
            score_item_id,
        )
        return error_response("查询补强建议失败", code=500, status_code=500, data={"error": str(exc)})


@router.get(
    "/project/{project_id}/history/{history_run_id}/improvement-suggestions/progress"
)
def get_history_improvement_progress(
    project_id: int,
    history_run_id: int,
    db: Session = Depends(get_db),
):
    """Per-score-item improvement generation progress + enriched failed_items."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    run = evaluation_history_service.get_run(db, project_id, history_run_id)
    if not run:
        return error_response("历史评标记录不存在", code=404, status_code=404)
    try:
        progress = improvement_suggestion_service.progress_for_history_run(
            db,
            history_run_id=history_run_id,
        )
        return success_response(progress)
    except Exception as exc:
        logger.exception(
            "查询补强建议进度失败 project_id=%s history_run_id=%s",
            project_id,
            history_run_id,
        )
        return error_response("查询补强建议进度失败", code=500, status_code=500, data={"error": str(exc)})


@router.post(
    "/project/{project_id}/history/{history_run_id}/improvement-suggestions/retry-failed"
)
def retry_failed_history_improvement_suggestions(
    project_id: int,
    history_run_id: int,
    payload: ImprovementSuggestionRetryFailedRequest,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        result = improvement_suggestion_service.retry_failed_for_history_run(
            db,
            project_id=project_id,
            history_run_id=history_run_id,
            model_id=payload.model_id,
        )
        return success_response(result, message="已重试失败的补强建议")
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        logger.exception(
            "重试失败补强建议异常 project_id=%s history_run_id=%s",
            project_id,
            history_run_id,
        )
        return error_response("重试失败补强建议失败", code=500, status_code=500, data={"error": str(exc)})


@router.get("/project/{project_id}/history/{history_run_id}/report")
def get_history_evaluation_report(project_id: int, history_run_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        payload = evaluation_report_service.get_report(db, project_id, history_run_id)
        return success_response(payload)
    except ValueError as exc:
        return error_response(str(exc), code=404, status_code=404)
    except Exception as exc:
        logger.exception("读取评标报告失败 project_id=%s history_run_id=%s", project_id, history_run_id)
        return error_response("读取评标报告失败", code=500, status_code=500, data={"error": str(exc)})


@router.post("/project/{project_id}/history/{history_run_id}/report/generate")
def generate_history_evaluation_report(
    project_id: int,
    history_run_id: int,
    force: bool = Query(False, description="是否强制重新生成"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        payload = evaluation_report_service.ensure_report(
            db, project_id, history_run_id, force=force
        )
        return success_response(payload, message="报告已就绪" if payload.get("status") == "completed" else "报告生成中")
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        logger.exception("生成评标报告失败 project_id=%s history_run_id=%s", project_id, history_run_id)
        return error_response("生成评标报告失败", code=500, status_code=500, data={"error": str(exc)})


@router.post(
    "/project/{project_id}/history/{history_run_id}/score-items/{score_item_id}/improvement-suggestion/generate"
)
def generate_history_improvement_suggestion(
    project_id: int,
    history_run_id: int,
    score_item_id: int,
    payload: ImprovementSuggestionGenerateRequest,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)
    try:
        result = improvement_suggestion_service.start_generate(
            db,
            project_id=project_id,
            history_run_id=history_run_id,
            score_item_id=score_item_id,
            model_id=payload.model_id,
        )
        return success_response(result, message="已开始生成补强建议")
    except ValueError as exc:
        message = str(exc)
        code = 409 if "正在生成" in message else 400
        return error_response(message, code=code, status_code=code)
    except Exception as exc:
        logger.exception(
            "启动补强建议生成失败 project_id=%s history_run_id=%s score_item_id=%s model_id=%s",
            project_id,
            history_run_id,
            score_item_id,
            payload.model_id,
        )
        return error_response("启动补强建议生成失败", code=500, status_code=500, data={"error": str(exc)})
