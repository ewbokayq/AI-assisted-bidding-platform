import logging
import traceback
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.workflow.lifecycle import evaluation_only
from app.models.chunk_strategy_confirmation import ChunkStrategyConfirmation
from app.models.project import Project
from app.models.evaluation_task import EvaluationTask
from app.schemas.evaluation import EvaluationRunRequest
from app.services.evaluation_preflight_service import evaluation_preflight_service
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.utils.friendly_error import to_friendly_message
from app.utils.response import error_response, success_response


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


class ChunkModeChoice(BaseModel):
    file_id: int
    mode: str = "plain"


class ChunkModeRequest(BaseModel):
    tender_file_ids: list[int] = Field(default_factory=list)
    bid_file_ids: list[int] = Field(default_factory=list)
    files: list[ChunkModeChoice] = Field(default_factory=list)
    history_run_id: int | None = Field(
        default=None,
        description="绑定的评标运行 ID；确认/恢复必须与当前任务一致，防止串单",
    )


def _resolve_bound_history_run_id(task: EvaluationTask, history_run_id: int | None) -> int | None:
    context = evaluation_workflow_service._load_task_context(task)
    bound = context.get("history_run_id")
    try:
        bound_id = int(bound) if bound not in (None, "") else None
    except (TypeError, ValueError):
        bound_id = None
    if history_run_id is None:
        return bound_id
    try:
        requested = int(history_run_id)
    except (TypeError, ValueError):
        return None
    if bound_id is not None and bound_id != requested:
        return None
    return requested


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


def _log_run_request(
    project_id: int,
    tender_file_ids: list[int],
    bid_file_ids: list[int],
    rerun_all: bool,
) -> str:
    selection_hash = evaluation_workflow_service.compute_selection_hash(
        project_id,
        tender_file_ids,
        bid_file_ids,
    )
    selection_key = evaluation_workflow_service.compute_selection_key(
        project_id,
        tender_file_ids,
        bid_file_ids,
    )
    logger.info(
        "收到一键评标 run 请求：project_id=%s tender_file_ids=%s bid_file_ids=%s rerun_all=%s selection_key=%s selection_hash=%s",
        project_id,
        tender_file_ids,
        bid_file_ids,
        rerun_all,
        selection_key,
        selection_hash,
    )
    return selection_hash


def _log_existing_task_status(db: Session, project_id: int, selection_hash: str) -> None:
    task = evaluation_workflow_service.get_task_by_selection_hash(db, project_id, selection_hash)
    if not task:
        logger.info("当前文件组合无历史任务：project_id=%s selection_hash=%s", project_id, selection_hash)
        return
    logger.info(
        "当前文件组合任务状态：project_id=%s task_id=%s status=%s selection_hash=%s",
        project_id,
        task.id,
        task.status,
        task.selection_hash,
    )


def _friendly_db_error(exc: Exception) -> tuple[str, int]:
    error_text = str(exc)
    if "Duplicate entry" in error_text or "uq_evaluation_tasks_project_selection" in error_text:
        return "当前文件组合任务已存在，请勿重复提交，可刷新页面查看进度", 400
    friendly, _ = to_friendly_message(exc, default="一键AI评标启动失败")
    status_code = 400 if "重置流程状态" in friendly else 500
    return friendly, status_code


@router.get("/project/{project_id}/preflight")
def evaluation_preflight(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    llm_model_id: str | None = None,
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tender_ids = _parse_id_list(tender_file_ids) or []
    bid_ids = _parse_id_list(bid_file_ids) or []
    try:
        payload = evaluation_preflight_service.run_preflight(db, project_id, tender_ids, bid_ids, llm_model_id)
    except Exception as exc:
        logger.exception("一键评标前置校验失败：project_id=%s", project_id)
        friendly, detail = to_friendly_message(exc, default="前置校验失败")
        return error_response(friendly, code=500, status_code=500, data={"error": detail})
    return success_response(payload)


def _task_finished_at_iso(task: EvaluationTask) -> str | None:
    # finished_at 存在 steps_json 的步骤条目里；如果拿不到，兜底 update_time
    try:
        steps = json.loads(task.steps_json or "[]")
        finished_values = []
        for step in steps or []:
            finished = step.get("finished_at")
            if finished:
                finished_values.append(finished)
        if finished_values:
            # finished_at 为 isoformat，字符串比较可近似反映时间先后
            return max(finished_values)
    except Exception:
        pass
    try:
        if task.update_time:
            return task.update_time.isoformat()
    except Exception:
        pass
    return None


@router.get("/project/{project_id}/versions")
def evaluation_versions(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tasks = (
        db.query(EvaluationTask)
        .filter(EvaluationTask.project_id == project_id, evaluation_only(EvaluationTask.selection_hash))
        .order_by(EvaluationTask.update_time.desc())
        .all()
    )

    versions = []
    for task in tasks:
        if not task.selection_hash:
            continue

        tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
        tender_filenames = evaluation_workflow_service._file_names(db, tender_ids) if tender_ids else []
        bid_filenames = evaluation_workflow_service._file_names(db, bid_ids) if bid_ids else []

        versions.append(
            {
                "task_id": task.id,
                "selection_hash": task.selection_hash,
                "tender_file_ids": tender_ids,
                "bid_file_ids": bid_ids,
                "tender_file_names": tender_filenames,
                "bid_file_names": bid_filenames,
                "status": task.status,
                "finished_at": _task_finished_at_iso(task),
            }
        )

    return success_response(versions)


@router.get("/project/{project_id}")
def get_evaluation_task(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的当前选中招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的当前选中投标文件 ID"),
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
        evaluation_workflow_service.recover_stale_running_tasks(db, project_id=project_id)
        requested_model_selection = None
        selected = {}
        if llm_model_id:
            selected["llm"] = llm_model_id
        if document_parse_model_id:
            selected["document_parse"] = document_parse_model_id
        if embedding_model_id:
            selected["embedding"] = embedding_model_id
        if reranker_model_id:
            selected["reranker"] = reranker_model_id
        if selected:
            requested_model_selection = {"selected": selected, "effective": selected}
        return success_response(
            evaluation_workflow_service.get_task_state(
                db,
                project_id,
                _parse_id_list(tender_file_ids),
                _parse_id_list(bid_file_ids),
                requested_model_selection=requested_model_selection,
            )
        )
    except Exception as exc:
        logger.exception("获取评标任务状态失败：project_id=%s", project_id)
        return error_response(
            "获取评标任务状态失败",
            code=500,
            status_code=500,
            data={"error": str(exc)},
        )


@router.post("/project/{project_id}/run")
def run_evaluation(project_id: int, body: EvaluationRunRequest, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    selection_hash = ""
    try:
        tender_file_ids = list(body.tender_file_ids or [])
        bid_file_ids = list(body.bid_file_ids or [])
        selection_hash = _log_run_request(project_id, tender_file_ids, bid_file_ids, body.rerun_all)
        _log_existing_task_status(db, project_id, selection_hash)

        evaluation_workflow_service.validate_workflow_files(
            db,
            project_id,
            tender_file_ids,
            bid_file_ids,
        )
        model_selection = None
        if body.model_selection is not None:
            if hasattr(body.model_selection, "model_dump"):
                model_selection = body.model_selection.model_dump()
            elif isinstance(body.model_selection, dict):
                model_selection = body.model_selection
        task = evaluation_workflow_service.start_async(
            project_id,
            tender_file_ids=tender_file_ids,
            bid_file_ids=bid_file_ids,
            force=body.rerun_all,
            model_selection=model_selection,
        )

        payload = evaluation_workflow_service.serialize_task(task, db=db)
        payload["task_id"] = task.id
        payload["status"] = "running"
        payload["raw_status"] = "running"
        message = "任务已开始"
        logger.info(
            "一键评标 run 成功：project_id=%s task_id=%s selection_hash=%s",
            project_id,
            task.id,
            selection_hash,
        )
        return success_response(payload, message=message)
    except ValueError as exc:
        logger.warning(
            "一键评标 run 业务校验失败：project_id=%s selection_hash=%s error=%s",
            project_id,
            selection_hash,
            exc,
        )
        return error_response(str(exc), code=400, status_code=400, data={"error": str(exc)})
    except (IntegrityError, SQLAlchemyError, ValidationError) as exc:
        logger.error(
            "一键评标 run 数据层异常：project_id=%s selection_hash=%s\n%s",
            project_id,
            selection_hash,
            traceback.format_exc(),
        )
        message, status_code = _friendly_db_error(exc)
        return error_response(
            message,
            code=status_code,
            status_code=status_code,
            data={"error": str(exc)},
        )
    except Exception as exc:
        logger.error(
            "一键评标 run 未捕获异常：project_id=%s selection_hash=%s\n%s",
            project_id,
            selection_hash,
            traceback.format_exc(),
        )
        friendly, detail = to_friendly_message(exc, default="一键AI评标启动失败")
        return error_response(
            friendly,
            code=500,
            status_code=500,
            data={"error": detail or str(exc)},
        )


@router.post("/project/{project_id}/start")
def start_evaluation(
    project_id: int,
    force: bool = Query(False, description="为 true 时重新执行全部步骤"),
    tender_file_id: int | None = Query(None),
    bid_file_id: int | None = Query(None),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tender_ids = [tender_file_id] if tender_file_id else None
    bid_ids = [bid_file_id] if bid_file_id else None

    try:
        task = evaluation_workflow_service.start_async(
            project_id,
            tender_file_ids=tender_ids,
            bid_file_ids=bid_ids,
            force=force,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400, data={"error": str(exc)})

    if not tender_ids or not bid_ids:
        return error_response("请提供招标文件和投标文件", code=400, status_code=400)

    return success_response(
        evaluation_workflow_service.serialize_task(task, db=db),
        message="一键AI评标已启动",
    )


@router.post("/project/{project_id}/reset")
def reset_evaluation_task(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的当前选中招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的当前选中投标文件 ID"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tender_ids = _parse_id_list(tender_file_ids) or []
    bid_ids = _parse_id_list(bid_file_ids) or []
    try:
        evaluation_workflow_service.reset_task(db, project_id, tender_ids, bid_ids)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400, data={"error": str(exc)})
    return success_response(None, message="流程状态已重置")


@router.post("/project/{project_id}/steps/{step_key}/retry")
def retry_evaluation_step(
    project_id: int,
    step_key: str,
    tender_file_id: int | None = Query(None),
    bid_file_id: int | None = Query(None),
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    history_run_id: int | None = Query(None, description="绑定的评标运行 ID"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tender_ids = _parse_id_list(tender_file_ids) or ([tender_file_id] if tender_file_id else None)
    bid_ids = _parse_id_list(bid_file_ids) or ([bid_file_id] if bid_file_id else None)
    if not tender_ids or not bid_ids:
        return error_response("请提供招标文件和投标文件", code=400, status_code=400)

    selection_hash = evaluation_workflow_service.compute_selection_hash(
        project_id, tender_ids, bid_ids
    )
    existing = evaluation_workflow_service.get_task_by_selection_hash(
        db, project_id, selection_hash
    )
    if existing:
        bound_history_run_id = _resolve_bound_history_run_id(existing, history_run_id)
        if history_run_id is not None and bound_history_run_id is None:
            return error_response(
                "history_run_id 与当前评标任务不匹配，禁止串单重试",
                code=400,
                status_code=400,
            )

    try:
        task = evaluation_workflow_service.start_async(
            project_id,
            tender_file_ids=tender_ids,
            bid_file_ids=bid_ids,
            force=False,
            from_step_key=step_key,
            resume=True,
            model_selection=None,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400, data={"error": str(exc)})

    return success_response(
        evaluation_workflow_service.serialize_task(task, db=db),
        message=f"已从步骤「{step_key}」重新执行",
    )


@router.post("/project/{project_id}/chunk-modes")
def save_project_chunk_modes(
    project_id: int,
    body: ChunkModeRequest,
    db: Session = Depends(get_db),
):
    if not body.tender_file_ids or not body.bid_file_ids:
        return error_response("请提供招标文件和投标文件", code=400, status_code=400)
    selection_hash = evaluation_workflow_service.compute_selection_hash(
        project_id, body.tender_file_ids, body.bid_file_ids
    )
    task = evaluation_workflow_service.get_task_by_selection_hash(db, project_id, selection_hash)
    if not task:
        return error_response("当前文件组合暂无评标任务", code=404, status_code=404)
    if task.pending_action != "choose_chunk_mode":
        return error_response("当前任务不在切片方式选择步骤", code=400, status_code=400)
    bound_history_run_id = _resolve_bound_history_run_id(task, body.history_run_id)
    if body.history_run_id is not None and bound_history_run_id is None:
        return error_response(
            "history_run_id 与当前评标任务不匹配，禁止串单确认",
            code=400,
            status_code=400,
        )
    if not bound_history_run_id:
        return error_response("缺少 history_run_id，无法确认切片方式", code=400, status_code=400)
    modes = {item.file_id: item.mode for item in body.files}
    run_instance_before = None
    try:
        context_before = evaluation_workflow_service._load_task_context(task)
        run_instance_before = context_before.get("run_instance_id")
        logger.info(
            "切片方式确认恢复：project_id=%s task_id=%s run_instance_id=%s "
            "history_run_id=%s pending_action=%s",
            project_id,
            task.id,
            run_instance_before,
            bound_history_run_id,
            task.pending_action,
        )
        evaluation_workflow_service.save_chunk_modes(db, task, modes)
        # Resume current run — never force/new_run re-init (would clear chunk_modes).
        resumed_task = evaluation_workflow_service.start_async(
            project_id,
            tender_file_ids=body.tender_file_ids,
            bid_file_ids=body.bid_file_ids,
            force=False,
            from_step_key="recognize_outline",
            resume=True,
            model_selection=None,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    context_after = evaluation_workflow_service._load_task_context(resumed_task)
    logger.info(
        "切片方式确认已恢复执行：project_id=%s task_id=%s run_instance_id_before=%s "
        "run_instance_id_after=%s history_run_id=%s has_chunk_modes=%s",
        project_id,
        resumed_task.id,
        run_instance_before,
        context_after.get("run_instance_id"),
        context_after.get("history_run_id"),
        bool(context_after.get("chunk_modes")),
    )
    return success_response(
        evaluation_workflow_service.serialize_task(resumed_task, db=db),
        message="已保存切片方式并继续评标",
    )


@router.post("/project/{project_id}/resume")
def resume_evaluation(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    history_run_id: int | None = Query(None, description="绑定的评标运行 ID"),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    tender_ids = _parse_id_list(tender_file_ids) or []
    bid_ids = _parse_id_list(bid_file_ids) or []
    if not tender_ids or not bid_ids:
        return error_response("请提供招标文件和投标文件", code=400, status_code=400)

    selection_hash = evaluation_workflow_service.compute_selection_hash(project_id, tender_ids, bid_ids)
    task = evaluation_workflow_service.get_task_by_selection_hash(db, project_id, selection_hash)
    if not task:
        return error_response("当前文件组合暂无评标任务", code=404, status_code=404)
    if task.status != "awaiting_confirmation":
        return error_response("当前任务不在待确认状态，无需继续执行", code=400, status_code=400)

    bound_history_run_id = _resolve_bound_history_run_id(task, history_run_id)
    if history_run_id is not None and bound_history_run_id is None:
        return error_response(
            "history_run_id 与当前评标任务不匹配，禁止串单恢复",
            code=400,
            status_code=400,
        )
    if not bound_history_run_id:
        return error_response("缺少 history_run_id，无法继续执行", code=400, status_code=400)

    confirmation = (
        db.query(ChunkStrategyConfirmation)
        .filter(
            ChunkStrategyConfirmation.evaluation_task_id == task.id,
            ChunkStrategyConfirmation.selection_hash == selection_hash,
            ChunkStrategyConfirmation.status == "confirmed",
        )
        .order_by(ChunkStrategyConfirmation.confirmed_at.desc(), ChunkStrategyConfirmation.update_time.desc())
        .first()
    )
    if not confirmation:
        return error_response("请先确认文档大纲与切片策略", code=400, status_code=400)

    try:
        context_before = evaluation_workflow_service._load_task_context(task)
        logger.info(
            "大纲确认后恢复执行：project_id=%s task_id=%s run_instance_id=%s "
            "history_run_id=%s pending_action=%s",
            project_id,
            task.id,
            context_before.get("run_instance_id"),
            bound_history_run_id,
            task.pending_action,
        )
        resumed_task = evaluation_workflow_service.start_async(
            project_id,
            tender_file_ids=tender_ids,
            bid_file_ids=bid_ids,
            force=False,
            from_step_key="generate_chunks",
            resume=True,
            model_selection=None,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400, data={"error": str(exc)})

    return success_response(
        evaluation_workflow_service.serialize_task(resumed_task, db=db),
        message="已继续执行后续评标流程",
    )
