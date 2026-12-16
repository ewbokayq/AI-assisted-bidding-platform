"""Bounded in-process evaluation worker pool with DB lease ownership."""

from __future__ import annotations

import logging
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.evaluation_task import EvaluationTask
from app.services.evaluation_history_service import (
    ACTIVE_HISTORY_STATUSES,
    evaluation_history_service,
)


logger = logging.getLogger(__name__)


class ResourceLimiter:
    def __init__(self) -> None:
        self._semaphores = {
            "llm": threading.Semaphore(max(1, int(settings.EVALUATION_RESOURCE_LIMIT_LLM or 1))),
            "embedding": threading.Semaphore(max(1, int(settings.EVALUATION_RESOURCE_LIMIT_EMBEDDING or 1))),
            "reranker": threading.Semaphore(max(1, int(settings.EVALUATION_RESOURCE_LIMIT_RERANKER or 1))),
            "parse": threading.Semaphore(max(1, int(settings.EVALUATION_RESOURCE_LIMIT_PARSE or 1))),
        }

    def acquire(self, name: str, blocking: bool = True, timeout: float | None = None) -> bool:
        sem = self._semaphores.get(name)
        if not sem:
            return True
        if timeout is None:
            return sem.acquire(blocking=blocking)
        return sem.acquire(blocking=blocking, timeout=timeout)

    def release(self, name: str) -> None:
        sem = self._semaphores.get(name)
        if sem:
            sem.release()


class EvaluationWorkerPool:
    def __init__(self) -> None:
        self.worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.resources = ResourceLimiter()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_lock = threading.Lock()
        self._active_run_ids: set[int] = set()
        self._cancel_lock = threading.Lock()
        self._cancelled_project_ids: set[int] = set()
        self._cancelled_run_ids: set[int] = set()
        self._started = False

    def request_cancel_project(self, project_id: int) -> dict:
        """Block new claims and ask in-flight runs for this project to stop.

        Does not kill other projects' workers. DB rows should also be marked
        cancelled by the caller; this tracks in-process ownership.
        """
        project_id = int(project_id)
        db = SessionLocal()
        run_ids: list[int] = []
        try:
            rows = (
                db.query(EvaluationHistoryRun)
                .filter(EvaluationHistoryRun.project_id == project_id)
                .all()
            )
            run_ids = [int(row.id) for row in rows]
        finally:
            db.close()

        with self._cancel_lock:
            self._cancelled_project_ids.add(project_id)
            self._cancelled_run_ids.update(run_ids)

        with self._active_lock:
            active_count = sum(1 for rid in run_ids if rid in self._active_run_ids)

        logger.info(
            "已请求取消项目评标 project_id=%s history_runs=%s active_in_pool=%s",
            project_id,
            len(run_ids),
            active_count,
        )
        return {
            "project_id": project_id,
            "run_ids": run_ids,
            "active_count": active_count,
        }

    def clear_project_cancel(self, project_id: int) -> None:
        project_id = int(project_id)
        with self._cancel_lock:
            self._cancelled_project_ids.discard(project_id)
            # Drop run ids that belonged to this project by reloading is expensive;
            # keep cancelled_run_ids but ignore once project_id cleared for claims.
            # Prune run ids that are no longer active.
            with self._active_lock:
                active = set(self._active_run_ids)
            self._cancelled_run_ids = {
                rid for rid in self._cancelled_run_ids if rid in active
            }

    def is_project_cancel_requested(self, project_id: int) -> bool:
        with self._cancel_lock:
            return int(project_id) in self._cancelled_project_ids

    def is_run_cancel_requested(self, history_run_id: int) -> bool:
        with self._cancel_lock:
            return int(history_run_id) in self._cancelled_run_ids

    def has_active_work_for_project(self, project_id: int) -> bool:
        project_id = int(project_id)
        with self._active_lock:
            active_ids = list(self._active_run_ids)
        if not active_ids:
            return False
        db = SessionLocal()
        try:
            row = (
                db.query(EvaluationHistoryRun.id)
                .filter(
                    EvaluationHistoryRun.project_id == project_id,
                    EvaluationHistoryRun.id.in_(active_ids),
                )
                .first()
            )
            return row is not None
        finally:
            db.close()

    @property
    def max_concurrent(self) -> int:
        return max(1, int(settings.EVALUATION_MAX_CONCURRENT_RUNS or 1))

    @property
    def lease_seconds(self) -> int:
        return max(30, int(settings.EVALUATION_WORKER_LEASE_SECONDS or 120))

    def start(self) -> None:
        if self._started:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"eval-worker-pool-{self.worker_id}",
            daemon=True,
        )
        self._thread.start()
        self._started = True
        logger.info(
            "评标 WorkerPool 已启动 worker_id=%s max_concurrent=%s",
            self.worker_id,
            self.max_concurrent,
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._started = False

    def mark_orphaned_runs_interrupted(self, db: Session) -> int:
        """On process start: mark previously running rows as interrupted for resume."""
        now = datetime.now()
        rows = (
            db.query(EvaluationHistoryRun)
            .filter(EvaluationHistoryRun.status.in_(["running", "queued"]))
            .all()
        )
        count = 0
        for run in rows:
            # Keep awaiting_confirmation as-is.
            if run.status == "queued" and not run.worker_id:
                continue
            run.status = "interrupted"
            run.phase_message = "服务重启导致任务中断，等待自动续跑"
            run.worker_id = None
            run.lease_expires_at = None
            run.error_message = run.error_message or "服务重启中断"
            count += 1
        if count:
            db.commit()
        return count

    def enqueue_existing(self, history_run_id: int) -> None:
        """Wake loop; run is already queued in DB."""
        logger.info("评标任务已入队 history_run_id=%s", history_run_id)

    def _loop(self) -> None:
        while not self._stop.wait(settings.EVALUATION_WORKER_POLL_SECONDS or 1.0):
            try:
                self._tick()
            except Exception:
                logger.exception("WorkerPool tick 失败")

    def _active_count(self) -> int:
        with self._active_lock:
            return len(self._active_run_ids)

    def _tick(self) -> None:
        if self._active_count() >= self.max_concurrent:
            self._heartbeat_active()
            return
        db = SessionLocal()
        try:
            self._requeue_expired_leases(db)
            claimed = self._claim_next(db)
            if not claimed:
                return
            history_run_id = claimed.id
            with self._active_lock:
                self._active_run_ids.add(history_run_id)
            thread = threading.Thread(
                target=self._execute_claimed,
                args=(history_run_id,),
                name=f"eval-run-{history_run_id}",
                daemon=True,
            )
            thread.start()
        finally:
            db.close()

    def _heartbeat_active(self) -> None:
        with self._active_lock:
            ids = list(self._active_run_ids)
        if not ids:
            return
        db = SessionLocal()
        try:
            now = datetime.now()
            lease = now + timedelta(seconds=self.lease_seconds)
            rows = (
                db.query(EvaluationHistoryRun)
                .filter(
                    EvaluationHistoryRun.id.in_(ids),
                    EvaluationHistoryRun.worker_id == self.worker_id,
                )
                .all()
            )
            for run in rows:
                run.last_heartbeat_at = now
                run.lease_expires_at = lease
            if rows:
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("刷新评标 lease 心跳失败")
        finally:
            db.close()

    def _requeue_expired_leases(self, db: Session) -> None:
        now = datetime.now()
        rows = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.status == "running",
                EvaluationHistoryRun.lease_expires_at.isnot(None),
                EvaluationHistoryRun.lease_expires_at < now,
            )
            .all()
        )
        changed = 0
        for run in rows:
            with self._active_lock:
                if run.id in self._active_run_ids and run.worker_id == self.worker_id:
                    continue
            run.status = "interrupted"
            run.phase_message = "执行租约过期，等待续跑"
            run.worker_id = None
            run.lease_expires_at = None
            changed += 1
        if changed:
            db.commit()
            logger.warning("已将 %s 个租约过期评标标记为 interrupted", changed)

    def _claim_next(self, db: Session) -> EvaluationHistoryRun | None:
        now = datetime.now()
        candidates = (
            db.query(EvaluationHistoryRun)
            .filter(EvaluationHistoryRun.status.in_(["queued", "interrupted"]))
            .order_by(EvaluationHistoryRun.id.asc())
            .limit(20)
            .all()
        )
        for run in candidates:
            if not run.selection_hash:
                continue
            if self.is_project_cancel_requested(run.project_id) or self.is_run_cancel_requested(
                run.id
            ):
                # Project is being deleted — do not reclaim.
                if (run.status or "") != "cancelled":
                    run.status = "cancelled"
                    run.phase_message = "项目删除，执行已取消"
                    run.worker_id = None
                    run.lease_expires_at = None
                    run.finished_at = run.finished_at or now
                    try:
                        db.commit()
                    except Exception:
                        db.rollback()
                continue
            # Same selection_hash serial: skip if another active run holds it.
            sibling_active = (
                db.query(EvaluationHistoryRun.id)
                .filter(
                    EvaluationHistoryRun.project_id == run.project_id,
                    EvaluationHistoryRun.selection_hash == run.selection_hash,
                    EvaluationHistoryRun.id != run.id,
                    EvaluationHistoryRun.status.in_(["running", "awaiting_confirmation"]),
                )
                .first()
            )
            if sibling_active:
                continue
            run.status = "running"
            run.worker_id = self.worker_id
            run.last_heartbeat_at = now
            run.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            run.started_at = run.started_at or now
            run.phase_message = run.phase_message or "正在执行"
            try:
                db.commit()
                db.refresh(run)
                return run
            except Exception:
                db.rollback()
                logger.exception("认领评标运行失败 history_run_id=%s", run.id)
                return None
        return None

    def _execute_claimed(self, history_run_id: int) -> None:
        db = SessionLocal()
        try:
            run = db.query(EvaluationHistoryRun).filter(EvaluationHistoryRun.id == history_run_id).first()
            if not run:
                return
            if self.is_project_cancel_requested(run.project_id) or self.is_run_cancel_requested(
                history_run_id
            ) or (run.status or "") == "cancelled":
                run.status = "cancelled"
                run.phase_message = "项目删除，执行已取消"
                run.worker_id = None
                run.lease_expires_at = None
                run.finished_at = run.finished_at or datetime.now()
                try:
                    db.commit()
                except Exception:
                    db.rollback()
                return
            task = None
            if run.source_evaluation_task_id:
                task = (
                    db.query(EvaluationTask)
                    .filter(EvaluationTask.id == run.source_evaluation_task_id)
                    .first()
                )
            if not task:
                run.status = "failed"
                run.error_message = "关联评标任务不存在"
                run.finished_at = datetime.now()
                db.commit()
                return

            from app.services.evaluation_workflow_service import evaluation_workflow_service

            # After claim, status is already "running". Infer resume from prior success steps.
            steps = evaluation_history_service._load_json(run.steps_json, [])
            has_progress = any(
                isinstance(step, dict) and step.get("status") == "success" for step in steps
            )
            from_step = None
            for step in steps:
                if isinstance(step, dict) and step.get("status") != "success":
                    from_step = step.get("key")
                    break

            tender_ids = evaluation_history_service._load_json(run.tender_file_ids_json, [])
            bid_ids = evaluation_history_service._load_json(run.bid_file_ids_json, [])
            model_selection = evaluation_history_service._load_json(
                run.frozen_model_selection_json or run.model_selection_json, {}
            )

            # Keep history_run_id on task context.
            context = evaluation_history_service._load_json(task.context_json, {})
            context["history_run_id"] = run.id
            context["run_instance_id"] = run.run_instance_id
            if model_selection:
                context["model_selection"] = model_selection
            task.context_json = __import__("json").dumps(context, ensure_ascii=False)
            task.status = "running"
            # Prefer history step snapshot when resuming so restart-failed markers don't force full redo.
            if has_progress and steps:
                task.steps_json = __import__("json").dumps(steps, ensure_ascii=False)
            db.commit()

            # Execute synchronously in this worker thread (run_workflow uses its own sessions).
            evaluation_workflow_service.run_claimed_history_run(
                project_id=run.project_id,
                history_run_id=run.id,
                tender_file_ids=tender_ids,
                bid_file_ids=bid_ids,
                from_step_key=from_step if has_progress else None,
                model_selection=model_selection or None,
                worker_id=self.worker_id,
            )
        except Exception as exc:
            logger.exception("执行评标运行失败 history_run_id=%s", history_run_id)
            try:
                run = db.query(EvaluationHistoryRun).filter(EvaluationHistoryRun.id == history_run_id).first()
                if run and run.status in ACTIVE_HISTORY_STATUSES:
                    run.status = "failed"
                    from app.utils.secret_redaction import redact_sensitive

                    safe_error = redact_sensitive(f"{type(exc).__name__}")
                    run.error_message = safe_error
                    run.phase_message = f"执行失败：{safe_error}"
                    run.finished_at = datetime.now()
                    run.worker_id = None
                    run.lease_expires_at = None
                    db.commit()
            except Exception:
                db.rollback()
        finally:
            with self._active_lock:
                self._active_run_ids.discard(history_run_id)
            db.close()


evaluation_worker_pool = EvaluationWorkerPool()
