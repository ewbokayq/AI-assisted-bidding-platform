import hashlib
import json
import logging
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.ai_score_result import AIScoreResult
from app.models.chunk_strategy_confirmation import ChunkStrategyConfirmation
from app.models.document_chunk import DocumentChunk
from app.models.document_outline_profile import DocumentOutlineProfile
from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.evaluation_task import EvaluationTask
from app.models.evidence_candidate import EvidenceCandidate
from app.models.parsed_document import ParsedDocument
from app.models.project import Project
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile
from app.services.ai_scoring_service import ai_scoring_service
from app.services.chunk_service import chunk_service
from app.services.chunk_strategy_service import chunk_strategy_service
from app.services.document_outline_service import document_outline_service
from app.services.document_parse_service import document_parse_service
from app.services.embedding_service import embedding_service
from app.services.report_export_service import report_export_service
from app.services.evidence_rerank_service import evidence_rerank_service
from app.services.llm_client import llm_client
from app.services.model_health_service import model_health_service
from app.services.model_registry import CATEGORY_LLM, get_model
from app.services.model_runtime import (
    resolve_llm_model_id_from_selection,
    use_model_selection,
    use_workflow_runtime,
)
from app.services.model_selection_service import model_selection_service
from app.services.evaluation_history_service import evaluation_history_service
from app.services.improvement_suggestion_service import improvement_suggestion_service
from app.services.reranker_service import reranker_service
from app.services.score_item_extract_service import SCORE_RULES_CLEANUP_HINT, score_item_extract_service
from app.services.tender_aspect_policy import validate_tender_upload_filename
from app.services.vector_index_service import vector_index_service
from app.services.vector_store_service import vector_store_service


logger = logging.getLogger(__name__)

WORKFLOW_STEPS = [
    {"key": "parse_files", "name": "解析文件"},
    {"key": "recognize_outline", "name": "文档大纲识别"},
    {"key": "confirm_outline_strategy", "name": "用户确认大纲与切片策略"},
    {"key": "generate_chunks", "name": "生成切片"},
    {"key": "extract_score_rules", "name": "提取评分规则"},
    {"key": "vector_index", "name": "建立向量索引"},
    {"key": "reranker_search", "name": "Reranker精排检索"},
    {"key": "ai_score", "name": "AI评分"},
    {"key": "improvement_suggestions", "name": "AI投标文件补强建议生成"},
    {"key": "generate_report", "name": "报告生成"},
]


@dataclass(frozen=True)
class WorkflowContext:
    project_id: int
    tender_file_ids: list[int]
    bid_file_ids: list[int]
    selection_hash: str = ""
    evaluation_task_id: int = 0
    # Persisted task model snapshot; must be re-bound inside ThreadPool workers
    # because contextvars do not cross ThreadPoolExecutor threads.
    model_selection: dict | None = None


class WorkflowStepError(ValueError):
    def __init__(self, message: str, *, error_detail: dict | None = None):
        super().__init__(message)
        self.error_detail = error_detail or {}

DELETED_FILE_MESSAGE = "选择的文件已被删除，请刷新文件列表后重新选择。"
PIPELINE_STEP_KEYS = {
    "parse_files",
    "recognize_outline",
    "confirm_outline_strategy",
    "generate_chunks",
    "extract_score_rules",
    "vector_index",
    "reranker_search",
    "ai_score",
    "improvement_suggestions",
    "generate_report",
}
STALE_TASK_MESSAGE = "任务长时间无进度，已自动标记失败，请重新执行。"
HEARTBEAT_TASK_MESSAGE = "任务长时间无心跳，已自动标记失败，请重新执行。"
RESTART_INTERRUPTED_MESSAGE = "服务重启导致任务中断，需要重新执行。"
HEARTBEAT_INTERVAL_SECONDS = 60
NOT_STARTED_MESSAGE = "当前文件组合尚未执行AI评标"
COMPLETED_RERUN_HINT = "当前文件组合已完成AI评标。如需重跑，请点击重新全部执行。"
COMPLETED_ALREADY_MESSAGE = "当前文件组合已完成评标，如需重新执行请点击重新全部执行。"
RUNNING_MESSAGE = "当前文件组合正在执行AI评标"
DUPLICATE_TASK_MESSAGE = "当前文件组合任务已存在，请勿重复提交，可刷新页面查看进度"

_running_lock = threading.Lock()
_running_projects: set[str] = set()


class WorkflowPauseSignal(ValueError):
    def __init__(self, message: str, *, result: dict | None = None):
        super().__init__(message)
        self.result = result or {}


class EvaluationWorkflowService:
    def _running_key(self, project_id: int, selection_hash: str) -> str:
        return f"{project_id}:{selection_hash}"

    def get_task(self, db: Session, project_id: int) -> EvaluationTask | None:
        return (
            db.query(EvaluationTask)
            .filter(EvaluationTask.project_id == project_id)
            .order_by(EvaluationTask.update_time.desc())
            .first()
        )

    def get_task_by_selection_hash(
        self,
        db: Session,
        project_id: int,
        selection_hash: str,
    ) -> EvaluationTask | None:
        return (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.project_id == project_id,
                EvaluationTask.selection_hash == selection_hash,
            )
            .first()
        )

    def get_latest_task_for_selection_hash(
        self,
        db: Session,
        project_id: int,
        selection_hash: str,
    ) -> EvaluationTask | None:
        """
        返回用于展示的“最新评标任务”：
        - 若存在 completed：返回最新 completed（按 update_time desc）
        - 否则若存在 running：返回最新 running
        - 否则若存在 failed：返回最新 failed
        - 否则返回任意任务（兜底）
        """
        completed = (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.project_id == project_id,
                EvaluationTask.selection_hash == selection_hash,
                EvaluationTask.status == "completed",
            )
            .order_by(EvaluationTask.update_time.desc())
            .first()
        )
        if completed:
            return completed

        running = (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.project_id == project_id,
                EvaluationTask.selection_hash == selection_hash,
                EvaluationTask.status == "running",
            )
            .order_by(EvaluationTask.update_time.desc())
            .first()
        )
        if running:
            return running

        failed = (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.project_id == project_id,
                EvaluationTask.selection_hash == selection_hash,
                EvaluationTask.status == "failed",
            )
            .order_by(EvaluationTask.update_time.desc())
            .first()
        )
        if failed:
            return failed

        return self.get_task_by_selection_hash(db, project_id, selection_hash)

    def recover_interrupted_tasks_on_startup(self, db: Session) -> int:
        if not settings.EVALUATION_MARK_RUNNING_TASKS_FAILED_ON_STARTUP:
            return 0

        now = datetime.now()
        recovered = 0
        for task in db.query(EvaluationTask).filter(EvaluationTask.status == "running").all():
            steps = self._load_steps(task)
            for step in steps:
                if step["status"] == "running":
                    step["status"] = "failed"
                    step["message"] = RESTART_INTERRUPTED_MESSAGE
                    step["finished_at"] = now.isoformat()
            task.status = "failed"
            task.current_step = None
            task.error_message = RESTART_INTERRUPTED_MESSAGE
            self._persist_task(db, task, steps)
            run_key = self._running_key(task.project_id, task.selection_hash or "")
            with _running_lock:
                _running_projects.discard(run_key)
            recovered += 1
            logger.warning(
                "服务重启后标记中断的一键评标任务：project_id=%s task_id=%s",
                task.project_id,
                task.id,
            )
        return recovered

    def recover_stale_running_tasks(self, db: Session, project_id: int | None = None) -> int:
        stale_timeout = settings.EVALUATION_TASK_STALE_TIMEOUT
        heartbeat_timeout = settings.EVALUATION_TASK_HEARTBEAT_TIMEOUT
        if stale_timeout is None and heartbeat_timeout is None:
            return 0

        now = datetime.now()
        query = db.query(EvaluationTask).filter(EvaluationTask.status == "running")
        if project_id is not None:
            query = query.filter(EvaluationTask.project_id == project_id)
        recovered = 0
        for task in query.all():
            run_key = self._running_key(task.project_id, task.selection_hash or "")
            with _running_lock:
                if run_key in _running_projects:
                    continue

            failure_message: str | None = None
            failure_reason = ""
            if stale_timeout is not None:
                updated_at = task.update_time or task.create_time
                if updated_at and updated_at <= now - timedelta(seconds=stale_timeout):
                    failure_message = STALE_TASK_MESSAGE
                    failure_reason = "stale"

            if failure_message is None and heartbeat_timeout is not None:
                heartbeat_at = self._get_task_heartbeat_at(task)
                if heartbeat_at and heartbeat_at <= now - timedelta(seconds=heartbeat_timeout):
                    failure_message = HEARTBEAT_TASK_MESSAGE
                    failure_reason = "heartbeat"

            if failure_message is None:
                continue

            steps = self._load_steps(task)
            for step in steps:
                if step["status"] == "running":
                    step["status"] = "failed"
                    step["message"] = failure_message
                    step["finished_at"] = now.isoformat()
            task.status = "failed"
            task.current_step = None
            task.error_message = failure_message
            self._persist_task(db, task, steps)
            with _running_lock:
                _running_projects.discard(run_key)
            recovered += 1
            logger.warning(
                "已恢复卡住的一键评标任务：project_id=%s reason=%s task_id=%s",
                task.project_id,
                failure_reason,
                task.id,
            )
        return recovered

    def _get_task_heartbeat_at(self, task: EvaluationTask) -> datetime | None:
        if task.context_json:
            try:
                context = json.loads(task.context_json)
            except Exception:
                context = {}
            raw = context.get("last_heartbeat_at")
            if raw:
                try:
                    return datetime.fromisoformat(str(raw))
                except ValueError:
                    pass
        return task.update_time or task.create_time

    def _touch_task_activity(self, task_id: int) -> None:
        """Bump evaluation_tasks.update_time so stale recovery sees live long steps."""
        if not task_id:
            return
        db = SessionLocal()
        try:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()
            if not task or task.status != "running":
                return
            task.update_time = datetime.now()
            db.commit()
        except Exception:
            logger.exception("更新评标任务活动时间失败：task_id=%s", task_id)
        finally:
            db.close()

    def _touch_task_heartbeat(self, task_id: int) -> None:
        if settings.EVALUATION_TASK_HEARTBEAT_TIMEOUT is None or not task_id:
            return
        db = SessionLocal()
        try:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()
            if not task or task.status != "running":
                return
            context: dict = {}
            if task.context_json:
                try:
                    context = json.loads(task.context_json)
                except Exception:
                    context = {}
            context["last_heartbeat_at"] = datetime.now().isoformat()
            task.context_json = json.dumps(context, ensure_ascii=False)
            task.update_time = datetime.now()
            db.commit()
        except Exception:
            logger.exception("更新评标任务心跳失败：task_id=%s", task_id)
        finally:
            db.close()

    def _task_contains_file_id(self, task: EvaluationTask, file_id: int) -> bool:
        tender_ids, bid_ids = self._read_selected_file_ids(task)
        if file_id in tender_ids or file_id in bid_ids:
            return True
        if task.tender_file_id == file_id or task.bid_file_id == file_id:
            return True
        return False

    def get_tasks_containing_file(self, db: Session, project_id: int, file_id: int) -> list[EvaluationTask]:
        tasks = db.query(EvaluationTask).filter(EvaluationTask.project_id == project_id).all()
        return [task for task in tasks if self._task_contains_file_id(task, file_id)]

    def collect_report_paths_from_tasks(self, tasks: list[EvaluationTask]) -> list[Path]:
        paths: list[Path] = []
        seen: set[str] = set()
        for task in tasks:
            if not task.context_json:
                continue
            try:
                context = json.loads(task.context_json)
            except Exception:
                continue
            for key in ("excel_path", "word_path"):
                raw_path = context.get(key)
                if not raw_path:
                    continue
                normalized = str(raw_path)
                if normalized in seen:
                    continue
                seen.add(normalized)
                paths.append(Path(raw_path))
        return paths

    def discard_running_reservation(self, project_id: int, selection_hash: str | None = None) -> None:
        """Drop in-memory running reservation(s) so delete/cancel can proceed."""
        with _running_lock:
            if selection_hash is not None:
                _running_projects.discard(self._running_key(project_id, selection_hash or ""))
                return
            prefix = f"{project_id}:"
            for key in list(_running_projects):
                if key.startswith(prefix):
                    _running_projects.discard(key)

    def prepare_tasks_for_project_deletion(self, db: Session, project_id: int) -> int:
        """Cancel all non-terminal evaluation_tasks for a project (delete-independent of flow health)."""
        tasks = (
            db.query(EvaluationTask)
            .filter(EvaluationTask.project_id == project_id)
            .all()
        )
        self.discard_running_reservation(project_id)
        now = datetime.now().isoformat()
        cancelled = 0
        for task in tasks:
            if (task.status or "") in {"completed", "cancelled"}:
                continue
            steps = self._load_steps(task)
            for step in steps:
                if step.get("status") == "running":
                    step["status"] = "cancelled"
                    step["message"] = "项目删除，任务已取消"
                    step["finished_at"] = now
            task.status = "cancelled"
            task.current_step = None
            task.pending_action = None
            task.error_message = "项目删除，评标任务已取消"
            self._persist_task(db, task, steps)
            cancelled += 1
            logger.info(
                "项目删除前取消评标任务：project_id=%s task_id=%s status_was_non_terminal selection_hash=%s",
                project_id,
                task.id,
                task.selection_hash,
            )
        if tasks:
            db.flush()
        return cancelled

    def prepare_tasks_for_file_deletion(self, db: Session, tasks: list[EvaluationTask]) -> None:
        now = datetime.now().isoformat()
        for task in tasks:
            run_key = self._running_key(task.project_id, task.selection_hash or "")
            with _running_lock:
                _running_projects.discard(run_key)
            if task.status != "running":
                continue
            steps = self._load_steps(task)
            for step in steps:
                if step["status"] == "running":
                    step["status"] = "cancelled"
                    step["message"] = "文件已删除，任务已取消"
                    step["finished_at"] = now
            task.status = "cancelled"
            task.current_step = None
            task.error_message = "关联文件已删除，任务已取消"
            self._persist_task(db, task, steps)
            logger.info(
                "文件删除前取消运行中评标任务：project_id=%s task_id=%s selection_hash=%s",
                task.project_id,
                task.id,
                task.selection_hash,
            )
        if tasks:
            db.flush()

    def _raise_if_project_delete_cancelled(self, project_id: int, history_run_id: int | None) -> None:
        """Cooperative cancel: stop before next step when project delete requested."""
        from app.services.evaluation_worker_pool import evaluation_worker_pool

        if evaluation_worker_pool.is_project_cancel_requested(project_id):
            raise ValueError("项目删除，评标执行已取消")
        if not history_run_id:
            return
        check_db = SessionLocal()
        try:
            run = (
                check_db.query(EvaluationHistoryRun)
                .filter(EvaluationHistoryRun.id == int(history_run_id))
                .first()
            )
            if run and (run.status or "") == "cancelled":
                raise ValueError("项目删除，评标执行已取消")
        finally:
            check_db.close()

    def remove_tasks_for_file_deletion(self, db: Session, project_id: int, file_id: int) -> int:
        tasks = self.get_tasks_containing_file(db, project_id, file_id)
        if not tasks:
            return 0
        task_ids = [task.id for task in tasks]
        for task in tasks:
            tender_ids, bid_ids = self._read_selected_file_ids(task)
            logger.info(
                "文件删除后移除评标任务：project_id=%s file_id=%s task_id=%s selection_hash=%s tender_file_ids=%s bid_file_ids=%s",
                project_id,
                file_id,
                task.id,
                task.selection_hash,
                tender_ids,
                bid_ids,
            )
        deleted = (
            db.query(EvaluationTask)
            .filter(EvaluationTask.id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        if deleted:
            db.flush()
        logger.info(
            "文件删除后评标任务清理完成：project_id=%s file_id=%s related_task_ids=%s removed_tasks=%s",
            project_id,
            file_id,
            task_ids,
            deleted,
        )
        return deleted

    def cleanup_after_file_deleted(self, db: Session, project_id: int, file_id: int) -> int:
        return self.remove_tasks_for_file_deletion(db, project_id, file_id)

    def reset_task(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> None:
        if not tender_file_ids or not bid_file_ids:
            raise ValueError("请先选择招标文件和投标文件")
        selection_hash = self.compute_selection_hash(project_id, tender_file_ids, bid_file_ids)
        run_key = self._running_key(project_id, selection_hash)
        with _running_lock:
            _running_projects.discard(run_key)
        task = self.get_task_by_selection_hash(db, project_id, selection_hash)
        if not task:
            return
        steps = self._load_steps(task)
        now = datetime.now().isoformat()
        for step in steps:
            if step["status"] == "running":
                step["status"] = "failed"
                step["message"] = "用户手动重置流程状态"
                step["finished_at"] = now
        task.status = "cancelled"
        task.current_step = None
        task.pending_action = None
        task.error_message = "流程状态已重置"
        self._persist_task(db, task, steps)
        logger.info(
            "已重置评标任务：project_id=%s selection_hash=%s tender=%s bid=%s",
            project_id,
            selection_hash,
            tender_file_ids,
            bid_file_ids,
        )

    def get_or_create_task(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> EvaluationTask:
        self.recover_stale_running_tasks(db, project_id=project_id)
        selection_hash = self.compute_selection_hash(project_id, tender_file_ids, bid_file_ids)
        task = self.get_task_by_selection_hash(db, project_id, selection_hash)
        if task:
            return task
        task = EvaluationTask(
            project_id=project_id,
            status="pending",
            current_step=None,
            steps_json=json.dumps(self._default_steps(), ensure_ascii=False),
            error_message=None,
            selection_hash=selection_hash,
        )
        self._persist_selected_file_ids(task, tender_file_ids, bid_file_ids)
        db.add(task)
        try:
            db.commit()
            db.refresh(task)
        except IntegrityError:
            db.rollback()
            task = self.get_task_by_selection_hash(db, project_id, selection_hash)
            if not task:
                raise ValueError(DUPLICATE_TASK_MESSAGE) from None
        return task

    def compute_selection_key(
        self,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> str:
        tender_sorted = sorted({int(item) for item in tender_file_ids})
        bid_sorted = sorted({int(item) for item in bid_file_ids})
        tender_part = ",".join(map(str, tender_sorted))
        bid_part = ",".join(map(str, bid_sorted))
        return f"project={project_id}|tender={tender_part}|bid={bid_part}"

    def compute_selection_hash(
        self,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> str:
        raw = self.compute_selection_key(project_id, tender_file_ids, bid_file_ids)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def build_not_started_payload(
        self,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
        *,
        message: str | None = None,
        extra: dict | None = None,
    ) -> dict:
        selection_key = self.compute_selection_key(project_id, tender_file_ids, bid_file_ids)
        selection_hash = self.compute_selection_hash(project_id, tender_file_ids, bid_file_ids)
        payload = {
            "project_id": project_id,
            "status": "not_started",
            "raw_status": "not_started",
            "message": message or NOT_STARTED_MESSAGE,
            "status_hint": message or NOT_STARTED_MESSAGE,
            "current_step": None,
            "error_message": None,
            "tender_file_id": tender_file_ids[0] if tender_file_ids else None,
            "bid_file_id": bid_file_ids[0] if bid_file_ids else None,
            "tender_file_ids": tender_file_ids,
            "bid_file_ids": bid_file_ids,
            "selection_key": selection_key,
            "selection_hash": selection_hash,
            "context": {},
            "steps": self._default_steps(),
            "progress_percent": 0,
            "completed_steps": 0,
            "total_steps": len(WORKFLOW_STEPS),
            "update_time": None,
            "draft_config_matches": True,
            "config_mismatch": False,
            "is_draft_pending": True,
        }
        if extra:
            payload.update(extra)
        return payload

    def get_task_state(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int] | None,
        bid_file_ids: list[int] | None,
        *,
        requested_model_selection: dict | None = None,
    ) -> dict:
        tender_ids = list(tender_file_ids or [])
        bid_ids = list(bid_file_ids or [])
        if not tender_ids or not bid_ids:
            return self.build_not_started_payload(
                project_id,
                tender_ids,
                bid_ids,
                message="请先选择招标文件和投标文件",
            )
        selection_hash = self.compute_selection_hash(project_id, tender_ids, bid_ids)
        task = self.get_task_by_selection_hash(db, project_id, selection_hash)
        if not task:
            return self.build_not_started_payload(project_id, tender_ids, bid_ids)

        task_payload = self.serialize_task(task, db=db)
        if not requested_model_selection:
            task_payload["draft_config_matches"] = True
            task_payload["config_mismatch"] = False
            task_payload["is_draft_pending"] = False
            return task_payload

        requested_fp = model_selection_service.model_config_fingerprint(requested_model_selection)
        bound_selection = task_payload.get("model_selection")
        bound_fp = model_selection_service.model_config_fingerprint(bound_selection)
        matches = model_selection_service.draft_matches_bound(
            requested_model_selection,
            bound_selection,
        )

        # Running executions keep their bound snapshot visible even if the page draft changed.
        if task.status == "running":
            task_payload["draft_config_matches"] = matches
            task_payload["config_mismatch"] = not matches
            task_payload["is_draft_pending"] = False
            task_payload["requested_model_fingerprint"] = requested_fp
            task_payload["bound_model_fingerprint"] = bound_fp
            if not matches:
                task_payload["status_hint"] = (
                    "当前有进行中的评标任务（使用启动时的模型配置）。"
                    "页面上改选的模型仅影响下一次新执行，不会改写正在运行的任务。"
                )
            return task_payload

        if matches:
            task_payload["draft_config_matches"] = True
            task_payload["config_mismatch"] = False
            task_payload["is_draft_pending"] = False
            task_payload["requested_model_fingerprint"] = requested_fp
            task_payload["bound_model_fingerprint"] = bound_fp
            return task_payload

        # Same file combo, different model config → draft is pending, do not reuse old completion.
        return self.build_not_started_payload(
            project_id,
            tender_ids,
            bid_ids,
            message="当前模型配置尚未执行AI评标（与该文件组合下已有任务的模型配置不同）。",
            extra={
                "config_mismatch": True,
                "draft_config_matches": False,
                "is_draft_pending": True,
                "bound_task_id": task.id,
                "bound_task_status": task.status,
                "bound_model_fingerprint": bound_fp,
                "bound_model_selection": bound_selection,
                "requested_model_fingerprint": requested_fp,
                "requested_models": model_selection_service.summarize_models(requested_model_selection),
                "bound_models": model_selection_service.summarize_models(bound_selection),
            },
        )

    def _status_hint(self, status: str, pending_action: str | None = None) -> str | None:
        if status == "completed":
            return COMPLETED_RERUN_HINT
        if status == "running":
            return RUNNING_MESSAGE
        if status == "awaiting_confirmation" and pending_action == "choose_chunk_mode":
            return "请先在选择切片方式窗口中确认。普通切片已默认选中，点击确认后才会开始切片。"
        if status == "awaiting_confirmation":
            return "已识别文档大纲，请确认标题层级与切片策略后继续评标。"
        if status == "not_started":
            return NOT_STARTED_MESSAGE
        return None

    @staticmethod
    def _is_meaningful_progress(progress: dict | None) -> bool:
        """True when progress carries real counters — empty shells must not become 0% UI."""
        if not isinstance(progress, dict) or not progress:
            return False
        for key in ("total", "completed", "processed", "success_count", "failed_count", "percent"):
            if key not in progress or progress.get(key) is None:
                continue
            try:
                if float(progress.get(key) or 0) > 0:
                    return True
            except (TypeError, ValueError):
                continue
        # Explicit completed with total==0 is still "known empty", not missing.
        status = str(progress.get("status") or "")
        if status.startswith("completed") and progress.get("total") == 0:
            return True
        return False

    def _progress_from_step_result(self, steps: list[dict], step_key: str, nested_key: str) -> dict | None:
        for step in steps if isinstance(steps, list) else []:
            if step.get("key") != step_key:
                continue
            result = step.get("result") if isinstance(step.get("result"), dict) else {}
            nested = result.get(nested_key)
            if self._is_meaningful_progress(nested if isinstance(nested, dict) else None):
                return dict(nested)
            # Flat counters on the step result (legacy / final payload).
            if step_key == "improvement_suggestions" and (
                result.get("total") or result.get("success_count") or result.get("failed_count")
            ):
                total = int(result.get("total") or 0)
                success = int(result.get("success_count") or 0)
                failed = int(result.get("failed_count") or 0)
                processed = success + failed
                return {
                    "status": (
                        "completed_with_failures"
                        if failed
                        else ("completed" if step.get("status") == "success" else "running")
                    ),
                    "total": total,
                    "completed": processed,
                    "processed": processed,
                    "success_count": success,
                    "failed_count": failed,
                    "remaining": max(total - processed, 0),
                    "percent": int(processed / total * 100) if total else 0,
                    "failed_items": result.get("failed_items") or [],
                    "status_by_score_item_id": result.get("status_by_score_item_id") or {},
                    "current_llm": result.get("llm_model"),
                    "current_llm_model_id": result.get("llm_model_id"),
                    "history_run_id": result.get("history_run_id"),
                    "partial_failure": bool(result.get("partial_failure") or failed),
                }
            if step_key == "ai_score" and (result.get("score_count") or result.get("total")):
                total = int(result.get("score_count") or result.get("total") or 0)
                return {
                    "status": "completed" if step.get("status") == "success" else "running",
                    "total": total,
                    "completed": total,
                    "percent": 100 if step.get("status") == "success" and total else 0,
                    "failed_count": int(result.get("failed_count") or 0),
                    "current_llm": result.get("llm_model"),
                }
            break
        return None

    def _hydrate_improvement_progress_for_task(
        self,
        task: EvaluationTask,
        context: dict,
        steps: list[dict],
        *,
        db: Session | None = None,
    ) -> dict | None:
        """Same source-of-truth chain as history serialize_detail for one bound run."""
        candidates: list[dict] = []
        for raw in (
            context.get("improvement_progress"),
            self._progress_from_step_result(steps, "improvement_suggestions", "improvement_progress"),
        ):
            if self._is_meaningful_progress(raw if isinstance(raw, dict) else None):
                candidates.append(dict(raw))

        history_run_id = context.get("history_run_id")
        try:
            history_run_id = int(history_run_id) if history_run_id not in (None, "") else None
        except (TypeError, ValueError):
            history_run_id = None

        owns_db = False
        session = db
        if history_run_id and session is None:
            session = SessionLocal()
            owns_db = True
        try:
            if history_run_id and session is not None:
                rebuilt = improvement_suggestion_service.progress_for_history_run(
                    session,
                    history_run_id=history_run_id,
                )
                if self._is_meaningful_progress(rebuilt):
                    # Prefer DB rebuild when it has real totals — survives wiped context.
                    if candidates:
                        best = candidates[0]
                        if not rebuilt.get("current_llm") and best.get("current_llm"):
                            rebuilt["current_llm"] = best.get("current_llm")
                        if not rebuilt.get("current_llm_model_id") and best.get("current_llm_model_id"):
                            rebuilt["current_llm_model_id"] = best.get("current_llm_model_id")
                    return rebuilt
        except Exception:
            logger.exception(
                "live 任务回填补强进度失败 task_id=%s history_run_id=%s",
                getattr(task, "id", None),
                history_run_id,
            )
        finally:
            if owns_db and session is not None:
                session.close()

        return candidates[0] if candidates else None

    def _hydrate_ai_score_progress_for_task(
        self,
        context: dict,
        steps: list[dict],
    ) -> dict | None:
        for raw in (
            context.get("ai_score_progress"),
            self._progress_from_step_result(steps, "ai_score", "ai_score_progress"),
        ):
            if self._is_meaningful_progress(raw if isinstance(raw, dict) else None):
                return dict(raw)
        return None

    def serialize_task(self, task: EvaluationTask, db: Session | None = None) -> dict:
        steps = self._load_steps(task)
        completed = sum(1 for step in steps if step["status"] == "success")
        context = {}
        if task.context_json:
            try:
                context = json.loads(task.context_json)
            except Exception:
                context = {}
        # Unified progress resolution (same rules as history detail):
        # context → step.result → history_improvement_suggestions rebuild.
        progress = self._hydrate_ai_score_progress_for_task(context, steps)
        if isinstance(progress, dict):
            context = dict(context)
            context["ai_score_progress"] = progress
            for step in steps:
                if step.get("key") != "ai_score":
                    continue
                result = dict(step.get("result") or {})
                result["ai_score_progress"] = progress
                if progress.get("current_llm"):
                    result["llm_model"] = progress.get("current_llm")
                step["result"] = result
                break
        improvement_progress = self._hydrate_improvement_progress_for_task(
            task, context, steps, db=db
        )
        if isinstance(improvement_progress, dict):
            context = dict(context)
            context["improvement_progress"] = improvement_progress
            for step in steps:
                if step.get("key") != "improvement_suggestions":
                    continue
                result = dict(step.get("result") or {})
                result["improvement_progress"] = improvement_progress
                result["total"] = improvement_progress.get("total", result.get("total"))
                result["success_count"] = improvement_progress.get(
                    "success_count", result.get("success_count")
                )
                result["failed_count"] = improvement_progress.get(
                    "failed_count", result.get("failed_count")
                )
                result["failed_items"] = improvement_progress.get("failed_items") or result.get(
                    "failed_items"
                ) or []
                result["status_by_score_item_id"] = improvement_progress.get(
                    "status_by_score_item_id"
                ) or result.get("status_by_score_item_id") or {}
                if improvement_progress.get("current_llm"):
                    result["llm_model"] = improvement_progress.get("current_llm")
                if improvement_progress.get("failed_count"):
                    result["partial_failure"] = True
                step["result"] = result
                break
        tender_ids, bid_ids = self._read_selected_file_ids(task)
        selection_hash = task.selection_hash
        if not selection_hash and tender_ids and bid_ids:
            selection_hash = self.compute_selection_hash(task.project_id, tender_ids, bid_ids)
        selection_key = self.compute_selection_key(task.project_id, tender_ids, bid_ids)
        model_selection = context.get("model_selection") if isinstance(context.get("model_selection"), dict) else None
        model_fp = model_selection_service.model_config_fingerprint(model_selection)
        return {
            "task_id": task.id,
            "id": task.id,
            "project_id": task.project_id,
            "status": task.status,
            "raw_status": task.status,
            "message": self._status_hint(task.status, task.pending_action),
            "status_hint": self._status_hint(task.status, task.pending_action),
            "current_step": task.current_step,
            "pending_action": task.pending_action,
            "error_message": task.error_message,
            "tender_file_id": tender_ids[0] if tender_ids else task.tender_file_id,
            "bid_file_id": bid_ids[0] if bid_ids else task.bid_file_id,
            "tender_file_ids": tender_ids,
            "bid_file_ids": bid_ids,
            "selection_key": selection_key,
            "selection_hash": selection_hash,
            "context": context,
            "model_selection": model_selection,
            "model_config_fingerprint": model_fp,
            "bound_model_fingerprint": model_fp,
            "run_instance_id": context.get("run_instance_id"),
            "history_run_id": context.get("history_run_id"),
            "ai_score_progress": progress if isinstance(progress, dict) else None,
            "improvement_progress": improvement_progress if isinstance(improvement_progress, dict) else None,
            "steps": steps,
            "progress_percent": int(completed / len(steps) * 100) if steps else 0,
            "completed_steps": completed,
            "total_steps": len(steps),
            "update_time": task.update_time.isoformat() if task.update_time else None,
        }

    def _read_selected_file_ids(self, task: EvaluationTask) -> tuple[list[int], list[int]]:
        tender_ids: list[int] = []
        bid_ids: list[int] = []
        if task.selected_tender_file_ids:
            try:
                tender_ids = [int(item) for item in json.loads(task.selected_tender_file_ids)]
            except Exception:
                tender_ids = []
        if task.selected_bid_file_ids:
            try:
                bid_ids = [int(item) for item in json.loads(task.selected_bid_file_ids)]
            except Exception:
                bid_ids = []
        if not tender_ids and task.tender_file_id:
            tender_ids = [task.tender_file_id]
        if not bid_ids and task.bid_file_id:
            bid_ids = [task.bid_file_id]
        return tender_ids, bid_ids

    def chunk_modes_selected(self, task: EvaluationTask) -> bool:
        return "chunk_modes" in self._load_task_context(task)

    def file_chunk_mode(self, task: EvaluationTask, file_id: int) -> str | None:
        """plain/chapter after the user chooses. None keeps the legacy outline flow."""
        if not self.chunk_modes_selected(task):
            return None
        modes = self._load_task_context(task).get("chunk_modes") or {}
        mode = modes.get(str(file_id))
        if mode is None:
            mode = modes.get(file_id)
        return "chapter" if mode == "chapter" else "plain"

    def files_requiring_outline(self, task: EvaluationTask) -> list[int]:
        tender_ids, bid_ids = self._read_selected_file_ids(task)
        if not self.chunk_modes_selected(task):
            return list(bid_ids)
        ordered = list(dict.fromkeys(list(tender_ids) + list(bid_ids)))
        return [file_id for file_id in ordered if self.file_chunk_mode(task, file_id) == "chapter"]

    def save_chunk_modes(self, db: Session, task: EvaluationTask, modes: dict) -> dict[str, str]:
        tender_ids, bid_ids = self._read_selected_file_ids(task)
        ordered = list(dict.fromkeys(list(tender_ids) + list(bid_ids)))
        normalized: dict[str, str] = {}
        for file_id in ordered:
            raw = modes.get(str(file_id))
            if raw is None:
                raw = modes.get(file_id, "plain")
            mode = "chapter" if raw == "chapter" else "plain"
            if raw not in {None, "plain", "chapter"} and str(raw) not in {"plain", "chapter"}:
                raise ValueError("切片方式只能是普通切片或按章节切片")
            normalized[str(file_id)] = mode
        payload = self._load_task_context(task)
        payload["chunk_modes"] = normalized
        task.context_json = json.dumps(payload, ensure_ascii=False)
        db.commit()
        return normalized

    def _load_task_context(self, task: EvaluationTask) -> dict:
        if not task.context_json:
            return {}
        try:
            payload = json.loads(task.context_json)
            if isinstance(payload, dict):
                return payload
        except Exception:
            pass
        return {}

    def _bind_model_selection(self, task: EvaluationTask, requested: dict | None) -> dict:
        health_map = model_health_service.get_all()
        context = self._load_task_context(task)
        # Retry/resume without a new payload should keep the previously bound selection.
        if requested is None:
            existing = context.get("model_selection")
            if isinstance(existing, dict) and (existing.get("selected") or existing.get("effective")):
                existing_effective = existing.get("effective") or existing.get("selected") or {}
                if existing_effective.get(CATEGORY_LLM):
                    logger.info(
                        "评标任务复用已绑定模型配置 task_id=%s selected=%s",
                        task.id,
                        existing.get("selected"),
                    )
                    return existing
            draft = context.get("model_selection_draft")
            if isinstance(draft, dict):
                requested = draft
        bound = model_selection_service.resolve_for_run(requested, health_map)
        context["model_selection"] = bound
        # Clear previous AI score / improvement progress when binding a new run.
        context.pop("ai_score_progress", None)
        context.pop("improvement_progress", None)
        task.context_json = json.dumps(context, ensure_ascii=False)
        logger.info(
            "评标任务绑定模型配置 task_id=%s selected=%s sources=%s",
            task.id,
            bound.get("selected"),
            bound.get("sources"),
        )
        return bound

    def _update_ai_score_progress(self, task_id: int | None, progress: dict) -> None:
        if not task_id:
            return
        db = SessionLocal()
        try:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()
            if not task:
                return
            context = self._load_task_context(task)
            context["ai_score_progress"] = progress
            task.context_json = json.dumps(context, ensure_ascii=False)

            steps = self._load_steps(task)
            for step in steps:
                if step.get("key") != "ai_score":
                    continue
                if step.get("status") == "running":
                    completed = int(progress.get("completed") or 0)
                    total = int(progress.get("total") or 0)
                    percent = int(progress.get("percent") or 0)
                    current_index = progress.get("current_index")
                    item_name = progress.get("current_item_name") or ""
                    llm_name = progress.get("current_llm")
                    if not llm_name:
                        bound = resolve_llm_model_id_from_selection(context.get("model_selection"))
                        if bound:
                            spec = get_model(bound)
                            llm_name = spec.display_name if spec else bound
                        else:
                            llm_name = "等待评分"
                    waiting = bool(progress.get("waiting_model"))
                    if waiting and current_index:
                        detail = f"正在执行第{current_index}条评分规则"
                        if item_name:
                            detail = f"{detail}（{item_name}）"
                        detail = f"{detail}；等待模型响应中"
                    elif current_index and completed < total:
                        detail = f"正在执行第{current_index}条评分规则"
                    else:
                        detail = progress.get("message") or "AI评分进行中"
                    step["message"] = (
                        f"AI评分进行中 进度：{percent}% 已完成：{completed} / {total}条；"
                        f"{detail}；当前大语言模型：{llm_name}"
                    )
                    result = dict(step.get("result") or {})
                    result["ai_score_progress"] = progress
                    result["llm_model"] = llm_name
                    result["llm_model_id"] = progress.get("current_llm_model_id")
                    step["result"] = result
                break
            task.steps_json = json.dumps(steps, ensure_ascii=False)
            task.update_time = datetime.now()
            db.commit()
            # Mirror improvement progress: keep history_run snapshot in sync so
            # selecting an in-flight history card still shows the live AI bar.
            self._sync_history_run(
                db,
                task,
                status="running",
                phase_message="AI评分进行中",
                step_progress={"ai_score": progress},
            )
        except Exception:
            logger.exception("更新 AI 评分进度失败：task_id=%s", task_id)
            db.rollback()
        finally:
            db.close()

    def _parse_json_text(self, raw: str | None, fallback):
        if not raw:
            return fallback
        try:
            return json.loads(raw)
        except Exception:
            return fallback

    def _persist_selected_file_ids(
        self,
        task: EvaluationTask,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> None:
        task.selected_tender_file_ids = json.dumps(tender_file_ids, ensure_ascii=False)
        task.selected_bid_file_ids = json.dumps(bid_file_ids, ensure_ascii=False)
        task.tender_file_id = tender_file_ids[0] if tender_file_ids else None
        task.bid_file_id = bid_file_ids[0] if bid_file_ids else None
        task.selection_hash = self.compute_selection_hash(task.project_id, tender_file_ids, bid_file_ids)

    def _validate_file_ids(
        self,
        db: Session,
        project_id: int,
        file_ids: list[int],
        file_type: str,
        label: str,
    ) -> list[UploadedFile]:
        if not file_ids:
            raise ValueError(f"请至少选择1个{label}")
        files = (
            db.query(UploadedFile)
            .filter(
                UploadedFile.id.in_(file_ids),
                UploadedFile.project_id == project_id,
                UploadedFile.file_type == file_type,
            )
            .order_by(UploadedFile.id.asc())
            .all()
        )
        found_ids = {item.id for item in files}
        missing = [file_id for file_id in file_ids if file_id not in found_ids]
        if missing:
            raise ValueError(DELETED_FILE_MESSAGE)

        for uploaded_file in files:
            file_path = Path(uploaded_file.file_path)
            if not file_path.exists():
                logger.warning(
                    "评标文件物理路径不存在：file_id=%s path=%s filename=%s",
                    uploaded_file.id,
                    uploaded_file.file_path,
                    uploaded_file.original_filename,
                )
                raise ValueError(DELETED_FILE_MESSAGE)
        return files

    def _resolve_file_suffix(self, uploaded_file: UploadedFile) -> str:
        ext = (uploaded_file.file_ext or "").strip().lower()
        if ext and not ext.startswith("."):
            ext = f".{ext}"
        if ext:
            return ext
        return Path(uploaded_file.file_path).suffix.lower()

    def _file_debug_payload(self, uploaded_file: UploadedFile) -> dict:
        file_path = Path(uploaded_file.file_path)
        return {
            "id": uploaded_file.id,
            "original_filename": uploaded_file.original_filename,
            "file_type": uploaded_file.file_type,
            "file_ext": uploaded_file.file_ext,
            "resolved_suffix": self._resolve_file_suffix(uploaded_file),
            "file_path": uploaded_file.file_path,
            "file_exists": file_path.exists(),
            "parse_status": uploaded_file.parse_status,
        }

    def _log_workflow_file_selection(
        self,
        context: WorkflowContext,
        tender_files: list[UploadedFile],
        bid_files: list[UploadedFile],
    ) -> None:
        logger.info(
            "一键评标文件校验：project_id=%s tender_file_ids=%s bid_file_ids=%s",
            context.project_id,
            context.tender_file_ids,
            context.bid_file_ids,
        )
        for uploaded_file in tender_files:
            logger.info("一键评标-招标文件：%s", self._file_debug_payload(uploaded_file))
        for uploaded_file in bid_files:
            logger.info("一键评标-投标文件：%s", self._file_debug_payload(uploaded_file))

    def validate_workflow_files(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
    ) -> WorkflowContext:
        tender_files = self._validate_file_ids(db, project_id, tender_file_ids, "tender", "招标文件")
        bid_files = self._validate_file_ids(db, project_id, bid_file_ids, "bid", "投标文件")
        for uploaded_file in tender_files:
            try:
                validate_tender_upload_filename(
                    uploaded_file.original_filename,
                    file_ext=uploaded_file.file_ext,
                )
            except ValueError as exc:
                raise ValueError(
                    f"招标文件「{uploaded_file.original_filename}」{exc}"
                ) from exc
        context = WorkflowContext(
            project_id=project_id,
            tender_file_ids=list(dict.fromkeys(tender_file_ids)),
            bid_file_ids=list(dict.fromkeys(bid_file_ids)),
        )
        self._log_workflow_file_selection(context, tender_files, bid_files)
        return context

    def _file_names(self, db: Session, file_ids: list[int]) -> list[str]:
        if not file_ids:
            return []
        files = db.query(UploadedFile).filter(UploadedFile.id.in_(file_ids)).all()
        name_map = {item.id: item.original_filename for item in files}
        return [name_map.get(file_id, str(file_id)) for file_id in file_ids]

    def start_async(
        self,
        project_id: int,
        *,
        tender_file_ids: list[int] | None = None,
        bid_file_ids: list[int] | None = None,
        tender_file_id: int | None = None,
        bid_file_id: int | None = None,
        force: bool = False,
        from_step_key: str | None = None,
        model_selection: dict | None = None,
        resume: bool = False,
    ) -> EvaluationTask:
        db = SessionLocal()
        run_key: str | None = None
        reserved_run_key = False
        context: WorkflowContext | None = None
        effective_from_step: str | None = None
        selection_hash = ""
        task: EvaluationTask | None = None
        # Resume = continue an existing run (chunk-mode confirm / outline confirm / step retry).
        # Never treat resume as a brand-new forced re-init.
        is_resume = bool(resume or from_step_key) and not force
        operation = "resume" if is_resume else ("new_run_force" if force else "new_run")
        try:
            project = db.query(Project).filter(Project.id == project_id).first()
            if not project:
                raise ValueError("项目不存在")

            self.recover_stale_running_tasks(db, project_id=project_id)

            resolved_tender = list(tender_file_ids or [])
            resolved_bid = list(bid_file_ids or [])
            if tender_file_id is not None:
                resolved_tender.append(tender_file_id)
            if bid_file_id is not None:
                resolved_bid.append(bid_file_id)
            if not resolved_tender:
                raise ValueError("请至少选择1个招标文件")
            if not resolved_bid:
                raise ValueError("请至少选择1个投标文件")
            resolved_tender = list(dict.fromkeys(resolved_tender))
            resolved_bid = list(dict.fromkeys(resolved_bid))
            context = self.validate_workflow_files(db, project_id, resolved_tender, resolved_bid)
            selection_hash = self.compute_selection_hash(
                project_id,
                context.tender_file_ids,
                context.bid_file_ids,
            )
            selection_key = self.compute_selection_key(
                project_id,
                context.tender_file_ids,
                context.bid_file_ids,
            )
            run_key = self._running_key(project_id, selection_hash)

            with _running_lock:
                if run_key in _running_projects:
                    raise ValueError(RUNNING_MESSAGE)
                _running_projects.add(run_key)
                reserved_run_key = True

            task = self.get_task_by_selection_hash(db, project_id, selection_hash)
            if task and task.status == "running":
                raise ValueError(RUNNING_MESSAGE)

            bound_fp = ""
            if task:
                bound_fp = model_selection_service.model_config_fingerprint(
                    self._load_task_context(task).get("model_selection")
                )
            requested_fp = ""
            config_changed = False
            # Only compare model fingerprints for true new runs.
            # Resume/chunk-confirm often omit model_selection; resolve_for_run(None) would
            # fall back to defaults (e.g. GLM) and falsely trigger force re-init.
            if not is_resume and model_selection is not None:
                resolved_preview = model_selection_service.resolve_for_run(
                    model_selection,
                    model_health_service.get_all(),
                )
                requested_fp = model_selection_service.model_config_fingerprint(resolved_preview)
                config_changed = bool(
                    task
                    and bound_fp
                    and requested_fp
                    and bound_fp != requested_fp
                )
            # Same files + different model config is a new execution only for new_run.
            effective_force = bool(force or (config_changed and not is_resume))

            if (
                task
                and task.status == "completed"
                and not effective_force
                and not from_step_key
            ):
                raise ValueError(COMPLETED_ALREADY_MESSAGE)

            existing_run_instance_id = None
            if task:
                existing_run_instance_id = self._load_task_context(task).get("run_instance_id")

            logger.info(
                "一键评标启动：operation=%s project_id=%s task_id=%s run_instance_id=%s "
                "selection_key=%s selection_hash=%s force=%s effective_force=%s config_changed=%s "
                "is_resume=%s from_step=%s existing_status=%s requested_fp=%s bound_fp=%s "
                "tender_file_ids=%s bid_file_ids=%s",
                operation,
                project_id,
                task.id if task else None,
                existing_run_instance_id,
                selection_key,
                selection_hash,
                force,
                effective_force,
                config_changed,
                is_resume,
                from_step_key,
                task.status if task else "not_started",
                requested_fp,
                bound_fp,
                context.tender_file_ids,
                context.bid_file_ids,
            )

            if not task:
                task = EvaluationTask(
                    project_id=project_id,
                    status="pending",
                    current_step=None,
                    steps_json=json.dumps(self._default_steps(), ensure_ascii=False),
                    error_message=None,
                    selection_hash=selection_hash,
                )
                self._persist_selected_file_ids(task, context.tender_file_ids, context.bid_file_ids)
                db.add(task)
                try:
                    db.flush()
                except IntegrityError:
                    db.rollback()
                    task = self.get_task_by_selection_hash(db, project_id, selection_hash)
                    if not task:
                        raise ValueError(DUPLICATE_TASK_MESSAGE) from None
                    if task.status == "running":
                        raise ValueError(RUNNING_MESSAGE)
                    bound_fp = model_selection_service.model_config_fingerprint(
                        self._load_task_context(task).get("model_selection")
                    )
                    if not is_resume and model_selection is not None:
                        resolved_preview = model_selection_service.resolve_for_run(
                            model_selection,
                            model_health_service.get_all(),
                        )
                        requested_fp = model_selection_service.model_config_fingerprint(
                            resolved_preview
                        )
                        config_changed = bool(
                            bound_fp and requested_fp and bound_fp != requested_fp
                        )
                    else:
                        config_changed = False
                    effective_force = bool(force or (config_changed and not is_resume))
                    if task.status == "completed" and not effective_force and not from_step_key:
                        raise ValueError(COMPLETED_ALREADY_MESSAGE)

            effective_from_step = from_step_key
            # Full re-init only for explicit force / new-run model switch.
            # Resume must keep progress, chunk_modes, run_instance_id and bound models.
            if effective_force or (task.status == "completed" and not is_resume):
                steps = self._default_steps()
                effective_from_step = None
                payload = self._load_task_context(task)
                payload.pop("chunk_modes", None)
                # Allow a new history snapshot after this re-run completes.
                payload.pop("history_snapshot_at", None)
                payload.pop("history_run_id", None)
                payload.pop("ai_score_progress", None)
                payload.pop("improvement_progress", None)
                payload["run_instance_id"] = str(uuid.uuid4())
                payload["run_started_at"] = datetime.now().isoformat()
                task.context_json = json.dumps(payload, ensure_ascii=False) if payload else None
                logger.info(
                    "评标任务完整初始化：operation=%s task_id=%s new_run_instance_id=%s",
                    operation,
                    task.id,
                    payload.get("run_instance_id"),
                )
            elif effective_from_step:
                steps = self._load_steps(task)
                start_index = self._step_index(effective_from_step)
                for index, step in enumerate(steps):
                    if index >= start_index:
                        step["status"] = "pending"
                        step["message"] = ""
                        step["result"] = {}
                        step["started_at"] = None
                        step["finished_at"] = None
                payload = self._load_task_context(task)
                # Keep the same execution identity across chunk/outline confirmation.
                if not payload.get("run_instance_id"):
                    payload["run_instance_id"] = str(uuid.uuid4())
                    payload["run_started_at"] = datetime.now().isoformat()
                    task.context_json = json.dumps(payload, ensure_ascii=False)
                logger.info(
                    "评标任务恢复执行：operation=%s task_id=%s run_instance_id=%s from_step=%s "
                    "chunk_modes=%s llm=%s",
                    operation,
                    task.id,
                    payload.get("run_instance_id"),
                    effective_from_step,
                    bool(payload.get("chunk_modes")),
                    resolve_llm_model_id_from_selection(payload.get("model_selection")),
                )
            else:
                steps = self._load_steps(task)
                payload = self._load_task_context(task)
                if not payload.get("run_instance_id"):
                    payload["run_instance_id"] = str(uuid.uuid4())
                    payload["run_started_at"] = datetime.now().isoformat()
                    task.context_json = json.dumps(payload, ensure_ascii=False)

            task.steps_json = json.dumps(steps, ensure_ascii=False)
            task.status = "running"
            task.current_step = None
            task.pending_action = None
            task.error_message = None
            self._persist_selected_file_ids(task, context.tender_file_ids, context.bid_file_ids)
            # Resume must keep previously bound models (model_selection=None → reuse).
            bind_request = None if is_resume else model_selection
            bound_selection = self._bind_model_selection(task, bind_request)
            if not (bound_selection.get("effective") or {}).get(CATEGORY_LLM) and not (
                bound_selection.get("selected") or {}
            ).get(CATEGORY_LLM):
                raise ValueError("当前没有可用的大语言模型，无法执行需要 LLM 的评标任务")
            # Persist fingerprint alongside bound selection for later draft matching.
            ctx_payload = self._load_task_context(task)
            ctx_payload["model_config_fingerprint"] = model_selection_service.model_config_fingerprint(
                bound_selection
            )
            if not ctx_payload.get("run_instance_id"):
                ctx_payload["run_instance_id"] = str(uuid.uuid4())
            # Never drop confirmed chunk modes on resume.
            if is_resume and "chunk_modes" not in ctx_payload and existing_run_instance_id:
                logger.warning(
                    "恢复执行时缺少 chunk_modes：task_id=%s run_instance_id=%s from_step=%s",
                    task.id,
                    existing_run_instance_id,
                    from_step_key,
                )
            task.context_json = json.dumps(ctx_payload, ensure_ascii=False)
            db.commit()
            db.refresh(task)

            # Accept-time history/run record (visible immediately in history panel).
            from app.services.evaluation_history_service import evaluation_history_service

            history_run = evaluation_history_service.create_at_accept(
                db,
                task,
                run_instance_id=str(ctx_payload.get("run_instance_id")),
                model_selection=bound_selection,
                steps=self._load_steps(task),
                status="queued",
            )
            # Expose on task context for API serialize.
            ctx_payload = self._load_task_context(task)
            ctx_payload["history_run_id"] = history_run.id
            task.context_json = json.dumps(ctx_payload, ensure_ascii=False)
            db.commit()
            db.refresh(task)
        except Exception:
            if reserved_run_key and run_key:
                with _running_lock:
                    _running_projects.discard(run_key)
            raise
        finally:
            # WorkerPool owns execution; release the accept-time reservation so
            # a different selection_hash can start, and this hash can be claimed.
            if reserved_run_key and run_key:
                with _running_lock:
                    _running_projects.discard(run_key)
            db.close()

        assert context is not None and task is not None
        try:
            from app.services.evaluation_worker_pool import evaluation_worker_pool

            ctx = self._load_task_context(task)
            history_run_id = ctx.get("history_run_id")
            if history_run_id:
                evaluation_worker_pool.enqueue_existing(int(history_run_id))
            if not evaluation_worker_pool._started:
                evaluation_worker_pool.start()
        except Exception:
            logger.exception(
                "入队评标 Worker 失败，回退为进程内线程 project_id=%s task_id=%s",
                project_id,
                task.id,
            )
            thread = threading.Thread(
                target=self._run_workflow_thread,
                args=(
                    project_id,
                    context.tender_file_ids,
                    context.bid_file_ids,
                    effective_force,
                    effective_from_step,
                    selection_hash,
                ),
                daemon=True,
            )
            with _running_lock:
                _running_projects.add(run_key)
            thread.start()
        return task

    def run_claimed_history_run(
        self,
        *,
        project_id: int,
        history_run_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
        from_step_key: str | None = None,
        model_selection: dict | None = None,
        worker_id: str | None = None,
    ) -> EvaluationTask:
        """Execute (or resume) a history run claimed by the worker pool."""
        selection_hash = self.compute_selection_hash(project_id, tender_file_ids, bid_file_ids)
        run_key = self._running_key(project_id, selection_hash)
        with _running_lock:
            if run_key in _running_projects:
                raise ValueError(RUNNING_MESSAGE)
            _running_projects.add(run_key)
        db = SessionLocal()
        try:
            from app.services.evaluation_history_service import evaluation_history_service

            run = evaluation_history_service.get_run(db, project_id, history_run_id)
            if run:
                run.status = "running"
                run.worker_id = worker_id
                run.phase_message = run.phase_message or "正在执行"
                db.commit()

            # Bind frozen models onto task before workflow if provided.
            task = self.get_task_by_selection_hash(db, project_id, selection_hash)
            if task and model_selection:
                payload = self._load_task_context(task)
                payload["model_selection"] = model_selection
                payload["history_run_id"] = history_run_id
                task.context_json = json.dumps(payload, ensure_ascii=False)
                db.commit()

            return self.run_workflow(
                db,
                project_id,
                tender_file_ids=tender_file_ids,
                bid_file_ids=bid_file_ids,
                force=False,
                from_step_key=from_step_key,
                selection_hash=selection_hash,
            )
        finally:
            db.close()
            with _running_lock:
                _running_projects.discard(run_key)

    def _run_workflow_thread(
        self,
        project_id: int,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
        force: bool,
        from_step_key: str | None,
        selection_hash: str,
    ) -> None:
        run_key = self._running_key(project_id, selection_hash)
        db = SessionLocal()
        try:
            self.run_workflow(
                db,
                project_id,
                tender_file_ids=tender_file_ids,
                bid_file_ids=bid_file_ids,
                force=force,
                from_step_key=from_step_key,
                selection_hash=selection_hash,
            )
        except Exception:
            logger.exception(
                "一键评标线程异常退出：project_id=%s selection_hash=%s",
                project_id,
                selection_hash,
            )
            try:
                self._fail_workflow_unexpected(
                    db,
                    project_id,
                    selection_hash,
                    "流程执行异常中断，请重新执行",
                )
            except Exception:
                logger.exception(
                    "标记一键评标失败状态时出错：project_id=%s selection_hash=%s",
                    project_id,
                    selection_hash,
                )
        finally:
            db.close()
            with _running_lock:
                _running_projects.discard(run_key)

    def run_workflow(
        self,
        db: Session,
        project_id: int,
        *,
        tender_file_ids: list[int],
        bid_file_ids: list[int],
        force: bool = False,
        from_step_key: str | None = None,
        selection_hash: str | None = None,
    ) -> EvaluationTask:
        base_context = self.validate_workflow_files(db, project_id, tender_file_ids, bid_file_ids)
        if selection_hash is None:
            selection_hash = self.compute_selection_hash(project_id, tender_file_ids, bid_file_ids)
        task = self.get_task_by_selection_hash(db, project_id, selection_hash)
        if not task:
            raise ValueError("评标任务不存在")
        model_selection = self._load_task_context(task).get("model_selection")
        if not isinstance(model_selection, dict):
            model_selection = None
        context = WorkflowContext(
            project_id=base_context.project_id,
            tender_file_ids=base_context.tender_file_ids,
            bid_file_ids=base_context.bid_file_ids,
            selection_hash=selection_hash,
            evaluation_task_id=task.id,
            model_selection=model_selection,
        )
        steps = self._load_steps(task)
        start_index = self._step_index(from_step_key) if from_step_key else 0

        task.status = "running"
        task.error_message = None
        self._persist_selected_file_ids(task, context.tender_file_ids, context.bid_file_ids)
        self._persist_task(db, task, steps)
        bound_llm = resolve_llm_model_id_from_selection(model_selection)
        logger.info(
            "工作流使用任务持久化模型配置 task_id=%s project_id=%s llm_model_id=%s sources=%s",
            task.id,
            project_id,
            bound_llm,
            (model_selection or {}).get("sources"),
        )

        try:
            # Parent-thread binding is helpful for any in-thread work, but each
            # ThreadPool step must re-bind from context.model_selection.
            with use_model_selection(model_selection):
                history_run_id = self._load_task_context(task).get("history_run_id")
                for index, step in enumerate(steps):
                    if index < start_index:
                        continue
                    key = step["key"]
                    if not force and step["status"] == "success":
                        logger.info("跳过已成功步骤：%s", key)
                        continue

                    # Project delete / worker cancel: stop between steps, never mid-FK wipe.
                    self._raise_if_project_delete_cancelled(project_id, history_run_id)

                    self._mark_step_running(db, task, steps, index)
                    self._touch_task_heartbeat(context.evaluation_task_id)
                    try:
                        payload = self._run_step_with_timeout(key, context)
                    except WorkflowPauseSignal as pause_exc:
                        self._mark_step_waiting_confirmation(db, task, steps, index, str(pause_exc), pause_exc.result)
                        return task
                    except Exception as step_exc:
                        # Improvement suggestions are best-effort: never fail the
                        # whole evaluation after AI scores/report are already saved.
                        if key == "improvement_suggestions":
                            logger.exception(
                                "补强建议步骤异常（不影响已完成评分） task_id=%s: %s",
                                task.id,
                                step_exc,
                            )
                            payload = {
                                "message": f"补强建议生成异常：{step_exc}",
                                "result": {
                                    "partial_failure": True,
                                    "error": str(step_exc),
                                    "error_detail": {
                                        "partial_failure": True,
                                        "summary": str(step_exc),
                                    },
                                },
                            }
                            db.expire_all()
                            self._mark_step_success(db, task, steps, index, payload)
                            continue
                        raise
                    db.expire_all()
                    self._mark_step_success(db, task, steps, index, payload)

                task.status = "completed"
                task.current_step = None
                task.pending_action = None
                task.error_message = None
                self._persist_task(db, task, steps)
                try:
                    history_run = evaluation_history_service.create_from_completed_task(db, task)
                    if history_run:
                        logger.info(
                            "评标完成已写入历史 history_run_id=%s display_no=%s task_id=%s "
                            "run_instance_id=%s",
                            history_run.id,
                            history_run.display_no,
                            task.id,
                            getattr(history_run, "run_instance_id", None),
                        )
                    self._sync_history_run(db, task, status=None)
                except Exception:
                    logger.exception("写入评标历史失败 task_id=%s", task.id)
        except Exception as exc:
            logger.exception("一键评标失败：project_id=%s", project_id)
            error_detail = getattr(exc, "error_detail", None)
            self._fail_workflow(db, task, steps, str(exc), error_detail=error_detail)

        return task

    def mark_outline_confirmation(
        self,
        db: Session,
        task: EvaluationTask,
        confirmation: ChunkStrategyConfirmation,
    ) -> None:
        steps = self._load_steps(task)
        confirm_index = None
        for idx, step in enumerate(steps):
            if step.get("key") == "confirm_outline_strategy":
                confirm_index = idx
                break
        if confirm_index is not None:
            step = steps[confirm_index]
            step["status"] = "success"
            step["message"] = "所有投标文件的大纲与切片策略已确认"
            step["result"] = {
                "confirmation_id": confirmation.id,
                "selected_chunk_level": confirmation.selected_chunk_level,
            }
            if not step.get("started_at"):
                step["started_at"] = datetime.now().isoformat()
            step["finished_at"] = datetime.now().isoformat()
        task.status = "awaiting_confirmation"
        task.current_step = "confirm_outline_strategy"
        task.pending_action = "resume_evaluation"
        task.error_message = None
        context = self._load_task_context(task)
        context["confirmation_id"] = confirmation.id
        task.context_json = json.dumps(context, ensure_ascii=False)
        self._persist_task(db, task, steps)
        self._freeze_step_artifacts(db, task, "confirm_outline_strategy")
        self._sync_history_run(
            db,
            task,
            status="awaiting_confirmation",
            pending_action=task.pending_action,
            phase_message="等待人工确认后继续",
        )

    def _run_step_with_timeout(self, step_key: str, context: WorkflowContext) -> str | dict:
        handlers = {
            "parse_files": self._step_parse_files,
            "recognize_outline": self._step_recognize_outline,
            "confirm_outline_strategy": self._step_confirm_outline_strategy,
            "generate_chunks": self._step_generate_chunks,
            "extract_score_rules": self._step_extract_score_rules,
            "vector_index": self._step_vector_index,
            "reranker_search": self._step_reranker_search,
            "ai_score": self._step_ai_score,
            "generate_report": self._step_generate_report,
            "improvement_suggestions": self._step_improvement_suggestions,
        }
        timeout_seconds = settings.evaluation_step_timeouts.get(step_key)
        step_name = next(item["name"] for item in WORKFLOW_STEPS if item["key"] == step_key)

        def _execute() -> str | dict:
            # CRITICAL: ThreadPoolExecutor workers do not inherit parent contextvars.
            # Re-bind from the persisted WorkflowContext.model_selection snapshot.
            with use_workflow_runtime(
                selection=context.model_selection,
                step_key=step_key,
                evaluation_task_id=context.evaluation_task_id,
                project_id=context.project_id,
            ):
                worker_db = SessionLocal()
                try:
                    return handlers[step_key](worker_db, context)
                finally:
                    worker_db.close()

        bound_llm = resolve_llm_model_id_from_selection(context.model_selection)
        logger.info(
            "工作流步骤开始 key=%s name=%s timeout=%s selection_hash=%s task_id=%s llm_model_id=%s",
            step_key,
            step_name,
            timeout_seconds,
            context.selection_hash,
            context.evaluation_task_id,
            bound_llm,
        )
        started_at = datetime.now()
        heartbeat_stop = threading.Event()
        heartbeat_thread: threading.Thread | None = None
        # Always bump update_time while a step runs so stale recovery can distinguish
        # a dead worker (no process lock + stale update_time) from a live long step.
        if context.evaluation_task_id:

            def _heartbeat_loop() -> None:
                while not heartbeat_stop.wait(HEARTBEAT_INTERVAL_SECONDS):
                    self._touch_task_activity(context.evaluation_task_id)
                    if settings.EVALUATION_TASK_HEARTBEAT_TIMEOUT is not None:
                        self._touch_task_heartbeat(context.evaluation_task_id)

            heartbeat_thread = threading.Thread(
                target=_heartbeat_loop,
                daemon=True,
                name=f"eval-heartbeat-{context.evaluation_task_id}",
            )
            heartbeat_thread.start()

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_execute)
            try:
                return future.result(timeout=timeout_seconds)
            except FuturesTimeoutError as exc:
                elapsed = (datetime.now() - started_at).total_seconds()
                logger.warning(
                    "工作流步骤超时 key=%s name=%s timeout=%s elapsed=%.3fs selection_hash=%s",
                    step_key,
                    step_name,
                    timeout_seconds,
                    elapsed,
                    context.selection_hash,
                )
                if timeout_seconds is None:
                    raise TimeoutError(f"步骤「{step_name}」执行超时（配置值：None）") from exc
                minutes = int(timeout_seconds) // 60
                raise TimeoutError(
                    f"步骤「{step_name}」执行超时（超过 {minutes} 分钟，配置值：{timeout_seconds} 秒）"
                ) from exc
            finally:
                heartbeat_stop.set()
                if heartbeat_thread is not None:
                    heartbeat_thread.join(timeout=1)
                elapsed = (datetime.now() - started_at).total_seconds()
                logger.info(
                    "工作流步骤结束 key=%s name=%s elapsed=%.3fs timeout=%s selection_hash=%s",
                    step_key,
                    step_name,
                    elapsed,
                    timeout_seconds,
                    context.selection_hash,
                )

    def _fail_workflow(
        self,
        db: Session,
        task: EvaluationTask,
        steps: list[dict],
        error_message: str,
        *,
        error_detail: dict | None = None,
    ) -> None:
        for step_index, step in enumerate(steps):
            if step["status"] == "running":
                self._mark_step_failed(db, task, steps, step_index, error_message, error_detail=error_detail)
                break
        task.status = "failed"
        task.current_step = None
        task.pending_action = None
        from app.utils.secret_redaction import redact_sensitive

        safe_error = redact_sensitive(error_message)
        task.error_message = safe_error
        self._persist_task(db, task, steps)
        self._sync_history_run(
            db,
            task,
            status="failed",
            error_message=safe_error,
        )

    def _fail_workflow_unexpected(
        self,
        db: Session,
        project_id: int,
        selection_hash: str,
        error_message: str,
    ) -> None:
        task = self.get_task_by_selection_hash(db, project_id, selection_hash)
        if not task or task.status != "running":
            return
        steps = self._load_steps(task)
        self._fail_workflow(db, task, steps, error_message)

    def _step_parse_files(self, db: Session, context: WorkflowContext) -> dict:
        logger.info(
            "解析文件步骤开始：project_id=%s selected_tender_file_ids=%s selected_bid_file_ids=%s selection_hash=%s",
            context.project_id,
            context.tender_file_ids,
            context.bid_file_ids,
            context.selection_hash,
        )
        tender_parsed = 0
        bid_parsed = 0
        parsed_files: list[dict] = []
        for file_id in context.tender_file_ids:
            uploaded_file = self._get_file(db, file_id)
            logger.info("解析招标文件：%s", self._file_debug_payload(uploaded_file))
            self._ensure_file_parsed(db, uploaded_file)
            db.refresh(uploaded_file)
            parsed_files.append(self._build_parsed_file_entry(db, uploaded_file, "tender"))
            tender_parsed += 1
        for file_id in context.bid_file_ids:
            uploaded_file = self._get_file(db, file_id)
            logger.info("解析投标文件：%s", self._file_debug_payload(uploaded_file))
            self._ensure_file_parsed(db, uploaded_file)
            db.refresh(uploaded_file)
            parsed_files.append(self._build_parsed_file_entry(db, uploaded_file, "bid"))
            bid_parsed += 1
        message = f"已解析招标文件{tender_parsed}个，投标文件{bid_parsed}个"
        return {
            "message": message,
            "result": {
                "tender_file_ids": context.tender_file_ids,
                "bid_file_ids": context.bid_file_ids,
                "tender_parsed_count": tender_parsed,
                "bid_parsed_count": bid_parsed,
                "parsed_files": parsed_files,
            },
        }

    def _build_parsed_file_entry(
        self,
        db: Session,
        uploaded_file: UploadedFile,
        file_type: str,
    ) -> dict:
        parsed_document = (
            db.query(ParsedDocument)
            .filter(ParsedDocument.file_id == uploaded_file.id)
            .first()
        )
        parse_status = uploaded_file.parse_status
        if parsed_document and parsed_document.parse_status:
            parse_status = parsed_document.parse_status
        return {
            "file_id": uploaded_file.id,
            "file_type": file_type,
            "filename": uploaded_file.original_filename,
            "parse_status": parse_status or "unknown",
        }

    def _step_recognize_outline(self, db: Session, context: WorkflowContext) -> dict:
        if not settings.ENABLE_OUTLINE_CONFIRM_STEP:
            return {
                "message": "已跳过文档大纲识别（功能开关关闭）",
                "result": {"feature_enabled": False},
            }
        task = self.get_task_by_selection_hash(db, context.project_id, context.selection_hash)
        if not task:
            raise ValueError("评标任务不存在，无法识别文档大纲")
        if not self.chunk_modes_selected(task):
            files = []
            for file_id in list(dict.fromkeys(context.tender_file_ids + context.bid_file_ids)):
                uploaded_file = self._get_file(db, file_id)
                files.append(
                    {
                        "file_id": uploaded_file.id,
                        "file_name": uploaded_file.original_filename,
                        "file_type": uploaded_file.file_type,
                    }
                )
            raise WorkflowPauseSignal(
                "请选择每个文件的切片方式。默认按约1500字普通切片，无需确认大纲。",
                result={"needs_chunk_mode": True, "task_id": task.id, "files": files},
            )
        all_file_ids = [
            file_id
            for file_id in list(dict.fromkeys(context.tender_file_ids + context.bid_file_ids))
            if self.file_chunk_mode(task, file_id) == "chapter"
        ]
        if not all_file_ids:
            return {
                "message": "全部文件使用普通切片，已跳过大纲识别",
                "result": {"profile_count": 0, "chunk_mode": "plain", "skipped": True},
            }
        profiles: list[dict] = []
        for file_id in all_file_ids:
            uploaded_file = self._get_file(db, file_id)
            parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
            if not parsed_document or parsed_document.parse_status != "success":
                raise ValueError(f"文件尚未解析成功，无法识别大纲：{uploaded_file.original_filename}")
            profile_payload = document_outline_service.recognize_for_task_file(
                db,
                task,
                uploaded_file,
                parsed_document,
            )
            profiles.append(profile_payload)
        db.commit()
        profile_ids = [item["id"] for item in profiles]
        context_payload = self._load_task_context(task)
        context_payload["outline_profile_ids"] = profile_ids
        task.context_json = json.dumps(context_payload, ensure_ascii=False)
        db.commit()
        return {
            "message": f"已识别 {len(profiles)} 份文件的大纲结构",
            "result": {
                "profile_count": len(profiles),
                "profile_ids": profile_ids,
                "file_ids": all_file_ids,
            },
        }

    def _step_confirm_outline_strategy(self, db: Session, context: WorkflowContext) -> dict:
        if not settings.ENABLE_OUTLINE_CONFIRM_STEP:
            return {
                "message": "已跳过人工确认切片策略（功能开关关闭）",
                "result": {"feature_enabled": False},
            }
        task = self.get_task_by_selection_hash(db, context.project_id, context.selection_hash)
        if not task:
            raise ValueError("评标任务不存在")
        if self.chunk_modes_selected(task):
            if not self.files_requiring_outline(task):
                return {
                    "message": "全部文件使用普通切片，已跳过大纲确认",
                    "result": {"chunk_mode": "plain", "skipped": True},
                }
        confirmation = (
            db.query(ChunkStrategyConfirmation)
            .filter(
                ChunkStrategyConfirmation.evaluation_task_id == task.id,
                ChunkStrategyConfirmation.selection_hash == context.selection_hash,
                ChunkStrategyConfirmation.status == "confirmed",
            )
            .order_by(ChunkStrategyConfirmation.confirmed_at.desc(), ChunkStrategyConfirmation.update_time.desc())
            .first()
        )
        if not confirmation or self.chunk_modes_selected(task):
            pending: list[str] = []
            for pid in self.files_requiring_outline(task):
                profile = document_outline_service.get_profile_by_task_file(db, task.id, pid)
                uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == pid).first()
                file_name = uploaded_file.original_filename if uploaded_file else f"文件#{pid}"
                if not profile:
                    pending.append(f"{file_name}：未识别大纲")
                    continue
                if not profile.outline_rules_confirmed:
                    pending.append(f"{file_name}：未确认标题层级规则")
                    continue
                if not profile.chunk_strategy_confirmed:
                    pending.append(f"{file_name}：未确认切片策略")
                    continue
            if not pending and self.chunk_modes_selected(task):
                return {
                    "message": "已确认按章节切片的文件",
                    "result": {"chunk_mode": "chapter", "file_ids": self.files_requiring_outline(task)},
                }
            if pending and self.chunk_modes_selected(task):
                for file_id in list(dict.fromkeys(context.tender_file_ids + context.bid_file_ids)):
                    if self.file_chunk_mode(task, file_id) == "plain":
                        self._generate_chunks_for_file(db, context, file_id)
            detail = "；".join(pending) if pending else "请先确认所有投标文件的标题层级规则与切片策略"
            raise WorkflowPauseSignal(
                f"请先确认文档大纲与切片策略，再继续评标。{detail}",
                result={
                    "needs_confirmation": True,
                    "task_id": task.id,
                    "selection_hash": context.selection_hash,
                    "pending_files": pending,
                },
            )
        return {
            "message": "已确认大纲与切片策略",
            "result": {
                "confirmation_id": confirmation.id,
                "selected_chunk_level": confirmation.selected_chunk_level,
            },
        }

    def _step_generate_chunks(self, db: Session, context: WorkflowContext) -> dict:
        tender_count = 0
        bid_count = 0
        for file_id in context.tender_file_ids:
            tender_count += self._generate_chunks_for_file(db, context, file_id)
        for file_id in context.bid_file_ids:
            bid_count += self._generate_chunks_for_file(db, context, file_id)
        db.expire_all()
        message = f"招标文件切片 {tender_count} 个，投标文件切片 {bid_count} 个"
        return {
            "message": message,
            "result": {
                "tender_chunk_count": tender_count,
                "bid_chunk_count": bid_count,
                "tender_file_ids": context.tender_file_ids,
                "bid_file_ids": context.bid_file_ids,
            },
        }

    def _step_extract_score_rules(self, db: Session, context: WorkflowContext) -> dict:
        logger.info(
            "一键评标-开始提取评分规则：project_id=%s tender_file_ids=%s",
            context.project_id,
            context.tender_file_ids,
        )
        items, cleanup = score_item_extract_service.extract_multiple_tender_files(
            db=db,
            project_id=context.project_id,
            tender_file_ids=context.tender_file_ids,
            selection_hash=context.selection_hash,
            evaluation_task_id=context.evaluation_task_id,
        )
        if not items:
            raise ValueError("未提取到评分项")
        total_score = sum(float(item.max_score or 0) for item in items)
        sources = cleanup.get("sources") or []
        source_desc = "、".join(f"{item['filename']}({item['item_count']}项)" for item in sources)
        message = f"提取评分规则 {len(items)} 项，条目满分合计 {total_score:g} 分（非综合分）"
        if source_desc:
            message = f"{message}；来源：{source_desc}"
        had_existing = any(
            (value or {}).get("had_existing")
            for value in (cleanup.get("cleanup") or {}).values()
        )
        if had_existing:
            message = f"{message}。{SCORE_RULES_CLEANUP_HINT}"
        quality_warnings = [warning for value in (cleanup.get("cleanup") or {}).values()
                            for warning in (value or {}).get("quality_warnings", [])]
        if quality_warnings:
            message = f"{message}；有 {len(quality_warnings)} 条提取质量提示，请核对评分表格。可继续评标"
        return {
            "message": message,
            "result": {
                "item_count": len(items),
                "total_score": total_score,
                "tender_file_ids": context.tender_file_ids,
                "sources": sources,
                "cleanup": cleanup,
                "quality_warnings": quality_warnings,
            },
        }

    def _step_vector_index(self, db: Session, context: WorkflowContext) -> dict:
        db.expire_all()
        indexed_count = vector_index_service.index_project_bid_chunks(
            db,
            context.project_id,
            bid_file_ids=context.bid_file_ids,
            selection_hash=context.selection_hash,
        )
        bid_file_count = len(context.bid_file_ids)
        message = f"已索引投标文件{bid_file_count}个，共{indexed_count}个切片"
        return {
            "message": message,
            "result": {
                "indexed_count": indexed_count,
                "bid_file_ids": context.bid_file_ids,
                "bid_file_count": bid_file_count,
            },
        }

    def _step_reranker_search(self, db: Session, context: WorkflowContext) -> dict:
        score_items = (
            db.query(ScoreItem)
            .filter(
                ScoreItem.project_id == context.project_id,
                ScoreItem.file_id.in_(context.tender_file_ids),
                ScoreItem.selection_hash == context.selection_hash,
                ScoreItem.live_clause(),
            )
            .order_by(ScoreItem.item_index.asc())
            .all()
        )
        if not score_items:
            raise ValueError("请先提取评分项")

        saved, stats = evidence_rerank_service.run_project_rerank(
            db,
            context.project_id,
            score_items,
            context.bid_file_ids,
            selection_hash=context.selection_hash,
            evaluation_task_id=context.evaluation_task_id,
        )
        message = (
            f"生成证据候选 {stats['total']} 条"
            f"（强相关 {stats['strong']}、疑似相关 {stats['medium']}、低相关 {stats['low']}）"
        )
        if stats["no_valid_items"]:
            message = f"{message}；{stats['no_valid_items']} 个评分项未找到有效证据"
        return {
            "message": message,
            "result": {
                "evidence_count": stats["total"],
                "valid_evidence_count": stats["valid"],
                "no_valid_score_items": stats["no_valid_items"],
                "bid_file_ids": context.bid_file_ids,
            },
        }

    def _resolve_task_llm_display(self, context: WorkflowContext, model_id: str | None = None) -> str:
        resolved_id = model_id or resolve_llm_model_id_from_selection(context.model_selection)
        if resolved_id:
            spec = get_model(resolved_id)
            if spec:
                return spec.display_name
            return resolved_id
        # Prefer runtime context only after worker re-bind; never invent a fake model name.
        runtime_id = resolve_llm_model_id_from_selection(context.model_selection)
        if runtime_id:
            spec = get_model(runtime_id)
            return spec.display_name if spec else runtime_id
        return llm_client.get_display_name()

    def _step_ai_score(self, db: Session, context: WorkflowContext) -> dict:
        bound_llm_id = resolve_llm_model_id_from_selection(context.model_selection)
        bound_llm_name = self._resolve_task_llm_display(context, bound_llm_id)
        logger.info(
            "AI评分步骤开始 task_id=%s project_id=%s selected_llm=%s source=%s",
            context.evaluation_task_id,
            context.project_id,
            bound_llm_id,
            ((context.model_selection or {}).get("sources") or {}).get("llm"),
        )

        def _on_progress(progress: dict) -> None:
            # Ensure progress always carries the task-bound model when callback omits it.
            if not progress.get("current_llm"):
                progress["current_llm"] = bound_llm_name
            if not progress.get("current_llm_model_id") and bound_llm_id:
                progress["current_llm_model_id"] = bound_llm_id
            self._update_ai_score_progress(context.evaluation_task_id, progress)

        result = ai_scoring_service.score_project(
            db,
            context.project_id,
            selection_hash=context.selection_hash,
            evaluation_task_id=context.evaluation_task_id,
            tender_file_ids=context.tender_file_ids,
            progress_callback=_on_progress,
        )
        failed = result.get("failed_items") or []
        success_count = result.get("success_count") or 0
        failed_count = result.get("failed_count") or len(failed)
        items = result.get("items") or []
        total = result.get("total") or len(items)
        # Prefer the model actually used during scoring if progress reported one.
        actual_llm = result.get("current_llm") or bound_llm_name
        progress = {
            "status": "completed_with_failures" if failed else "completed",
            "phase": "ai_score",
            "total": total,
            "completed": total,
            "success_count": success_count,
            "failed_count": failed_count,
            "percent": 100 if total else 0,
            "current_index": total,
            "current_score_item_id": None,
            "current_item_name": "",
            "waiting_model": False,
            "current_llm": actual_llm,
            "current_llm_model_id": result.get("current_llm_model_id") or bound_llm_id,
            "message": (
                f"部分失败，需人工处理：成功 {success_count} 项，失败 {failed_count} 项"
                if failed
                else f"生成AI评分结果 {len(items)} 项"
            ),
        }
        self._update_ai_score_progress(context.evaluation_task_id, progress)
        if failed:
            message = progress["message"]
            return {
                "message": message,
                "result": {
                    "score_count": len(items),
                    "success_count": success_count,
                    "failed_count": failed_count,
                    "partial_failure": True,
                    "failed_items": failed,
                    "ai_score_progress": progress,
                    "llm_model": progress["current_llm"],
                    "error_detail": {
                        "partial_failure": True,
                        "summary": message,
                        "failed_items": failed,
                    },
                },
            }
        message = progress["message"]
        return {
            "message": message,
            "result": {
                "score_count": len(items),
                "ai_score_progress": progress,
                "llm_model": progress["current_llm"],
            },
        }

    def _step_generate_report(self, db: Session, context: WorkflowContext) -> dict:
        if not db.query(AIScoreResult).filter(
            AIScoreResult.selection_hash == context.selection_hash
        ).first():
            raise ValueError("请先生成AI评分")
        selection_hash = context.selection_hash
        task = self.get_task_by_selection_hash(db, context.project_id, selection_hash)
        tender_names = self._file_names(db, context.tender_file_ids)
        bid_names = self._file_names(db, context.bid_file_ids)
        payload = self._load_task_context(task) if task else {}
        history_run_id = payload.get("history_run_id") or getattr(context, "history_run_id", None)
        if not history_run_id and task:
            # Improvement step normally creates the history run first.
            history_run = evaluation_history_service.create_from_completed_task(db, task)
            history_run_id = history_run.id if history_run else None
            if history_run_id:
                payload["history_run_id"] = history_run_id
                task.context_json = json.dumps(payload, ensure_ascii=False)
                db.commit()

        report_status = None
        if history_run_id:
            try:
                from app.services.evaluation_report_service import evaluation_report_service

                report_payload = evaluation_report_service.ensure_report(
                    db, context.project_id, int(history_run_id), force=False
                )
                report_status = report_payload.get("status")
            except Exception:
                logger.exception(
                    "结构化评标报告生成失败（继续导出文件） history_run_id=%s",
                    history_run_id,
                )

        excel_path = report_export_service.export_excel(
            db,
            context.project_id,
            selection_hash=context.selection_hash,
            history_run_id=int(history_run_id) if history_run_id else None,
        )
        word_path = report_export_service.export_word(
            db,
            context.project_id,
            selection_hash=context.selection_hash,
            history_run_id=int(history_run_id) if history_run_id else None,
        )
        if task:
            payload = self._load_task_context(task)
            payload.update(
                {
                    "excel_path": str(excel_path),
                    "word_path": str(word_path),
                    "excel_name": excel_path.name,
                    "word_name": word_path.name,
                    "tender_file_ids": context.tender_file_ids,
                    "bid_file_ids": context.bid_file_ids,
                    "tender_filenames": tender_names,
                    "bid_filenames": bid_names,
                    "ai_report_status": report_status,
                }
            )
            task.context_json = json.dumps(payload, ensure_ascii=False)
            db.commit()
            try:
                evaluation_history_service.attach_reports_to_history_run(db, task)
            except Exception:
                logger.exception(
                    "报告回写历史失败（不影响本地下载） task_id=%s",
                    task.id,
                )
        message = "Excel和Word报告已生成"
        return {
            "message": message,
            "result": {
                "excel_name": excel_path.name,
                "word_name": word_path.name,
                "tender_filenames": tender_names,
                "bid_filenames": bid_names,
                "history_run_id": history_run_id,
                "ai_report_status": report_status,
            },
        }

    def _step_improvement_suggestions(self, db: Session, context: WorkflowContext) -> dict:
        """After AI scores: ensure history_run_id, then auto-generate suggestions before report.

        Uses the task-bound LLM model_id with allow_fallback=False. Partial failures
        do not invalidate already-saved AI scores and do not block report generation.
        """
        task = (
            db.query(EvaluationTask)
            .filter(EvaluationTask.id == context.evaluation_task_id)
            .first()
        )
        if not task:
            raise ValueError("评标任务不存在")

        # Create immutable history snapshot first so suggestions bind to history_run_id.
        history_run = evaluation_history_service.create_from_completed_task(db, task)
        if not history_run:
            raise ValueError("无法创建或获取历史评标快照，暂不能生成补强建议")

        db.refresh(task)
        payload = self._load_task_context(task)
        payload["history_run_id"] = history_run.id
        task.context_json = json.dumps(payload, ensure_ascii=False)
        db.commit()

        model_id = resolve_llm_model_id_from_selection(context.model_selection)
        if not model_id:
            raise ValueError("本次评标未绑定大语言模型，无法生成补强建议")
        model_label = self._resolve_task_llm_display(context, model_id)
        max_workers = max(1, int(getattr(settings, "IMPROVEMENT_SUGGESTION_MAX_WORKERS", 2) or 2))

        logger.info(
            "补强建议步骤开始 task_id=%s history_run_id=%s model_id=%s max_workers=%s",
            task.id,
            history_run.id,
            model_id,
            max_workers,
        )

        def _on_progress(progress: dict) -> None:
            if not progress.get("current_llm"):
                progress["current_llm"] = model_label
            if not progress.get("current_llm_model_id"):
                progress["current_llm_model_id"] = model_id
            self._update_improvement_progress(context.evaluation_task_id, progress)

        # Publish initial real totals immediately so the UI progress bar appears.
        initial_progress = improvement_suggestion_service.progress_for_history_run(
            db,
            history_run_id=history_run.id,
            model_id=model_id,
            model_label=model_label,
        )
        initial_progress["status"] = "running"
        initial_progress["message"] = (
            f"开始生成补强建议：共 {initial_progress.get('total') or 0} 项；模型 {model_label}"
        )
        _on_progress(initial_progress)

        batch = improvement_suggestion_service.run_batch_for_history_run(
            db,
            project_id=context.project_id,
            history_run_id=history_run.id,
            model_id=model_id,
            skip_completed=True,
            only_failed_or_missing=True,
            max_workers=max_workers,
            progress_callback=_on_progress,
        )
        progress = batch.get("progress") or {}
        failed_count = int(progress.get("failed_count") or batch.get("failed_count") or 0)
        success_count = int(progress.get("success_count") or batch.get("success_count") or 0)
        total = int(progress.get("total") or len(batch.get("score_item_ids") or []))
        failed_items = progress.get("failed_items") or batch.get("failed_items") or []
        partial = failed_count > 0
        message = progress.get("message") or (
            f"补强建议部分失败：成功 {success_count}，失败 {failed_count}"
            if partial
            else f"补强建议已完成：成功 {success_count}/{total} 项"
        )
        self._update_improvement_progress(context.evaluation_task_id, progress)
        return {
            "message": message,
            "result": {
                "history_run_id": history_run.id,
                "total": total,
                "success_count": success_count,
                "failed_count": failed_count,
                "partial_failure": partial,
                "failed_items": failed_items,
                "status_by_score_item_id": progress.get("status_by_score_item_id") or {},
                "improvement_progress": progress,
                "llm_model": model_label,
                "llm_model_id": model_id,
                "error_detail": {
                    "partial_failure": partial,
                    "summary": message,
                    "failed_items": failed_items,
                }
                if partial
                else None,
            },
        }

    def _update_improvement_progress(self, task_id: int | None, progress: dict) -> None:
        if not task_id:
            return
        db = SessionLocal()
        try:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()
            if not task:
                return
            context = self._load_task_context(task)
            context["improvement_progress"] = progress
            task.context_json = json.dumps(context, ensure_ascii=False)

            steps = self._load_steps(task)
            for step in steps:
                if step.get("key") != "improvement_suggestions":
                    continue
                if step.get("status") == "running":
                    completed = int(progress.get("completed") or progress.get("processed") or 0)
                    total = int(progress.get("total") or 0)
                    percent = int(progress.get("percent") or 0)
                    success = int(progress.get("success_count") or 0)
                    failed = int(progress.get("failed_count") or 0)
                    remaining = int(progress.get("remaining") or max(total - completed, 0))
                    llm_name = progress.get("current_llm") or "—"
                    step["message"] = (
                        f"AI投标文件补强建议生成中 进度：{completed}/{total}项 "
                        f"（{percent}%）；已成功：{success}；失败：{failed}；剩余：{remaining}；"
                        f"当前使用模型：{llm_name}"
                    )
                    result = dict(step.get("result") or {})
                    result["improvement_progress"] = progress
                    result["llm_model"] = llm_name
                    result["llm_model_id"] = progress.get("current_llm_model_id")
                    result["failed_items"] = list(progress.get("failed_items") or [])
                    result["status_by_score_item_id"] = progress.get("status_by_score_item_id") or {}
                    result["success_count"] = success
                    result["failed_count"] = failed
                    result["total"] = total
                    if failed:
                        result["partial_failure"] = True
                        result["error_detail"] = {
                            "partial_failure": True,
                            "summary": f"补强建议部分失败：成功 {success}，失败 {failed}",
                            "failed_items": result["failed_items"],
                        }
                    step["result"] = result
                break
            task.steps_json = json.dumps(steps, ensure_ascii=False)
            task.update_time = datetime.now()
            db.commit()
            # Persist into history run so switching combos / refreshing restores progress.
            self._sync_history_run(
                db,
                task,
                status="running",
                phase_message="AI补强建议生成中",
                step_progress={"improvement_suggestions": progress},
            )
        except Exception:
            logger.exception("更新补强建议进度失败：task_id=%s", task_id)
            db.rollback()
        finally:
            db.close()

    def _detect_parser_name(self, parsed_document: ParsedDocument | None, file_suffix: str) -> str:
        if parsed_document and parsed_document.json_path:
            json_path = Path(parsed_document.json_path)
            if json_path.exists():
                try:
                    payload = json.loads(json_path.read_text(encoding="utf-8", errors="ignore"))
                    parser = payload.get("parser")
                    if parser:
                        return str(parser)
                except Exception:
                    pass
        suffix = (file_suffix or "").lower()
        if suffix == ".pdf":
            return "pymupdf_pdfplumber"
        if suffix in {".docx", ".doc"}:
            return "python-docx"
        return "mineru"

    def _build_parse_failure_detail(
        self,
        uploaded_file: UploadedFile,
        *,
        parsed_document: ParsedDocument | None = None,
        reason: str = "",
        exception: Exception | None = None,
        parser: str | None = None,
    ) -> dict:
        from app.utils.secret_redaction import redact_sensitive

        file_path = Path(uploaded_file.file_path)
        suffix = self._resolve_file_suffix(uploaded_file)
        detail = {
            "file_id": uploaded_file.id,
            "original_filename": uploaded_file.original_filename,
            "file_path": uploaded_file.file_path,
            "file_ext": uploaded_file.file_ext,
            "resolved_suffix": suffix,
            "file_exists": file_path.exists(),
            "parse_status": uploaded_file.parse_status,
            "parser": parser or self._detect_parser_name(parsed_document, suffix),
            "error_message": redact_sensitive(reason),
            "traceback_summary": redact_sensitive(traceback.format_exc()) if exception else None,
        }
        if parsed_document:
            detail["parsed_document_status"] = parsed_document.parse_status
            detail["parsed_document_error"] = parsed_document.error_message
            detail["json_path"] = parsed_document.json_path
            detail["json_exists"] = bool(parsed_document.json_path and Path(parsed_document.json_path).exists())
        return detail

    def _parse_single_file(self, db: Session, uploaded_file: UploadedFile) -> dict | None:
        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == uploaded_file.id).first()
        if not parsed_document:
            parsed_document = ParsedDocument(
                project_id=uploaded_file.project_id,
                file_id=uploaded_file.id,
                parse_status="pending",
            )
            db.add(parsed_document)
            db.commit()
            db.refresh(parsed_document)

        uploaded_file.parse_status = "parsing"
        parsed_document.parse_status = "parsing"
        parsed_document.error_message = None
        db.commit()

        suffix = self._resolve_file_suffix(uploaded_file)
        parser = self._detect_parser_name(parsed_document, suffix)
        logger.info(
            "开始解析单文件：file_id=%s filename=%s path=%s exists=%s ext=%s parser=%s",
            uploaded_file.id,
            uploaded_file.original_filename,
            uploaded_file.file_path,
            Path(uploaded_file.file_path).exists(),
            suffix,
            parser,
        )

        try:
            parse_result = document_parse_service.parse_file(
                project_id=uploaded_file.project_id,
                file_id=uploaded_file.id,
                file_path=uploaded_file.file_path,
            )
            parsed_document.parse_status = parse_result.parse_status
            parsed_document.markdown_path = parse_result.markdown_path
            parsed_document.json_path = parse_result.json_path
            parsed_document.text_path = parse_result.text_path
            parsed_document.content_preview = parse_result.content_preview
            parsed_document.error_message = parse_result.error_message
            parsed_document.parse_time = parse_result.parse_time
        except Exception as exc:
            logger.exception(
                "文档解析异常：file_id=%s filename=%s",
                uploaded_file.id,
                uploaded_file.original_filename,
            )
            parsed_document.parse_status = "failed"
            from app.utils.secret_redaction import redact_sensitive

            parsed_document.error_message = redact_sensitive(f"文档解析异常：{type(exc).__name__}")
            parsed_document.parse_time = datetime.now()
            uploaded_file.parse_status = parsed_document.parse_status
            db.commit()
            return self._build_parse_failure_detail(
                uploaded_file,
                parsed_document=parsed_document,
                reason=str(exc),
                exception=exc,
                parser=parser,
            )

        uploaded_file.parse_status = parsed_document.parse_status
        db.commit()
        if parsed_document.parse_status != "success":
            reason = parsed_document.error_message or "result.json 未生成或解析未成功"
            return self._build_parse_failure_detail(
                uploaded_file,
                parsed_document=parsed_document,
                reason=reason,
                parser=parser,
            )
        return None

    def _get_file(self, db: Session, file_id: int) -> UploadedFile:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")
        return uploaded_file

    def _ensure_file_parsed(self, db: Session, uploaded_file: UploadedFile) -> str:
        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == uploaded_file.id).first()
        json_path = Path(parsed_document.json_path) if parsed_document and parsed_document.json_path else None
        has_valid_result = (
            uploaded_file.parse_status == "success"
            and self._has_parsed_document(db, uploaded_file.id)
            and json_path
            and json_path.exists()
        )
        if has_valid_result:
            logger.info(
                "跳过已解析文件：file_id=%s filename=%s json=%s",
                uploaded_file.id,
                uploaded_file.original_filename,
                json_path,
            )
            return "解析成功"

        failure_detail = self._parse_single_file(db, uploaded_file)
        db.refresh(uploaded_file)
        if uploaded_file.parse_status != "success":
            parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == uploaded_file.id).first()
            if not failure_detail:
                reason = parsed_document.error_message if parsed_document else "未知解析错误"
                failure_detail = self._build_parse_failure_detail(
                    uploaded_file,
                    parsed_document=parsed_document,
                    reason=reason or "解析未成功",
                )
            summary = failure_detail.get("error_message") or failure_detail.get("parsed_document_error") or "未知原因"
            message = (
                f"文件解析失败：{uploaded_file.original_filename}\n"
                f"原因：{summary}"
            )
            raise WorkflowStepError(message, error_detail=failure_detail)
        return "解析成功"

    def _generate_chunks_for_file(self, db: Session, context: WorkflowContext, file_id: int) -> int:
        uploaded_file = self._get_file(db, file_id)
        existing_chunk_count = db.query(DocumentChunk.id).filter(DocumentChunk.file_id == file_id).count()
        # document_chunks 是“文件级”产物，不应该因为切换 selection_hash 而重复删除/重建。
        # 否则会触发 FK 清理（score_items/evidence_candidates），导致其它文件组合的历史结果丢失。
        if existing_chunk_count > 0:
            return existing_chunk_count

        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
        if not parsed_document or not parsed_document.json_path:
            raise ValueError(f"缺少解析结果，无法切片：{uploaded_file.original_filename}")
        task = db.query(EvaluationTask).filter(EvaluationTask.id == context.evaluation_task_id).first()
        mode = self.file_chunk_mode(task, file_id) if task is not None else None
        strategy = {"chunk_mode": "plain"} if mode == "plain" else None
        if strategy is None and settings.ENABLE_OUTLINE_CONFIRM_STEP:
            outline_profile = (
                db.query(DocumentOutlineProfile)
                .filter(
                    DocumentOutlineProfile.evaluation_task_id == context.evaluation_task_id,
                    DocumentOutlineProfile.file_id == file_id,
                    DocumentOutlineProfile.selection_hash == context.selection_hash,
                )
                .order_by(DocumentOutlineProfile.update_time.desc())
                .first()
            )
            if not outline_profile:
                raise ValueError(f"缺少文档大纲识别结果，无法切片：{uploaded_file.original_filename}")

            level_rules: list[dict] = []
            selected_chunk_level = 1
            if outline_profile.level_rules_json:
                level_rules = self._parse_json_text(outline_profile.level_rules_json, [])
            if outline_profile.selected_chunk_level:
                selected_chunk_level = int(outline_profile.selected_chunk_level)
            elif outline_profile.default_chunk_level:
                selected_chunk_level = int(outline_profile.default_chunk_level)

            if not level_rules:
                confirmation = self._get_confirmed_chunk_strategy(db, context)
                if confirmation:
                    estimated_payload = self._parse_json_text(confirmation.estimated_chunk_count_json, {})
                    file_strategies = estimated_payload.get("file_strategies") or {}
                    file_strategy = file_strategies.get(str(file_id)) or file_strategies.get(file_id)
                    resolved_rules, resolved_level = self._resolve_file_strategy_params(file_strategy)
                    if resolved_rules:
                        level_rules = resolved_rules
                    if resolved_level is not None:
                        selected_chunk_level = resolved_level
                    if not level_rules:
                        level_rules = self._parse_json_text(confirmation.level_rules_json, [])
                        selected_chunk_level = int(confirmation.selected_chunk_level or selected_chunk_level)
                if not level_rules:
                    level_rules = document_outline_service.effective_level_rules(outline_profile)

            selected_pattern_key = chunk_strategy_service.selected_pattern_key(
                level_rules,
                selected_chunk_level,
            )
            outline_tree = self._parse_json_text(outline_profile.outline_tree_json, [])
            if selected_pattern_key:
                strategy = {
                    "selected_chunk_level": selected_chunk_level,
                    "selected_pattern_key": selected_pattern_key,
                    "level_rules": level_rules,
                    "outline_tree": outline_tree,
                }
        chunks, _ = chunk_service.generate_chunks(
            project_id=context.project_id,
            file_id=file_id,
            result_json_path=parsed_document.json_path,
            strategy=strategy,
        )
        if not chunks:
            raise ValueError(f"未生成有效切片：{uploaded_file.original_filename}")
        payload = chunk_service.replace_file_chunks(
            db,
            uploaded_file,
            chunks,
            selection_hash=context.selection_hash or None,
        )
        return payload["chunk_count"]

    @staticmethod
    def _resolve_file_strategy_params(file_strategy: dict | None) -> tuple[list[dict], int | None]:
        """从确认记录 file_strategies 项解析切片参数，兼容旧格式（含 preview_result）与新摘要格式。"""
        if not file_strategy:
            return [], None
        level_rules = file_strategy.get("level_rules") or []
        selected_level = file_strategy.get("selected_chunk_level")
        if not level_rules or selected_level is None:
            legacy_preview = file_strategy.get("preview_result") or {}
            if not level_rules:
                level_rules = legacy_preview.get("level_rules") or []
            if selected_level is None:
                legacy_level = legacy_preview.get("level_index")
                if legacy_level is not None:
                    selected_level = legacy_level
        if selected_level is not None:
            selected_level = int(selected_level)
        return level_rules, selected_level

    def _get_confirmed_chunk_strategy(self, db: Session, context: WorkflowContext) -> ChunkStrategyConfirmation | None:
        return (
            db.query(ChunkStrategyConfirmation)
            .filter(
                ChunkStrategyConfirmation.evaluation_task_id == context.evaluation_task_id,
                ChunkStrategyConfirmation.selection_hash == context.selection_hash,
                ChunkStrategyConfirmation.status == "confirmed",
            )
            .order_by(ChunkStrategyConfirmation.confirmed_at.desc(), ChunkStrategyConfirmation.update_time.desc())
            .first()
        )

    def _search_with_reranker(self, db: Session, score_item: ScoreItem, bid_file_id: int) -> list[dict]:
        recall_top_k = 20
        final_top_k = 5
        vector_results = self._search_score_item_vectors(db, score_item, top_k=recall_top_k)
        vector_results = [item for item in vector_results if item["file_id"] == bid_file_id]
        if not vector_results:
            return []

        query = self._build_score_item_query(score_item, include_category=False)
        try:
            reranked = reranker_service.rerank(query, vector_results, top_k=final_top_k)
        except Exception as exc:
            if settings.RERANKER_PROVIDER == "company_api":
                raise RuntimeError("Reranker 调用失败，证据精排未完成") from exc
            return [
                self._with_vector_only_fields(result, reason=f"向量检索命中；Reranker 不可用，已降级：{exc}")
                for result in vector_results[:final_top_k]
            ]
        return [self._with_reranker_fields(result) for result in reranked]

    def _search_score_item_vectors(self, db: Session, score_item: ScoreItem, top_k: int = 5) -> list[dict]:
        query = self._build_score_item_query(score_item)
        query_embedding = embedding_service.encode_text(query)
        matches = vector_store_service.search(
            score_item.project_id,
            query_embedding,
            top_k=top_k,
            selection_hash=getattr(score_item, "selection_hash", None),
        )
        results = []
        for match in matches:
            metadata = match["metadata"]
            chunk_id = int(metadata.get("chunk_id") or 0)
            chunk = db.query(DocumentChunk).filter(DocumentChunk.id == chunk_id).first()
            if not chunk:
                continue
            results.append(
                {
                    "chunk_id": chunk.id,
                    "file_id": chunk.file_id,
                    "title_path": chunk.title_path,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "content": chunk.content,
                    "similarity_score": match["similarity_score"],
                }
            )
        return results

    def _build_vector_record(self, chunk: DocumentChunk, document: str, embedding: list[float]) -> dict:
        return {
            "id": str(chunk.id),
            "embedding": embedding,
            "document": document,
            "metadata": {
                "project_id": chunk.project_id,
                "file_id": chunk.file_id,
                "chunk_id": chunk.id,
                "chunk_index": chunk.chunk_index,
                "title_path": chunk.title_path,
                "page_start": chunk.page_start or 0,
                "page_end": chunk.page_end or 0,
                "chunk_type": chunk.chunk_type,
            },
        }

    def _build_score_item_query(self, score_item: ScoreItem, include_category: bool = True) -> str:
        parts = [
            score_item.item_name,
            score_item.score_rule or "",
            score_item.evidence_required or "",
        ]
        if include_category:
            parts.append(score_item.category)
        return "\n".join(item for item in parts if item)

    def _with_vector_only_fields(self, result: dict, reason: str = "向量语义检索命中") -> dict:
        item = result.copy()
        item["match_score"] = item["similarity_score"]
        item["rerank_score"] = None
        item["search_method"] = "vector"
        item["match_reason"] = reason
        return item

    def _with_reranker_fields(self, result: dict) -> dict:
        item = result.copy()
        item["match_score"] = item["rerank_score"]
        item["search_method"] = "vector_rerank"
        item["match_reason"] = "向量检索召回，Reranker精排命中。"
        return item

    def _build_evidence_text(self, result: dict) -> str:
        content = (result.get("content") or "").strip()
        if content:
            return content
        return (result.get("title_path") or "").strip()

    def _decimal_or_none(self, value) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(round(float(value), 4)))

    def _files_by_type(self, db: Session, project_id: int, file_type: str) -> list[UploadedFile]:
        return (
            db.query(UploadedFile)
            .filter(UploadedFile.project_id == project_id, UploadedFile.file_type == file_type)
            .order_by(UploadedFile.id.asc())
            .all()
        )

    def _has_parsed_document(self, db: Session, file_id: int) -> bool:
        doc = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
        return bool(doc and doc.parse_status == "success" and doc.json_path)

    def _default_steps(self) -> list[dict]:
        return [
            {
                "key": item["key"],
                "name": item["name"],
                "status": "pending",
                "message": "",
                "result": {},
                "started_at": None,
                "finished_at": None,
            }
            for item in WORKFLOW_STEPS
        ]

    def _load_steps(self, task: EvaluationTask) -> list[dict]:
        try:
            steps = json.loads(task.steps_json or "[]")
        except Exception:
            steps = []
        if not steps:
            return self._default_steps()
        default_steps = self._default_steps()
        step_map = {step.get("key"): step for step in steps if step.get("key")}
        merged = []
        for default_step in default_steps:
            current = step_map.get(default_step["key"])
            if not current:
                # Newly introduced steps on already-completed legacy runs should not
                # drag total progress below 100%.
                if task.status == "completed" and default_step["key"] == "improvement_suggestions":
                    legacy = dict(default_step)
                    legacy["status"] = "success"
                    legacy["message"] = (
                        "该次评标完成时尚未包含自动补强建议步骤（可在评分结果预览中手动生成）"
                    )
                    legacy["result"] = {"legacy_skipped": True}
                    merged.append(legacy)
                else:
                    merged.append(default_step)
                continue
            merged.append(
                {
                    "key": default_step["key"],
                    "name": default_step["name"],
                    "status": current.get("status", default_step["status"]),
                    "message": current.get("message", default_step["message"]),
                    "result": current.get("result", default_step["result"]),
                    "started_at": current.get("started_at"),
                    "finished_at": current.get("finished_at"),
                }
            )
        return merged

    def _persist_task(self, db: Session, task: EvaluationTask, steps: list[dict]) -> None:
        task.steps_json = json.dumps(steps, ensure_ascii=False)
        task.update_time = datetime.now()
        db.commit()
        db.refresh(task)

    def _step_index(self, step_key: str) -> int:
        for index, item in enumerate(WORKFLOW_STEPS):
            if item["key"] == step_key:
                return index
        raise ValueError(f"未知步骤：{step_key}")

    def _sync_history_run(self, db: Session, task: EvaluationTask, **kwargs) -> None:
        try:
            from app.services.evaluation_history_service import evaluation_history_service

            evaluation_history_service.sync_run_from_task(db, task, **kwargs)
        except Exception:
            logger.exception("同步历史运行状态失败 task_id=%s", getattr(task, "id", None))

    def _freeze_step_artifacts(self, db: Session, task: EvaluationTask, step_key: str) -> None:
        """Persist immutable step artifacts for the current history run."""
        try:
            from app.services.evaluation_artifact_store import evaluation_artifact_store
            from app.services.evaluation_history_service import evaluation_history_service

            context = self._load_task_context(task)
            history_run_id = context.get("history_run_id")
            if not history_run_id:
                return
            run = evaluation_history_service.get_run(db, task.project_id, int(history_run_id))
            if not run or not run.run_instance_id:
                return

            steps = self._load_steps(task)
            step = next((item for item in steps if item.get("key") == step_key), None)
            result = (step or {}).get("result") if isinstance((step or {}).get("result"), dict) else {}

            if step_key == "parse_files":
                from app.models.parsed_document import ParsedDocument
                from app.models.uploaded_file import UploadedFile

                file_ids = list(dict.fromkeys([*(context.get("tender_file_ids") or []), *(context.get("bid_file_ids") or [])]))
                if not file_ids:
                    tender_ids, bid_ids = self._read_selected_file_ids(task)
                    file_ids = [*tender_ids, *bid_ids]
                docs = (
                    db.query(ParsedDocument)
                    .filter(ParsedDocument.file_id.in_(file_ids))
                    .all()
                    if file_ids
                    else []
                )
                summary = []
                for doc in docs:
                    uploaded = db.query(UploadedFile).filter(UploadedFile.id == doc.file_id).first()
                    summary.append(
                        {
                            "file_id": doc.file_id,
                            "file_name": uploaded.original_filename if uploaded else None,
                            "parse_status": doc.parse_status,
                            "parser": doc.parser,
                            "json_path": doc.json_path,
                            "markdown_path": getattr(doc, "markdown_path", None),
                            "error_message": doc.error_message,
                        }
                    )
                    if doc.json_path:
                        parent = Path(doc.json_path).parent
                        evaluation_artifact_store.copy_tree(
                            db,
                            history_run=run,
                            step_key=step_key,
                            artifact_type="parse_bundle",
                            name=f"file_{doc.file_id}",
                            source_dir=parent,
                            dest_subdir=f"parse/{doc.file_id}",
                            meta={"file_id": doc.file_id, "parse_status": doc.parse_status},
                        )
                evaluation_artifact_store.write_json(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="parse_summary",
                    name="summary",
                    payload={"files": summary, "result": result},
                )
            elif step_key in {"recognize_outline", "confirm_outline_strategy"}:
                from app.services.document_outline_service import document_outline_service

                profiles = document_outline_service.list_profiles_by_task(db, task.id)
                file_ids = [profile.file_id for profile in profiles]
                from app.models.uploaded_file import UploadedFile

                file_map = {
                    item.id: item
                    for item in (
                        db.query(UploadedFile).filter(UploadedFile.id.in_(file_ids)).all() if file_ids else []
                    )
                }
                serialized = [
                    document_outline_service.serialize_profile(
                        profile, uploaded_file=file_map.get(profile.file_id)
                    )
                    for profile in profiles
                ]
                artifact_type = "outline_auto" if step_key == "recognize_outline" else "outline_confirmed"
                evaluation_artifact_store.write_json(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type=artifact_type,
                    name="outline",
                    payload={
                        "profiles": serialized,
                        "title_format_options": document_outline_service.title_format_options(),
                        "result": result,
                    },
                    subdir="outline",
                )
            elif step_key == "generate_chunks":
                from app.models.document_chunk import DocumentChunk

                tender_ids, bid_ids = self._read_selected_file_ids(task)
                file_ids = [*tender_ids, *bid_ids]
                rows = []
                if file_ids:
                    chunks = (
                        db.query(DocumentChunk)
                        .filter(DocumentChunk.file_id.in_(file_ids))
                        .order_by(DocumentChunk.file_id.asc(), DocumentChunk.chunk_index.asc())
                        .all()
                    )
                    for chunk in chunks:
                        rows.append(
                            {
                                "id": chunk.id,
                                "file_id": chunk.file_id,
                                "chunk_index": chunk.chunk_index,
                                "content": chunk.content,
                                "title_path": chunk.title_path,
                                "page_start": chunk.page_start,
                                "page_end": chunk.page_end,
                                "chunk_mode": getattr(chunk, "chunk_mode", None),
                            }
                        )
                evaluation_artifact_store.write_jsonl(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="chunks_bundle",
                    name="chunks",
                    rows=rows,
                    meta={"result": result},
                    subdir="chunks",
                )
            elif step_key == "extract_score_rules":
                from app.services.score_rule_query_service import score_rule_query_service

                tree = score_rule_query_service.load_score_rule_tree(
                    db,
                    project_id=task.project_id,
                    selection_hash=task.selection_hash,
                    evaluation_task_id=task.id,
                )
                evaluation_artifact_store.write_json(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="score_rules",
                    name="score_rules",
                    payload={"score_tree": tree, "result": result},
                )
            elif step_key == "vector_index":
                evaluation_artifact_store.write_json(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="vector_meta",
                    name="vector_meta",
                    payload={
                        "result": result,
                        "collection": f"project_{task.project_id}_sel_{task.selection_hash}",
                        "model_selection": context.get("model_selection"),
                    },
                )
            elif step_key == "reranker_search":
                # Freeze the full live candidate set for THIS run_instance_id before
                # any later same-hash re-run replaces evidence_candidates.
                from app.models.evidence_candidate import EvidenceCandidate
                from app.services.review_workbench_service import review_workbench_service

                candidates = (
                    db.query(EvidenceCandidate)
                    .filter(
                        EvidenceCandidate.project_id == task.project_id,
                        EvidenceCandidate.selection_hash == task.selection_hash,
                    )
                    .order_by(
                        EvidenceCandidate.score_item_id.asc(),
                        EvidenceCandidate.rerank_score.desc(),
                        EvidenceCandidate.match_score.desc(),
                        EvidenceCandidate.id.asc(),
                    )
                    .all()
                )
                rows = [
                    review_workbench_service._serialize_evidence(db, candidate)
                    for candidate in candidates
                ]
                model_selection = context.get("model_selection") if isinstance(context.get("model_selection"), dict) else {}
                reranker_model = (
                    (model_selection.get("effective") or {}).get("reranker")
                    or (model_selection.get("selected") or {}).get("reranker")
                )
                evaluation_artifact_store.write_jsonl(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="rerank_evidence",
                    name="evidence",
                    rows=rows,
                    meta={
                        "result": result,
                        "selection_hash": task.selection_hash,
                        "evaluation_task_id": task.id,
                        "run_instance_id": run.run_instance_id,
                        "reranker_model": reranker_model,
                        "evidence_count": len(rows),
                        "valid_count": sum(1 for row in rows if row.get("is_valid_evidence")),
                    },
                    subdir="rerank",
                )
            elif step_key == "ai_score":
                from app.services.review_workbench_service import review_workbench_service

                tender_ids, bid_ids = self._read_selected_file_ids(task)
                workbench = review_workbench_service.get_project_workbench(
                    db,
                    task.project_id,
                    tender_file_ids=tender_ids,
                    bid_file_ids=bid_ids,
                    light=False,
                    allow_incomplete_task=True,
                )
                evaluation_artifact_store.write_json(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="ai_scores",
                    name="ai_scores",
                    payload=workbench or {},
                )
            elif step_key == "generate_report":
                excel_path = context.get("excel_path")
                word_path = context.get("word_path")
                if excel_path:
                    evaluation_artifact_store.copy_file(
                        db,
                        history_run=run,
                        step_key=step_key,
                        artifact_type="report_excel",
                        name="excel",
                        source_file=Path(excel_path),
                        dest_subdir="reports",
                        meta={"excel_name": context.get("excel_name")},
                    )
                if word_path:
                    evaluation_artifact_store.copy_file(
                        db,
                        history_run=run,
                        step_key=step_key,
                        artifact_type="report_word",
                        name="word",
                        source_file=Path(word_path),
                        dest_subdir="reports",
                        meta={"word_name": context.get("word_name")},
                    )
            db.commit()
        except Exception:
            logger.exception(
                "冻结步骤产物失败 task_id=%s step_key=%s",
                getattr(task, "id", None),
                step_key,
            )
            try:
                db.rollback()
            except Exception:
                pass

    def _mark_step_running(self, db: Session, task: EvaluationTask, steps: list[dict], index: int) -> None:
        step = steps[index]
        step["status"] = "running"
        step["message"] = "执行中..."
        step["started_at"] = datetime.now().isoformat()
        task.current_step = step["key"]
        self._persist_task(db, task, steps)
        self._sync_history_run(db, task, status="running")

    def _mark_step_success(
        self,
        db: Session,
        task: EvaluationTask,
        steps: list[dict],
        index: int,
        payload: str | dict,
    ) -> None:
        step = steps[index]
        step["status"] = "success"
        if isinstance(payload, dict):
            step["message"] = payload.get("message", "")
            step["result"] = payload.get("result") or {}
        else:
            step["message"] = payload
            step["result"] = {}
        step["finished_at"] = datetime.now().isoformat()
        if step["key"] == "confirm_outline_strategy":
            task.pending_action = None
        self._persist_task(db, task, steps)
        self._freeze_step_artifacts(db, task, step["key"])
        self._sync_history_run(db, task)

    def _mark_step_waiting_confirmation(
        self,
        db: Session,
        task: EvaluationTask,
        steps: list[dict],
        index: int,
        message: str,
        result: dict | None = None,
    ) -> None:
        step = steps[index]
        step["status"] = "waiting_confirmation"
        step["message"] = message
        step["result"] = result or {}
        step["finished_at"] = datetime.now().isoformat()
        task.status = "awaiting_confirmation"
        task.current_step = step["key"]
        task.pending_action = (
            "choose_chunk_mode" if (result or {}).get("needs_chunk_mode") else "confirm_outline_strategy"
        )
        task.error_message = None
        self._persist_task(db, task, steps)
        self._freeze_step_artifacts(db, task, step["key"])
        self._sync_history_run(
            db,
            task,
            status="awaiting_confirmation",
            pending_action=task.pending_action,
            phase_message="等待人工确认",
        )

    def _mark_step_failed(
        self,
        db: Session,
        task: EvaluationTask,
        steps: list[dict],
        index: int,
        message: str,
        *,
        error_detail: dict | None = None,
    ) -> None:
        from app.utils.secret_redaction import redact_sensitive

        safe_message = redact_sensitive(message)
        step = steps[index]
        step["status"] = "failed"
        step["message"] = safe_message
        step["finished_at"] = datetime.now().isoformat()
        if error_detail:
            step["result"] = {
                "error_detail": {
                    key: redact_sensitive(value) if isinstance(value, str) else value
                    for key, value in error_detail.items()
                }
            }
        self._persist_task(db, task, steps)
        self._sync_history_run(
            db,
            task,
            status="failed",
            error_message=safe_message,
            error_step_key=step.get("key"),
        )


evaluation_workflow_service = EvaluationWorkflowService()
