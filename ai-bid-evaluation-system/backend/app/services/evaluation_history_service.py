"""Persist and query immutable completed evaluation history runs."""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, defer

from app.services.score_policy import public_result
from app.workflow.lifecycle import ACTIVE as ACTIVE_HISTORY_STATUSES, TERMINAL as TERMINAL_HISTORY_STATUSES
from app.workflow.lifecycle import evaluation_only
from app.models.ai_score_result import AIScoreResult
from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.evaluation_task import EvaluationTask
from app.models.uploaded_file import UploadedFile
from app.services.model_registry import get_model, normalize_display_name
from app.services.model_runtime import resolve_llm_model_id_from_selection
from app.services.model_selection_service import model_selection_service


logger = logging.getLogger(__name__)

BACKFILL_COOLDOWN = timedelta(minutes=15)
DATA_TOO_LONG_CODE = "data_too_long"


STEP_PHASE_LABELS = {
    "parse_files": "文件解析中",
    "recognize_outline": "大纲识别中",
    "confirm_outline_strategy": "等待大纲与切片策略确认",
    "generate_chunks": "文档切片中",
    "extract_score_rules": "评分规则提取中",
    "vector_index": "向量处理中",
    "reranker_search": "Reranker精排中",
    "ai_score": "AI评分中",
    "improvement_suggestions": "AI补强建议生成中",
    "generate_report": "报告生成中",
}


class EvaluationHistoryService:
    def create_at_accept(
        self,
        db: Session,
        task: EvaluationTask,
        *,
        run_instance_id: str,
        model_selection: dict | None = None,
        steps: list[dict] | None = None,
        status: str = "queued",
        summary: dict | None = None,
    ) -> EvaluationHistoryRun:
        """Create a history/run record as soon as the server accepts the job."""
        if not task or not task.selection_hash:
            raise ValueError("无法创建评标运行记录：任务或 selection_hash 缺失")
        run_instance_id = str(run_instance_id or "").strip()
        if not run_instance_id:
            raise ValueError("无法创建评标运行记录：缺少 run_instance_id")

        existing = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.project_id == task.project_id,
                EvaluationHistoryRun.run_instance_id == run_instance_id,
            )
            .order_by(EvaluationHistoryRun.id.desc())
            .first()
        )
        if existing:
            # Resume after confirmation / interrupt: re-queue the same run record.
            if status == "queued" and existing.status in {
                "awaiting_confirmation",
                "interrupted",
            }:
                existing.status = "queued"
                existing.phase_message = "等待继续执行"
                existing.worker_id = None
                existing.lease_expires_at = None
                existing.pending_action = None
                existing.error_message = None
                existing.error_step_key = None
                existing.finished_at = None
                steps_payload = steps if isinstance(steps, list) and steps else None
                if steps_payload is not None:
                    existing.steps_json = json.dumps(steps_payload, ensure_ascii=False)
                db.commit()
                db.refresh(existing)
            return existing

        tender_ids, bid_ids = self._read_file_ids(task)
        if not tender_ids or not bid_ids:
            raise ValueError("无法创建评标运行记录：文件组合不完整")

        tender_names = self._file_names(db, tender_ids)
        bid_names = self._file_names(db, bid_ids)
        model_selection = model_selection if isinstance(model_selection, dict) else {}
        step_list = steps if isinstance(steps, list) and steps else self._default_pending_steps()
        now = datetime.now()
        from app.services.evaluation_artifact_store import evaluation_artifact_store

        display_no = self._next_display_no(db, task.project_id)
        artifact_rel = evaluation_artifact_store.relative_run_root(task.project_id, run_instance_id)
        evaluation_artifact_store.ensure_run_root(task.project_id, run_instance_id)

        context_snapshot = {
            "run_instance_id": run_instance_id,
            "model_selection": model_selection,
            "accepted_at": now.isoformat(),
            "parent_history_run_id": self._load_json(task.context_json, {}).get("parent_history_run_id"),
        }
        run = EvaluationHistoryRun(
            project_id=task.project_id,
            source_evaluation_task_id=task.id,
            run_instance_id=run_instance_id,
            selection_hash=task.selection_hash,
            display_no=display_no,
            status=status,
            started_at=now if status in {"running", "queued"} else None,
            finished_at=None,
            current_step_key=None,
            current_step_name=None,
            phase_message="等待执行" if status == "queued" else "正在执行",
            step_progress_json=json.dumps({}, ensure_ascii=False),
            artifact_root_relpath=artifact_rel,
            frozen_model_selection_json=json.dumps(model_selection, ensure_ascii=False),
            tender_file_ids_json=json.dumps(tender_ids, ensure_ascii=False),
            bid_file_ids_json=json.dumps(bid_ids, ensure_ascii=False),
            tender_filenames_json=json.dumps(tender_names, ensure_ascii=False),
            bid_filenames_json=json.dumps(bid_names, ensure_ascii=False),
            model_selection_json=json.dumps(model_selection, ensure_ascii=False),
            steps_json=json.dumps(step_list, ensure_ascii=False),
            progress_percent=0,
            context_snapshot_json=json.dumps(context_snapshot, ensure_ascii=False),
            aspect_scores_json="[]",
            results_snapshot_json=None,
            summary_json=json.dumps(summary or {}, ensure_ascii=False),
        )
        db.add(run)
        db.flush()
        evaluation_artifact_store.inherit_upstream(db, run, context_snapshot["parent_history_run_id"], step_list)

        context = self._load_json(task.context_json, {})
        context["history_run_id"] = run.id
        context["run_instance_id"] = run_instance_id
        if not context.get("run_started_at"):
            context["run_started_at"] = now.isoformat()
        task.context_json = json.dumps(context, ensure_ascii=False)
        db.commit()
        db.refresh(run)
        logger.info(
            "已在接受任务时创建评标运行记录 history_run_id=%s run_instance_id=%s task_id=%s status=%s",
            run.id,
            run_instance_id,
            task.id,
            status,
        )
        return run

    def sync_run_from_task(
        self,
        db: Session,
        task: EvaluationTask,
        *,
        history_run_id: int | None = None,
        status: str | None = None,
        phase_message: str | None = None,
        step_progress: dict | None = None,
        error_message: str | None = None,
        error_step_key: str | None = None,
        pending_action: str | None = None,
    ) -> EvaluationHistoryRun | None:
        """Push live task steps/progress into the early-created history run."""
        context = self._load_json(task.context_json, {})
        run_id = history_run_id or context.get("history_run_id")
        try:
            run_id = int(run_id) if run_id not in (None, "") else None
        except (TypeError, ValueError):
            run_id = None
        if not run_id:
            return None
        run = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.id == run_id,
                EvaluationHistoryRun.project_id == task.project_id,
            )
            .first()
        )
        if not run:
            return None

        steps = self._load_json(getattr(task, "steps_json", None), [])
        run.steps_json = json.dumps(steps, ensure_ascii=False)
        run.progress_percent = self._progress_from_steps(steps)
        current_key = getattr(task, "current_step", None)
        if current_key:
            step_name = None
            for step in steps:
                if step.get("key") == current_key:
                    step_name = step.get("name")
                    break
            run.current_step_key = current_key
            run.current_step_name = step_name or STEP_PHASE_LABELS.get(current_key, current_key)
            run.phase_message = phase_message or STEP_PHASE_LABELS.get(current_key, run.current_step_name)
        elif phase_message:
            run.phase_message = phase_message

        task_pending = getattr(task, "pending_action", None)
        if pending_action is not None:
            run.pending_action = pending_action
        elif task_pending:
            run.pending_action = task_pending

        task_status = getattr(task, "status", None)
        if status:
            run.status = status
        elif task_status == "awaiting_confirmation":
            run.status = "awaiting_confirmation"
            run.phase_message = phase_message or "等待人工确认"
        elif task_status == "completed":
            improvement = self._find_step(steps, "improvement_suggestions") or {}
            result = improvement.get("result") if isinstance(improvement.get("result"), dict) else {}
            scoring = self._find_step(steps, "ai_score") or {}
            if (scoring.get("result") or {}).get("partial_failure"):
                run.status = "partial_failed"
                run.phase_message = "部分评分失败，请人工复核"
            elif result.get("partial_failure"):
                run.status = "partial_failed"
                run.phase_message = "评标已完成 · 部分建议失败"
            else:
                run.status = "completed"
                run.phase_message = "已完成评标"
            run.finished_at = run.finished_at or datetime.now()
            run.current_step_key = None
            run.worker_id = None
            run.lease_expires_at = None
        elif task_status == "failed":
            run.status = "failed"
            run.error_message = error_message or getattr(task, "error_message", None)
            run.error_step_key = error_step_key or current_key
            run.phase_message = f"执行失败：{run.error_message or '未知错误'}"
            run.finished_at = run.finished_at or datetime.now()
            run.worker_id = None
            run.lease_expires_at = None
        elif task_status == "cancelled":
            run.status = "cancelled"
            run.phase_message = "已取消"
            run.finished_at = run.finished_at or datetime.now()
            run.worker_id = None
            run.lease_expires_at = None
        elif task_status == "running":
            run.status = "running"
            if not run.started_at:
                run.started_at = datetime.now()

        if run.status in TERMINAL_HISTORY_STATUSES or run.status == "awaiting_confirmation":
            run.worker_id = run.lease_expires_at = None
            if run.status in TERMINAL_HISTORY_STATUSES:
                run.finished_at = run.finished_at or datetime.now()
        if error_message:
            run.error_message = error_message
        if error_step_key:
            run.error_step_key = error_step_key

        snapshot_context = self._load_json(run.context_snapshot_json, {})
        if not isinstance(snapshot_context, dict):
            snapshot_context = {}
        for key in (
            "ai_score_progress",
            "improvement_progress",
            "excel_name",
            "word_name",
            "excel_path",
            "word_path",
            "run_instance_id",
        ):
            if key not in context:
                continue
            value = context.get(key)
            if key in ("improvement_progress", "ai_score_progress"):
                # Do not clobber a populated snapshot with empty/None from a stale task context.
                if isinstance(value, dict) and value:
                    snapshot_context[key] = value
                continue
            snapshot_context[key] = value
        if isinstance(step_progress, dict) and step_progress:
            # Merge per-step progress so AI scoring updates do not wipe improvement
            # progress (and vice versa) when both keys live in the same JSON blob.
            existing_progress = self._load_json(getattr(run, "step_progress_json", None), {})
            if not isinstance(existing_progress, dict):
                existing_progress = {}
            existing_progress.update(step_progress)
            run.step_progress_json = json.dumps(existing_progress, ensure_ascii=False)
            if isinstance(step_progress.get("improvement_suggestions"), dict):
                snapshot_context["improvement_progress"] = step_progress["improvement_suggestions"]
            if isinstance(step_progress.get("ai_score"), dict):
                snapshot_context["ai_score_progress"] = step_progress["ai_score"]
        run.context_snapshot_json = json.dumps(snapshot_context, ensure_ascii=False)
        try:
            db.commit()
            db.refresh(run)
        except Exception:
            db.rollback()
            logger.exception("同步评标运行进度失败 history_run_id=%s task_id=%s", run_id, task.id)
            return None
        return run

    @staticmethod
    def _default_pending_steps() -> list[dict]:
        from app.services.evaluation_workflow_service import WORKFLOW_STEPS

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

    def create_from_completed_task(self, db: Session, task: EvaluationTask) -> EvaluationHistoryRun | None:
        """Create immutable history snapshot for a finished (or report-ready) evaluation.

        Also allowed while task.status == "running" so post-scoring enhancement
        steps (e.g. improvement suggestions) can bind to a stable history_run_id
        before the overall workflow marks completed. Idempotent by run_instance_id.
        """
        if not task or task.status not in {"completed", "running"}:
            return None
        if not task.selection_hash:
            return None

        # Require real AI score rows for this selection.
        score_count = (
            db.query(func.count(AIScoreResult.id))
            .filter(AIScoreResult.selection_hash == task.selection_hash)
            .scalar()
            or 0
        )
        if score_count <= 0:
            logger.info(
                "跳过历史快照：无 AI 评分结果 task_id=%s selection_hash=%s",
                task.id,
                task.selection_hash,
            )
            return None

        tender_ids, bid_ids = self._read_file_ids(task)
        if not tender_ids or not bid_ids:
            return None

        context = self._load_json(task.context_json, {})
        run_instance_id = str(context.get("run_instance_id") or "").strip() or None
        if not run_instance_id:
            # Legacy completed tasks may lack an execution id; mint one so future
            # re-runs of the same task row can still create independent snapshots.
            run_instance_id = str(uuid.uuid4())
            context["run_instance_id"] = run_instance_id
            if not context.get("run_started_at"):
                context["run_started_at"] = datetime.now().isoformat()
            task.context_json = json.dumps(context, ensure_ascii=False)

        # Idempotent by execution identity — NOT by source_evaluation_task_id.
        # Same file combo reuses one evaluation_tasks row across GLM/Qwen re-runs.
        existing_for_run = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.project_id == task.project_id,
                EvaluationHistoryRun.run_instance_id == run_instance_id,
            )
            .order_by(EvaluationHistoryRun.id.desc())
            .first()
        )
        if existing_for_run and existing_for_run.results_snapshot_json:
            self.sync_run_from_task(db, task, history_run_id=existing_for_run.id)
            return existing_for_run

        finished_at = task.update_time or datetime.now()
        snapshot_token = finished_at.isoformat()
        # Idempotent for the same completion event (e.g. duplicate hook).
        if context.get("history_snapshot_at") == snapshot_token and context.get("history_run_id"):
            existing = (
                db.query(EvaluationHistoryRun)
                .filter(
                    EvaluationHistoryRun.id == int(context["history_run_id"]),
                    EvaluationHistoryRun.project_id == task.project_id,
                )
                .first()
            )
            if existing:
                if not existing.run_instance_id:
                    existing.run_instance_id = run_instance_id
                    try:
                        db.commit()
                        db.refresh(existing)
                    except Exception:
                        db.rollback()
                return existing

        tender_names = self._file_names(db, tender_ids)
        bid_names = self._file_names(db, bid_ids)
        model_selection = context.get("model_selection") if isinstance(context.get("model_selection"), dict) else {}
        steps = self._load_json(task.steps_json, [])
        progress_percent = self._progress_from_steps(steps)

        results_snapshot = None
        try:
            from app.services.review_workbench_service import review_workbench_service

            results_snapshot = review_workbench_service.get_project_workbench(
                db,
                task.project_id,
                tender_file_ids=tender_ids,
                bid_file_ids=bid_ids,
                light=False,
                # Allow snapshot while workflow is still running the post-score
                # improvement step (AI scores + report already exist).
                allow_incomplete_task=True,
            )
        except Exception:
            logger.exception("生成历史结果快照失败 task_id=%s", task.id)
            results_snapshot = None

        if not results_snapshot or results_snapshot.get("status") != "completed":
            logger.info(
                "跳过历史快照：结果预览不可用 task_id=%s status=%s",
                task.id,
                (results_snapshot or {}).get("status"),
            )
            return None

        aspect_scores = self._build_aspect_scores(
            db,
            tender_ids=tender_ids,
            tender_names=tender_names,
            score_tree=results_snapshot.get("score_tree") or [],
        )
        results_json = json.dumps(results_snapshot, ensure_ascii=False)
        steps_json = json.dumps(steps, ensure_ascii=False)
        step_artifacts = self._build_step_artifacts(db, task, steps=steps)
        # Keep improvement_progress if already present (mid-run snapshot rewrite
        # must not drop final/partial补强进度; report attach also relies on this).
        existing_ctx = {}
        if existing_for_run and existing_for_run.context_snapshot_json:
            existing_ctx = self._load_json(existing_for_run.context_snapshot_json, {}) or {}
        improvement_progress = context.get("improvement_progress")
        if not isinstance(improvement_progress, dict) or not improvement_progress:
            improvement_progress = existing_ctx.get("improvement_progress")
        context_snapshot_json = json.dumps(
            {
                "ai_score_progress": context.get("ai_score_progress"),
                "improvement_progress": improvement_progress
                if isinstance(improvement_progress, dict)
                else None,
                "model_selection": model_selection,
                "excel_name": context.get("excel_name"),
                "word_name": context.get("word_name"),
                "run_instance_id": run_instance_id,
                "step_artifacts": step_artifacts,
                "chunk_versions": context.get("chunk_versions"),
                "parent_history_run_id": context.get("parent_history_run_id"),
            },
            ensure_ascii=False,
        )
        logger.info(
            "准备写入历史快照 task_id=%s run_instance_id=%s results_snapshot_chars=%s "
            "steps_chars=%s context_chars=%s",
            task.id,
            run_instance_id,
            len(results_json),
            len(steps_json),
            len(context_snapshot_json),
        )

        try:
            if existing_for_run:
                run = existing_for_run
                run.source_evaluation_task_id = task.id
                run.selection_hash = task.selection_hash
                run.model_selection_json = json.dumps(model_selection, ensure_ascii=False)
                run.steps_json = steps_json
                run.progress_percent = progress_percent
                run.context_snapshot_json = context_snapshot_json
                run.aspect_scores_json = json.dumps(aspect_scores, ensure_ascii=False)
                run.results_snapshot_json = results_json
                run.summary_json = json.dumps(results_snapshot.get("summary") or {}, ensure_ascii=False)
                # Keep status running until workflow finishes; only stamp scores.
                if run.status in {None, "", "queued"}:
                    run.status = "running"
            else:
                display_no = self._next_display_no(db, task.project_id)
                run = EvaluationHistoryRun(
                    project_id=task.project_id,
                    source_evaluation_task_id=task.id,
                    run_instance_id=run_instance_id,
                    selection_hash=task.selection_hash,
                    display_no=display_no,
                    status="completed" if task.status == "completed" else "running",
                    started_at=finished_at,
                    finished_at=finished_at if task.status == "completed" else None,
                    tender_file_ids_json=json.dumps(tender_ids, ensure_ascii=False),
                    bid_file_ids_json=json.dumps(bid_ids, ensure_ascii=False),
                    tender_filenames_json=json.dumps(tender_names, ensure_ascii=False),
                    bid_filenames_json=json.dumps(bid_names, ensure_ascii=False),
                    model_selection_json=json.dumps(model_selection, ensure_ascii=False),
                    steps_json=steps_json,
                    progress_percent=progress_percent,
                    context_snapshot_json=context_snapshot_json,
                    aspect_scores_json=json.dumps(aspect_scores, ensure_ascii=False),
                    results_snapshot_json=results_json,
                    summary_json=json.dumps(results_snapshot.get("summary") or {}, ensure_ascii=False),
                )
                db.add(run)
            db.flush()
            context["history_run_id"] = run.id
            context["history_snapshot_at"] = snapshot_token
            context["run_instance_id"] = run_instance_id
            context.pop("history_backfill_failed", None)
            context.pop("history_backfill_error", None)
            context.pop("history_backfill_error_code", None)
            context.pop("history_backfill_attempted_at", None)
            task.context_json = json.dumps(context, ensure_ascii=False)
            db.commit()
            db.refresh(run)
        except IntegrityError as exc:
            db.rollback()
            # Concurrent duplicate completion for the same run_instance_id.
            existing = (
                db.query(EvaluationHistoryRun)
                .filter(
                    EvaluationHistoryRun.project_id == task.project_id,
                    EvaluationHistoryRun.run_instance_id == run_instance_id,
                )
                .order_by(EvaluationHistoryRun.id.desc())
                .first()
            )
            if existing:
                logger.info(
                    "历史快照幂等命中（并发） history_run_id=%s run_instance_id=%s task_id=%s",
                    existing.id,
                    run_instance_id,
                    task.id,
                )
                return existing
            error_code = self._classify_persist_error(exc)
            logger.exception(
                "保存历史评标快照失败（唯一约束） task_id=%s run_instance_id=%s error_code=%s",
                task.id,
                run_instance_id,
                error_code,
            )
            self._mark_backfill_failure(db, task.id, exc, error_code=error_code)
            return None
        except Exception as exc:
            db.rollback()
            error_code = self._classify_persist_error(exc)
            logger.exception(
                "保存历史评标快照失败 task_id=%s project_id=%s run_instance_id=%s "
                "error_code=%s results_chars=%s",
                task.id,
                task.project_id,
                run_instance_id,
                error_code,
                len(results_json),
            )
            self._mark_backfill_failure(db, task.id, exc, error_code=error_code)
            return None

        logger.info(
            "已创建历史评标快照 history_run_id=%s display_no=%s project_id=%s task_id=%s "
            "run_instance_id=%s llm=%s results_chars=%s",
            run.id,
            run.display_no,
            run.project_id,
            task.id,
            run_instance_id,
            resolve_llm_model_id_from_selection(model_selection),
            len(results_json),
        )
        return run

    def attach_reports_to_history_run(
        self,
        db: Session,
        task: EvaluationTask,
        *,
        history_run_id: int | None = None,
    ) -> EvaluationHistoryRun | None:
        """Attach report metadata to an already-created history run.

        Used when the score snapshot is created before generate_report so that
        improvement suggestions can bind to history_run_id early. Only patches
        report fields / steps / progress — never rewrites AI scores or evidence.
        """
        if not task:
            return None
        context = self._load_json(task.context_json, {})
        run_id = history_run_id or context.get("history_run_id")
        try:
            run_id = int(run_id) if run_id not in (None, "") else None
        except (TypeError, ValueError):
            run_id = None
        if not run_id:
            return None

        run = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.id == run_id,
                EvaluationHistoryRun.project_id == task.project_id,
            )
            .first()
        )
        if not run:
            return None

        reports = {
            "excel_name": context.get("excel_name"),
            "word_name": context.get("word_name"),
            "excel_path": context.get("excel_path"),
            "word_path": context.get("word_path"),
        }
        if not reports.get("excel_name") and not reports.get("word_name"):
            return run

        snapshot_context = self._load_json(run.context_snapshot_json, {})
        if not isinstance(snapshot_context, dict):
            snapshot_context = {}
        # Preserve existing step_artifacts; only patch report / progress fields.
        # Never overwrite a real improvement_progress dict with None/{} — that was
        # wiping the final补强进度 after report generation (UI then showed 0%).
        incoming_progress = context.get("improvement_progress")
        if not isinstance(incoming_progress, dict) or not incoming_progress:
            task_steps = self._load_json(getattr(task, "steps_json", None), [])
            for step in task_steps if isinstance(task_steps, list) else []:
                if step.get("key") != "improvement_suggestions":
                    continue
                step_result = step.get("result") if isinstance(step.get("result"), dict) else {}
                candidate = step_result.get("improvement_progress")
                if isinstance(candidate, dict) and candidate:
                    incoming_progress = candidate
                break
        patch = {
            "excel_name": reports.get("excel_name"),
            "word_name": reports.get("word_name"),
            "excel_path": reports.get("excel_path"),
            "word_path": reports.get("word_path"),
            "run_instance_id": context.get("run_instance_id")
            or snapshot_context.get("run_instance_id"),
        }
        if isinstance(incoming_progress, dict) and incoming_progress:
            patch["improvement_progress"] = incoming_progress
        snapshot_context.update(patch)
        if "step_artifacts" not in snapshot_context:
            snapshot_context["step_artifacts"] = self._build_step_artifacts(
                db, task, steps=self._load_json(task.steps_json, [])
            )
        run.context_snapshot_json = json.dumps(snapshot_context, ensure_ascii=False)

        snapshot = self._load_json(run.results_snapshot_json, {})
        if isinstance(snapshot, dict) and snapshot:
            snapshot = dict(snapshot)
            snapshot["reports"] = {
                "excel_name": reports.get("excel_name"),
                "word_name": reports.get("word_name"),
                "excel_path": reports.get("excel_path"),
                "word_path": reports.get("word_path"),
            }
            run.results_snapshot_json = json.dumps(snapshot, ensure_ascii=False)

        steps = self._load_json(task.steps_json, [])
        if isinstance(steps, list) and steps:
            run.steps_json = json.dumps(steps, ensure_ascii=False)
            run.progress_percent = self._progress_from_steps(steps)

        try:
            db.commit()
            db.refresh(run)
        except Exception:
            db.rollback()
            logger.exception(
                "回写历史报告信息失败 history_run_id=%s task_id=%s",
                run_id,
                getattr(task, "id", None),
            )
            return None

        logger.info(
            "已回写历史报告信息 history_run_id=%s task_id=%s excel=%s word=%s",
            run.id,
            task.id,
            reports.get("excel_name"),
            reports.get("word_name"),
        )
        return run

    @staticmethod
    def _summaries(db: Session, project_id: int):
        return db.query(EvaluationHistoryRun).options(
            defer(EvaluationHistoryRun.results_snapshot_json),
            defer(EvaluationHistoryRun.context_snapshot_json),
            defer(EvaluationHistoryRun.steps_json),
            defer(EvaluationHistoryRun.frozen_model_selection_json),
        ).filter(
            EvaluationHistoryRun.project_id == project_id,
            evaluation_only(EvaluationHistoryRun.selection_hash),
        )

    def list_project_history(self, db: Session, project_id: int) -> list[dict]:
        rows = (
            self._summaries(db, project_id)
            .order_by(EvaluationHistoryRun.finished_at.desc(), EvaluationHistoryRun.id.desc())
            .all()
        )
        groups = self.build_history_groups(rows)
        flat: list[dict] = []
        for group in groups:
            flat.extend(group.get("runs") or [])
        return flat

    def list_project_history_grouped(
        self,
        db: Session,
        project_id: int,
        *,
        latest_per_model_config: bool = True,
    ) -> dict[str, Any]:
        rows = (
            self._summaries(db, project_id)
            .order_by(
                EvaluationHistoryRun.id.desc(),
            )
            .all()
        )
        groups = self.build_history_groups(
            rows, latest_per_model_config=latest_per_model_config
        )
        flat: list[dict] = []
        for group in groups:
            flat.extend(group.get("runs") or [])
        return {
            "items": flat,
            "groups": groups,
            "total": len(flat),
            "group_total": len(groups),
        }

    def build_history_groups(
        self,
        rows: list[EvaluationHistoryRun],
        *,
        latest_per_model_config: bool = True,
    ) -> list[dict[str, Any]]:
        """Group runs by file-ID set; assign stable file_combo_no by first appearance.

        When latest_per_model_config=True (default for UI/list APIs), each unique
        effective model fingerprint keeps only the newest completed run. All rows
        remain in DB; this is display/query filtering only.
        """
        if not rows:
            return []

        buckets: dict[str, list[EvaluationHistoryRun]] = {}
        for row in rows:
            key = self._file_combo_key(row)
            buckets.setdefault(key, []).append(row)

        # Stable combo numbering: earliest history id within each combo.
        ordered_keys = sorted(
            buckets.keys(),
            key=lambda key: min(int(item.id or 0) for item in buckets[key]),
        )
        combo_no_by_key = {key: index + 1 for index, key in enumerate(ordered_keys)}

        groups: list[dict[str, Any]] = []
        for key in ordered_keys:
            combo_rows = buckets[key]
            chronological = sorted(
                combo_rows,
                key=lambda item: (
                    getattr(item, "started_at", None)
                    or getattr(item, "finished_at", None)
                    or datetime.min,
                    int(item.id or 0),
                ),
            )
            run_seq_by_id = {row.id: index + 1 for index, row in enumerate(chronological)}
            execution_count = len(combo_rows)

            # Newest-first: prefer higher id so in-progress (finished_at=None) stays on top.
            newest_first = sorted(
                combo_rows,
                key=lambda item: (
                    getattr(item, "finished_at", None)
                    or getattr(item, "started_at", None)
                    or datetime.min,
                    int(item.id or 0),
                ),
                reverse=True,
            )
            latest_rows = self._latest_rows_per_model_config(newest_first)
            latest_ids = {row.id for row in latest_rows}
            display_rows = latest_rows if latest_per_model_config else newest_first
            fingerprints = {
                row.id: model_selection_service.model_config_fingerprint(self._load_json(row.model_selection_json, {}))
                for row in newest_first
            }
            counts = Counter(fingerprints.values())
            file_combo_no = combo_no_by_key[key]
            runs = []
            for row in display_rows:
                fingerprint = fingerprints[row.id]
                summary = self.serialize_summary(
                    row,
                    file_combo_no=file_combo_no,
                    run_seq=run_seq_by_id.get(row.id),
                    run_total=execution_count,
                )
                summary["model_fingerprint"] = fingerprint
                summary["same_config_execution_count"] = counts[fingerprint]
                summary["is_latest_for_model_config"] = row.id in latest_ids
                # Do not expose older peers in the UI list (latest-only rule).
                summary["same_config_runs"] = []
                runs.append(summary)

            sample = chronological[0]
            latest = newest_first[0]
            tender_filenames = self._load_json(sample.tender_filenames_json, [])
            bid_filenames = self._load_json(sample.bid_filenames_json, [])
            groups.append(
                {
                    "file_combo_key": key,
                    "file_combo_no": file_combo_no,
                    "title": f"历史评标组合 #{file_combo_no:03d}",
                    "selection_hash": sample.selection_hash,
                    "tender_file_ids": self._load_json(sample.tender_file_ids_json, []),
                    "bid_file_ids": self._load_json(sample.bid_file_ids_json, []),
                    "tender_filenames": tender_filenames,
                    "bid_filenames": bid_filenames,
                    "tender_file_count": len(tender_filenames),
                    "bid_file_count": len(bid_filenames),
                    "run_count": len(runs),
                    "model_config_count": len(counts),
                    "execution_count": execution_count,
                    "latest_finished_at": latest.finished_at.isoformat() if latest.finished_at else None,
                    "llm_labels": self._unique_llm_labels(runs),
                    "runs": runs,
                }
            )

        # List combos by latest activity, without renumbering file_combo_no.
        groups.sort(
            key=lambda item: (item.get("latest_finished_at") or "", item.get("file_combo_no") or 0),
            reverse=True,
        )
        return groups

    def _latest_rows_per_model_config(
        self,
        newest_first_rows: list[EvaluationHistoryRun],
    ) -> list[EvaluationHistoryRun]:
        """Keep one row per effective model fingerprint.

        Preference:
        1) newest active run (queued/running/awaiting/interrupted)
        2) otherwise the newest row by id

        This ensures a failed/re-run latest record is shown instead of an older
        successful sibling, and in-flight re-evals replace prior completed cards.
        """
        buckets: dict[str, list[EvaluationHistoryRun]] = {}
        for row in newest_first_rows:
            fingerprint = model_selection_service.model_config_fingerprint(
                self._load_json(row.model_selection_json, {})
            )
            buckets.setdefault(fingerprint or f"row:{row.id}", []).append(row)

        latest_rows: list[EvaluationHistoryRun] = []
        for rows in buckets.values():
            active = [
                row for row in rows if (row.status or "") in ACTIVE_HISTORY_STATUSES
            ]
            if active:
                pick = max(active, key=lambda row: int(row.id or 0))
            else:
                pick = max(rows, key=lambda row: int(row.id or 0))
            latest_rows.append(pick)
        latest_rows.sort(key=lambda row: int(row.id or 0), reverse=True)
        return latest_rows

    @staticmethod
    def _model_configs_match(
        requested: dict[str, Any] | None,
        bound: dict[str, Any] | None,
    ) -> bool:
        """Match model configs for history rematch.

        If the requester provides a full llm/parse/embedding/reranker combo,
        require exact fingerprint equality. Otherwise fall back to comparing
        only the categories explicitly present (legacy/partial queries).
        """
        requested_map = model_selection_service.effective_model_map(requested)
        if all(requested_map.get(category) for category in (
            "llm",
            "document_parse",
            "embedding",
            "reranker",
        )):
            return model_selection_service.fingerprints_equal(requested, bound)
        return model_selection_service.draft_matches_bound(requested, bound)

    def _file_combo_key(self, row: EvaluationHistoryRun) -> str:
        # Group by file-ID sets (order-insensitive), not by display order or model.
        # selection_hash is derived from the same sets; prefer explicit IDs so
        # legacy rows without hash still merge correctly with hashed peers.
        tender = sorted({int(x) for x in self._load_json(row.tender_file_ids_json, [])})
        bid = sorted({int(x) for x in self._load_json(row.bid_file_ids_json, [])})
        if tender or bid:
            return f"files:{','.join(map(str, tender))}|{','.join(map(str, bid))}"
        if row.selection_hash:
            return f"hash:{row.selection_hash}"
        return f"row:{row.id}"

    @staticmethod
    def _unique_llm_labels(runs: list[dict[str, Any]]) -> list[str]:
        labels: list[str] = []
        for run in runs:
            label = normalize_display_name((run.get("models") or {}).get("llm") or "")
            if label and label not in labels:
                labels.append(label)
        return labels

    def match_file_combo(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int] | None,
        bid_file_ids: list[int] | None,
        *,
        requested_model_selection: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Match completed history by exact file-ID set (order-insensitive) within a project."""
        tender_set = {int(item) for item in (tender_file_ids or [])}
        bid_set = {int(item) for item in (bid_file_ids or [])}
        empty = {
            "matched": False,
            "match_count": 0,
            "execution_count": 0,
            "model_config_count": 0,
            "items": [],
            "groups": [],
            "file_combo_no": None,
            "llm_summaries": [],
            "same_model_config": False,
            "different_model_config": False,
            "same_config_count": 0,
            "different_config_count": 0,
            "latest_same_config_history_run_id": None,
            "requested_models": model_selection_service.summarize_models(requested_model_selection),
            "requested_model_fingerprint": model_selection_service.model_config_fingerprint(
                requested_model_selection
            ),
            "historical_llm_labels": [],
            "hint": "",
        }
        if not tender_set or not bid_set:
            return empty

        # Include running / failed / completed — auto-match must bind the latest
        # execution for the files+model combo, not only old completed successes.
        rows = (
            self._summaries(db, project_id)
            .order_by(EvaluationHistoryRun.id.desc())
            .all()
        )
        matched_rows: list[EvaluationHistoryRun] = []
        for row in rows:
            row_tender = {int(item) for item in self._load_json(row.tender_file_ids_json, [])}
            row_bid = {int(item) for item in self._load_json(row.bid_file_ids_json, [])}
            if row_tender != tender_set or row_bid != bid_set:
                continue
            matched_rows.append(row)

        if not matched_rows:
            return empty

        # Stats from ALL executions; display groups keep latest per model config.
        all_summaries = [
            self.serialize_summary(row)
            for row in matched_rows
        ]
        for summary in all_summaries:
            summary["model_fingerprint"] = model_selection_service.model_config_fingerprint(
                summary.get("model_selection")
            )

        matched_groups = self.build_history_groups(matched_rows, latest_per_model_config=True)
        matched_items: list[dict[str, Any]] = []
        for group in matched_groups:
            matched_items.extend(group.get("runs") or [])

        requested_fp = model_selection_service.model_config_fingerprint(requested_model_selection)
        same_items = [
            item
            for item in matched_items
            if self._model_configs_match(requested_model_selection, item.get("model_selection"))
        ]
        # Prefer higher history_run_id so a newer failed/running record wins.
        same_items.sort(key=lambda item: int(item.get("history_run_id") or 0), reverse=True)
        different_items = [
            item
            for item in matched_items
            if not self._model_configs_match(requested_model_selection, item.get("model_selection"))
        ]

        llm_counter: dict[str, dict[str, Any]] = {}
        historical_llm_labels: list[str] = []
        # Count real executions (not deduped display rows).
        for item in sorted(
            all_summaries,
            key=lambda row: (row.get("finished_at") or "", int(row.get("history_run_id") or 0)),
            reverse=True,
        ):
            llm_label = normalize_display_name((item.get("models") or {}).get("llm") or "未知模型")
            llm_id = (item.get("models") or {}).get("llm_model_id") or llm_label
            bucket = llm_counter.setdefault(
                str(llm_id),
                {
                    "llm_model_id": llm_id,
                    "llm_label": llm_label,
                    "count": 0,
                    "latest_display_no": None,
                    "latest_run_seq": None,
                    "latest_history_run_id": None,
                },
            )
            bucket["count"] += 1
            if bucket["latest_history_run_id"] is None:
                bucket["latest_display_no"] = item.get("display_no")
                bucket["latest_run_seq"] = item.get("run_seq")
                bucket["latest_history_run_id"] = item.get("history_run_id")
            if llm_label not in historical_llm_labels:
                historical_llm_labels.append(llm_label)

        file_combo_no = matched_groups[0].get("file_combo_no") if matched_groups else None
        execution_count = len(matched_rows)
        model_config_count = len(matched_items)
        latest_same = same_items[0] if same_items else None
        return {
            "matched": True,
            "match_count": execution_count,
            "execution_count": execution_count,
            "model_config_count": model_config_count,
            "items": matched_items,
            "groups": matched_groups,
            "file_combo_no": file_combo_no,
            "llm_summaries": list(llm_counter.values()),
            "same_model_config": bool(same_items),
            "different_model_config": bool(different_items),
            "same_config_count": sum(
                1
                for item in all_summaries
                if self._model_configs_match(
                    requested_model_selection,
                    item.get("model_selection"),
                )
            ),
            "different_config_count": len(different_items),
            "latest_same_config_history_run_id": (
                latest_same.get("history_run_id") if latest_same else None
            ),
            "requested_models": model_selection_service.summarize_models(requested_model_selection),
            "requested_model_fingerprint": requested_fp,
            "historical_llm_labels": historical_llm_labels,
            "hint": self._build_match_hint(
                match_count=execution_count,
                file_combo_no=file_combo_no,
                llm_summaries=list(llm_counter.values()),
            ),
        }

    @staticmethod
    def _build_match_hint(
        *,
        match_count: int,
        file_combo_no: int | None,
        llm_summaries: list[dict[str, Any]],
    ) -> str:
        combo = f"#{int(file_combo_no):03d}" if file_combo_no else ""
        prefix = f"该文件组合{combo}已有{match_count}次历史评标" if combo else f"该文件组合已有{match_count}次历史评标"
        if not llm_summaries:
            return f"{prefix}。"
        parts = []
        for item in llm_summaries:
            label = item.get("llm_label") or "未知模型"
            count = int(item.get("count") or 0)
            if count > 1:
                parts.append(f"{label}（{count}次）")
            else:
                parts.append(str(label))
        if len(parts) == 1:
            return f"{prefix}，使用{parts[0]}。"
        return f"{prefix}，分别使用{'、'.join(parts)}。"

    def get_run(self, db: Session, project_id: int, history_run_id: int) -> EvaluationHistoryRun | None:
        return (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.id == history_run_id,
                EvaluationHistoryRun.project_id == project_id,
                evaluation_only(EvaluationHistoryRun.selection_hash),
            )
            .first()
        )

    def serialize_summary(
        self,
        run: EvaluationHistoryRun,
        *,
        file_combo_no: int | None = None,
        run_seq: int | None = None,
        run_total: int | None = None,
    ) -> dict:
        model_selection = self._load_json(run.model_selection_json, {})
        models = self._model_labels(model_selection)
        llm_label = normalize_display_name(models.get("llm") or "未知模型")
        # UI shows one latest card per model config; title stays the LLM name.
        run_title = llm_label
        combo_title = (
            f"历史评标组合 #{int(file_combo_no):03d}"
            if file_combo_no is not None
            else None
        )
        status = run.status or "completed"
        return {
            "history_run_id": run.id,
            "id": run.id,
            "project_id": run.project_id,
            "display_no": run.display_no,
            "file_combo_no": file_combo_no,
            "run_seq": run_seq,
            "run_total": run_total,
            "title": run_title,
            "combo_title": combo_title,
            "execution_title": f"执行#{int(run.display_no or 0):03d}",
            "status": status,
            "status_label": self._status_label(status, run),
            "started_at": run.started_at.isoformat() if getattr(run, "started_at", None) else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "current_step_key": getattr(run, "current_step_key", None),
            "current_step_name": getattr(run, "current_step_name", None),
            "phase_message": getattr(run, "phase_message", None),
            "step_progress": self._load_json(getattr(run, "step_progress_json", None), {}),
            "error_step_key": getattr(run, "error_step_key", None),
            "error_message": getattr(run, "error_message", None),
            "pending_action": getattr(run, "pending_action", None),
            "is_active": status in ACTIVE_HISTORY_STATUSES,
            "selection_hash": run.selection_hash,
            "source_evaluation_task_id": run.source_evaluation_task_id,
            "run_instance_id": getattr(run, "run_instance_id", None),
            "tender_file_ids": self._load_json(run.tender_file_ids_json, []),
            "bid_file_ids": self._load_json(run.bid_file_ids_json, []),
            "tender_filenames": self._load_json(run.tender_filenames_json, []),
            "bid_filenames": self._load_json(run.bid_filenames_json, []),
            "models": models,
            "model_selection": model_selection,
            "aspect_scores": self._load_json(run.aspect_scores_json, []),
            "progress_percent": run.progress_percent if run.progress_percent is not None else 0,
            "summary": self._load_json(run.summary_json, {}),
        }

    @staticmethod
    def _status_label(status: str, run: EvaluationHistoryRun | None = None) -> str:
        if status == "queued":
            return "等待执行"
        if status == "running":
            return getattr(run, "phase_message", None) or "正在执行"
        if status == "awaiting_confirmation":
            return "等待人工确认"
        if status == "completed":
            return "已完成评标"
        if status == "partial_failed":
            return getattr(run, "phase_message", None) or "部分评标步骤失败"
        if status == "failed":
            return "执行失败"
        if status == "interrupted":
            return "已中断"
        if status == "cancelled":
            return "已取消"
        return status or "未知"

    def _find_step(self, steps: list[dict], step_key: str) -> dict | None:
        for step in steps or []:
            if isinstance(step, dict) and step.get("key") == step_key:
                return step
        return None

    def _load_rerank_evidences_from_artifacts(
        self,
        db: Session,
        run: EvaluationHistoryRun,
    ) -> tuple[list[dict], dict | None]:
        """Load frozen rerank candidate set for one history run (never live table)."""
        try:
            from app.services.evaluation_artifact_store import evaluation_artifact_store

            artifacts = evaluation_artifact_store.list_artifacts(
                db,
                history_run_id=run.id,
                step_key="reranker_search",
            )
            artifact = next(
                (item for item in artifacts if item.artifact_type == "rerank_evidence"),
                None,
            )
            if not artifact:
                return [], None
            rows = evaluation_artifact_store.read_jsonl_all(artifact)
            meta = self._load_json(getattr(artifact, "meta_json", None), {})
            if not isinstance(meta, dict):
                meta = {}
            evidences: list[dict] = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                evidences.append(dict(item))
            return evidences, meta
        except Exception:
            logger.exception(
                "读取历史精排产物失败 history_run_id=%s run_instance_id=%s",
                getattr(run, "id", None),
                getattr(run, "run_instance_id", None),
            )
            return [], None

    def _build_step_artifacts(
        self,
        db: Session,
        task: EvaluationTask,
        *,
        steps: list[dict] | None = None,
    ) -> dict[str, Any]:
        """Capture lightweight, immutable step artifacts for history viewing.

        Avoids duplicating large parse/chunk bodies. Outline trees are small enough
        to freeze here so later re-recognize cannot rewrite history views.
        """
        artifacts: dict[str, Any] = {"version": 1}
        step_list = steps if isinstance(steps, list) else self._load_json(task.steps_json, [])

        parse_step = self._find_step(step_list, "parse_files") or {}
        artifacts["parse_files"] = {
            "result": parse_step.get("result") if isinstance(parse_step.get("result"), dict) else {},
            "message": parse_step.get("message"),
            "detail_retained": False,
            "detail_note": "历史快照仅保留解析摘要，不含完整解析正文。",
        }

        chunk_step = self._find_step(step_list, "generate_chunks") or {}
        artifacts["generate_chunks"] = {
            "result": chunk_step.get("result") if isinstance(chunk_step.get("result"), dict) else {},
            "message": chunk_step.get("message"),
            "detail_retained": False,
            "detail_note": "历史快照仅保留切片数量等摘要，不含完整切片正文。",
        }

        vector_step = self._find_step(step_list, "vector_index") or {}
        artifacts["vector_index"] = {
            "result": vector_step.get("result") if isinstance(vector_step.get("result"), dict) else {},
            "message": vector_step.get("message"),
            "detail_retained": True,
            "detail_note": "仅保留索引元信息（数量/文件），不含原始向量数值。",
        }

        try:
            from app.models.uploaded_file import UploadedFile
            from app.services.document_outline_service import document_outline_service

            profiles = document_outline_service.list_profiles_by_task(db, task.id)
            file_ids = [profile.file_id for profile in profiles]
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
            files_payload = []
            for item in serialized:
                files_payload.append(
                    {
                        "file_id": item.get("file_id"),
                        "file_name": item.get("file_name"),
                        "file_type": item.get("file_type"),
                        "confirmation_status": item.get("confirmation_status"),
                        "selected_chunk_level": item.get("selected_chunk_level"),
                        "outline_rules_confirmed": item.get("outline_rules_confirmed"),
                        "chunk_strategy_confirmed": item.get("chunk_strategy_confirmed"),
                    }
                )
            artifacts["outline"] = {
                "profiles": serialized,
                "files": files_payload,
                "pending_files": [],
                "title_format_options": document_outline_service.title_format_options(),
                "detail_retained": bool(serialized),
                "detail_note": "大纲与切片策略确认结果来自该次执行快照。"
                if serialized
                else "该次执行未留存大纲识别结果。",
            }
        except Exception:
            logger.exception("构建历史大纲快照失败 task_id=%s", getattr(task, "id", None))
            artifacts["outline"] = {
                "profiles": [],
                "files": [],
                "pending_files": [],
                "title_format_options": [],
                "detail_retained": False,
                "detail_note": "构建大纲快照失败，历史查看仅可使用步骤摘要。",
            }

        return artifacts

    def get_step_view(self, db: Session, run: EvaluationHistoryRun, step_key: str) -> dict[str, Any]:
        """Read-only step view payload for a history run. Never mutates or re-executes."""
        steps = self._load_json(run.steps_json, [])
        step = self._find_step(steps, step_key)
        if not step:
            return {
                "history_run_id": run.id,
                "run_instance_id": run.run_instance_id,
                "step_key": step_key,
                "view_available": False,
                "unavailable_reason": "当前历史记录不包含该步骤。",
                "data_source": "missing",
                "step": None,
                "payload": {},
            }

        context = self._load_json(run.context_snapshot_json, {})
        if not isinstance(context, dict):
            context = {}
        artifacts = context.get("step_artifacts") if isinstance(context.get("step_artifacts"), dict) else {}
        snapshot = self._load_json(run.results_snapshot_json, {})
        if not isinstance(snapshot, dict):
            snapshot = {}
        model_selection = self._load_json(run.model_selection_json, {})
        models = self._model_labels(model_selection)
        step_result = step.get("result") if isinstance(step.get("result"), dict) else {}
        status = str(step.get("status") or "")

        base = {
            "history_run_id": run.id,
            "run_instance_id": run.run_instance_id,
            "display_no": run.display_no,
            "step_key": step_key,
            "step": step,
            "models": models,
            "readonly": True,
        }

        if status == "pending":
            return {
                **base,
                "view_available": False,
                "unavailable_reason": "该步骤在此执行中尚未开始。",
                "data_source": "step_status",
                "payload": {"status": status},
            }

        if status == "failed":
            return {
                **base,
                "view_available": True,
                "unavailable_reason": None,
                "data_source": "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "error_detail": step_result.get("error_detail") or step_result,
                    "failed_items": step_result.get("failed_items") or [],
                },
            }

        if step_key == "parse_files":
            art = artifacts.get("parse_files") if isinstance(artifacts.get("parse_files"), dict) else {}
            return {
                **base,
                "view_available": True,
                "unavailable_reason": None,
                "data_source": "step_artifacts" if art else "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message") or art.get("message"),
                    "result": art.get("result") or step_result,
                    "detail_retained": bool(art.get("detail_retained")),
                    "detail_note": art.get("detail_note")
                    or "当前历史记录未留存完整解析正文，仅可查看步骤摘要。",
                    "parsed_files": (art.get("result") or step_result).get("parsed_files")
                    if isinstance(art.get("result") or step_result, dict)
                    else [],
                },
            }

        if step_key in {"recognize_outline", "confirm_outline_strategy"}:
            outline = artifacts.get("outline") if isinstance(artifacts.get("outline"), dict) else {}
            retained = bool(outline.get("detail_retained") and (outline.get("profiles") or []))
            return {
                **base,
                "view_available": retained,
                "unavailable_reason": None
                if retained
                else (
                    outline.get("detail_note")
                    or "当前历史记录未留存该步骤的详细大纲结果。"
                ),
                "data_source": "step_artifacts" if retained else "missing",
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "result": step_result,
                    "profiles": outline.get("profiles") or [],
                    "files": outline.get("files") or [],
                    "pending_files": outline.get("pending_files") or [],
                    "title_format_options": outline.get("title_format_options") or [],
                    "detail_retained": retained,
                    "detail_note": outline.get("detail_note"),
                    "mode": "confirm" if step_key == "confirm_outline_strategy" else "preview",
                },
            }

        if step_key == "generate_chunks":
            art = artifacts.get("generate_chunks") if isinstance(artifacts.get("generate_chunks"), dict) else {}
            result = art.get("result") or step_result
            return {
                **base,
                "view_available": True,
                "unavailable_reason": None,
                "data_source": "step_artifacts" if art else "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message") or art.get("message"),
                    "result": result,
                    "detail_retained": False,
                    "detail_note": art.get("detail_note")
                    or "当前历史记录未留存完整切片正文，仅可查看切片摘要。",
                },
            }

        if step_key == "extract_score_rules":
            score_tree = snapshot.get("score_tree") or []
            available = bool(score_tree)
            return {
                **base,
                "view_available": available,
                "unavailable_reason": None
                if available
                else "当前历史记录未留存评分规则树。",
                "data_source": "results_snapshot" if available else "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "result": step_result,
                    "score_tree": score_tree,
                    "item_count": step_result.get("item_count"),
                    "sources": step_result.get("sources"),
                },
            }

        if step_key == "vector_index":
            art = artifacts.get("vector_index") if isinstance(artifacts.get("vector_index"), dict) else {}
            result = art.get("result") or step_result
            return {
                **base,
                "view_available": True,
                "unavailable_reason": None,
                "data_source": "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message") or art.get("message"),
                    "result": result,
                    "indexed_count": result.get("indexed_count"),
                    "bid_file_ids": result.get("bid_file_ids") or [],
                    "embedding_model": models.get("embedding")
                    or (model_selection.get("effective") or {}).get("embedding")
                    or (model_selection.get("selected") or {}).get("embedding"),
                    "detail_note": "仅展示索引元信息，不含原始向量数值。",
                },
            }

        if step_key == "reranker_search":
            # Prefer immutable per-run artifact (survives later same-hash live REPLACE).
            # Fall back to results_snapshot.evidence_map. Never read live evidence_candidates.
            artifact_evidences, artifact_meta = self._load_rerank_evidences_from_artifacts(db, run)
            evidences = list(artifact_evidences)
            data_source = "step_artifacts" if evidences else None
            if not evidences:
                evidence_map = snapshot.get("evidence_map") or {}
                if isinstance(evidence_map, dict):
                    for key, items in evidence_map.items():
                        if not isinstance(items, list):
                            continue
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            row = dict(item)
                            if row.get("score_item_id") is None:
                                try:
                                    row["score_item_id"] = int(key)
                                except (TypeError, ValueError):
                                    row["score_item_id"] = key
                            evidences.append(row)
                if evidences:
                    data_source = "results_snapshot"
            available = bool(evidences) or bool(step_result)
            if not data_source:
                data_source = "step_result" if available else "missing"
            reranker_model = (
                (artifact_meta or {}).get("reranker_model")
                or models.get("reranker")
                or (model_selection.get("effective") or {}).get("reranker")
                or (model_selection.get("selected") or {}).get("reranker")
            )
            return {
                **base,
                "view_available": available,
                "unavailable_reason": None
                if available
                else "当前历史记录未留存精排/证据结果。",
                "data_source": data_source,
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "result": step_result or (artifact_meta or {}).get("result") or {},
                    "evidences": evidences,
                    "evidence_count": len(evidences),
                    "reranker_model": reranker_model,
                },
            }

        if step_key == "ai_score":
            score_results = snapshot.get("score_results") or []
            available = bool(score_results) or bool(snapshot.get("score_tree"))
            return {
                **base,
                "view_available": available,
                "unavailable_reason": None
                if available
                else "当前历史记录未留存AI评分结果。",
                "data_source": "results_snapshot" if available else "step_result",
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "result": step_result,
                    "score_results": score_results,
                    "score_tree": snapshot.get("score_tree") or [],
                    "summary": snapshot.get("summary") or {},
                    "ai_score_progress": context.get("ai_score_progress"),
                },
            }

        if step_key == "improvement_suggestions":
            progress = (
                context.get("improvement_progress")
                or step_result.get("improvement_progress")
                or {}
            )
            # Prefer live DB rows for per-item failures (survives refresh / retry).
            failed_items = list(step_result.get("failed_items") or [])
            try:
                from app.services.improvement_suggestion_service import improvement_suggestion_service

                live_progress = improvement_suggestion_service.progress_for_history_run(
                    db,
                    history_run_id=run.id,
                )
                if live_progress:
                    progress = {**(progress if isinstance(progress, dict) else {}), **live_progress}
                    failed_items = list(live_progress.get("failed_items", failed_items))
            except Exception:
                logger.exception(
                    "读取补强建议失败明细失败 history_run_id=%s", getattr(run, "id", None)
                )
                if not failed_items and isinstance(progress, dict):
                    failed_items = list(progress.get("failed_items") or [])
            partial_failure = bool(
                progress.get("failed_count", step_result.get("partial_failure"))
                or failed_items
            )
            detail_retained = bool(failed_items) or bool(
                isinstance(progress, dict) and progress.get("status_by_score_item_id")
            )
            return {
                **base,
                "view_available": True,
                "unavailable_reason": None,
                "data_source": "history_improvement_suggestions" if detail_retained else "context_snapshot",
                "payload": {
                    "status": status,
                    "message": step.get("message")
                    or (progress.get("message") if isinstance(progress, dict) else None),
                    "result": step_result,
                    "improvement_progress": progress,
                    "history_run_id": run.id,
                    "partial_failure": partial_failure,
                    "failed_items": failed_items,
                    "status_by_score_item_id": (
                        progress.get("status_by_score_item_id")
                        if isinstance(progress, dict)
                        else {}
                    )
                    or {},
                    "llm_model": step_result.get("llm_model") or models.get("llm"),
                    "open_results_tab": True,
                    "detail_retained": detail_retained,
                    "detail_note": (
                        "补强建议详情请在评分结果预览中按评分项查看；此处不重新调用大模型。"
                        if detail_retained
                        else "该次历史执行未留存逐项失败原因，仅可查看汇总进度。"
                    ),
                },
            }

        if step_key == "generate_report":
            from pathlib import Path

            excel_name = context.get("excel_name") or step_result.get("excel_name")
            word_name = context.get("word_name") or step_result.get("word_name")
            excel_path = context.get("excel_path")
            word_path = context.get("word_path")
            reports = snapshot.get("reports") if isinstance(snapshot.get("reports"), dict) else {}
            excel_name = excel_name or reports.get("excel_name")
            word_name = word_name or reports.get("word_name")
            excel_path = excel_path or reports.get("excel_path")
            word_path = word_path or reports.get("word_path")

            excel_exists = bool(excel_path and Path(str(excel_path)).is_file())
            word_exists = bool(word_path and Path(str(word_path)).is_file())
            has_names = bool(excel_name or word_name)
            if status == "running":
                return {
                    **base,
                    "view_available": True,
                    "unavailable_reason": None,
                    "data_source": "step_status",
                    "payload": {
                        "status": status,
                        "message": step.get("message") or "报告生成中",
                        "generating": True,
                        "excel_name": excel_name,
                        "word_name": word_name,
                    },
                }
            if not has_names and status == "success":
                return {
                    **base,
                    "view_available": False,
                    "unavailable_reason": "报告元数据缺失，历史记录中未找到报告文件名。",
                    "data_source": "missing",
                    "payload": {"status": status, "message": step.get("message")},
                }
            return {
                **base,
                "view_available": has_names or status == "success",
                "unavailable_reason": None
                if (has_names or status == "success")
                else "当前历史记录未留存报告信息。",
                "data_source": "context_snapshot",
                "payload": {
                    "status": status,
                    "message": step.get("message"),
                    "excel_name": excel_name,
                    "word_name": word_name,
                    "excel_path": excel_path,
                    "word_path": word_path,
                    "excel_file_exists": excel_exists,
                    "word_file_exists": word_exists,
                    "can_download_via_api": True,
                    "detail_note": (
                        None
                        if (excel_exists or word_exists or has_names)
                        else "历史报告文件路径不可用；仍可尝试通过历史导出接口基于快照重新生成下载文件。"
                    ),
                },
            }

        return {
            **base,
            "view_available": bool(step_result or step.get("message")),
            "unavailable_reason": None
            if (step_result or step.get("message"))
            else "当前历史记录未留存该步骤的详细结果。",
            "data_source": "step_result",
            "payload": {
                "status": status,
                "message": step.get("message"),
                "result": step_result,
            },
        }

    def serialize_detail(self, run: EvaluationHistoryRun, db: Session | None = None) -> dict:
        file_combo_no = None
        run_seq = None
        run_total = None
        if db is not None:
            peer_rows = self._summaries(db, run.project_id).all()
            for group in self.build_history_groups(peer_rows, latest_per_model_config=False):
                for item in group.get("runs") or []:
                    if int(item.get("history_run_id") or 0) == int(run.id):
                        file_combo_no = item.get("file_combo_no")
                        run_seq = item.get("run_seq")
                        run_total = item.get("run_total")
                        break
                if file_combo_no is not None:
                    break
        summary = self.serialize_summary(
            run,
            file_combo_no=file_combo_no,
            run_seq=run_seq,
            run_total=run_total,
        )
        context = self._load_json(run.context_snapshot_json, {})
        if not isinstance(context, dict):
            context = {}
        steps = self._load_json(run.steps_json, [])
        if not isinstance(steps, list):
            steps = []

        improvement_progress = context.get("improvement_progress")
        ai_score_progress = context.get("ai_score_progress")
        step_progress = self._load_json(getattr(run, "step_progress_json", None), {})
        if isinstance(step_progress, dict):
            if (not isinstance(improvement_progress, dict) or not improvement_progress):
                improvement_progress = step_progress.get("improvement_suggestions")
            if (not isinstance(ai_score_progress, dict) or not ai_score_progress):
                ai_score_progress = step_progress.get("ai_score")

        # Active history runs: hydrate progress from the bound evaluation task when
        # the snapshot is still empty (e.g. AI scoring in flight before sync catches up).
        if db is not None and (run.status or "") in ACTIVE_HISTORY_STATUSES:
            try:
                from app.models.evaluation_task import EvaluationTask

                task = None
                source_id = getattr(run, "source_evaluation_task_id", None)
                if source_id:
                    task = (
                        db.query(EvaluationTask)
                        .filter(EvaluationTask.id == int(source_id))
                        .first()
                    )
                if task is None:
                    task = (
                        db.query(EvaluationTask)
                        .filter(
                            EvaluationTask.project_id == run.project_id,
                            EvaluationTask.selection_hash == run.selection_hash,
                        )
                        .order_by(EvaluationTask.id.desc())
                        .first()
                    )
                if task and task.context_json:
                    task_ctx = self._load_json(task.context_json, {})
                    if isinstance(task_ctx, dict):
                        # Only accept task progress when it points at this history run
                        # (or has no history_run_id yet during early bind).
                        task_hid = task_ctx.get("history_run_id")
                        same_run = (
                            task_hid in (None, "", run.id, str(run.id))
                            or int(task_hid or 0) == int(run.id)
                        )
                        if same_run:
                            # Prefer live task progress while the run is still active so
                            # history selection shows the same counters as the task poll.
                            # Ignore empty zero-shells — those used to wipe good snapshots.
                            def _meaningful(progress: dict | None) -> bool:
                                if not isinstance(progress, dict) or not progress:
                                    return False
                                for key in (
                                    "total",
                                    "completed",
                                    "processed",
                                    "success_count",
                                    "failed_count",
                                    "percent",
                                ):
                                    try:
                                        if float(progress.get(key) or 0) > 0:
                                            return True
                                    except (TypeError, ValueError):
                                        continue
                                return False

                            live_ai = task_ctx.get("ai_score_progress")
                            if _meaningful(live_ai if isinstance(live_ai, dict) else None):
                                ai_score_progress = live_ai
                            live_imp = task_ctx.get("improvement_progress")
                            if _meaningful(live_imp if isinstance(live_imp, dict) else None):
                                improvement_progress = live_imp
                            # Prefer live task steps while run is active so messages/progress match.
                            task_steps = self._load_json(getattr(task, "steps_json", None), [])
                            if isinstance(task_steps, list) and task_steps:
                                steps = task_steps
            except Exception:
                logger.exception(
                    "从关联评标任务回填实时进度失败 history_run_id=%s", getattr(run, "id", None)
                )

        # Rebuild from per-item history rows when possible (survives wiped snapshots).
        if db is not None:
            try:
                from app.services.improvement_suggestion_service import (
                    improvement_suggestion_service,
                )

                live_progress = improvement_suggestion_service.progress_for_history_run(
                    db,
                    history_run_id=run.id,
                )
                if isinstance(live_progress, dict) and (
                    live_progress.get("total")
                    or live_progress.get("processed")
                    or live_progress.get("success_count")
                    or live_progress.get("failed_count")
                ):
                    # Prefer live counters; keep model label from snapshot if live lacks it.
                    if isinstance(improvement_progress, dict):
                        if not live_progress.get("current_llm") and improvement_progress.get(
                            "current_llm"
                        ):
                            live_progress["current_llm"] = improvement_progress.get("current_llm")
                        if not live_progress.get("current_llm_model_id") and improvement_progress.get(
                            "current_llm_model_id"
                        ):
                            live_progress["current_llm_model_id"] = improvement_progress.get(
                                "current_llm_model_id"
                            )
                    improvement_progress = live_progress
            except Exception:
                logger.exception(
                    "序列化历史详情时重建补强进度失败 history_run_id=%s", getattr(run, "id", None)
                )

        # Mirror live serialize_task: merge progress into step results.
        context = dict(context)
        if isinstance(ai_score_progress, dict) and ai_score_progress:
            context["ai_score_progress"] = ai_score_progress
        if isinstance(improvement_progress, dict) and improvement_progress:
            context["improvement_progress"] = improvement_progress

        merged_steps = []
        for step in steps:
            step = dict(step)
            result = dict(step.get("result") or {})
            if step.get("key") == "ai_score" and isinstance(ai_score_progress, dict) and ai_score_progress:
                result["ai_score_progress"] = ai_score_progress
                if ai_score_progress.get("current_llm") and not result.get("llm_model"):
                    result["llm_model"] = ai_score_progress.get("current_llm")
                step["result"] = result
            elif step.get("key") == "improvement_suggestions" and isinstance(
                improvement_progress, dict
            ) and improvement_progress:
                result["improvement_progress"] = improvement_progress
                result["total"] = improvement_progress.get("total", result.get("total"))
                result["success_count"] = improvement_progress.get(
                    "success_count", result.get("success_count")
                )
                result["failed_count"] = improvement_progress.get(
                    "failed_count", result.get("failed_count")
                )
                result["failed_items"] = improvement_progress.get("failed_items", result.get("failed_items") or [])
                result["status_by_score_item_id"] = improvement_progress.get(
                    "status_by_score_item_id"
                ) or result.get("status_by_score_item_id") or {}
                if improvement_progress.get("current_llm") and not result.get("llm_model"):
                    result["llm_model"] = improvement_progress.get("current_llm")
                if "failed_count" in improvement_progress:
                    result["partial_failure"] = bool(improvement_progress["failed_count"])
                    if not result["partial_failure"] and improvement_progress.get("status") == "completed":
                        result.pop("error_detail", None)
                        step["message"] = improvement_progress.get("message") or step.get("message")
                step["result"] = result
            merged_steps.append(step)
        steps = merged_steps

        summary.update(
            {
                "steps": steps,
                "progress_percent": (
                    self._progress_from_steps(steps)
                    if steps
                    else (run.progress_percent or 0)
                ),
                "context": context,
                "ai_score_progress": ai_score_progress
                if isinstance(ai_score_progress, dict)
                else None,
                "improvement_progress": improvement_progress
                if isinstance(improvement_progress, dict)
                else None,
                "model_selection": self._load_json(run.model_selection_json, {}),
                "raw_status": run.status,
                "status_hint": (
                    "评标执行中（可查看已完成步骤）"
                    if (run.status or "") in ACTIVE_HISTORY_STATUSES
                    else "历史评标记录（只读）"
                ),
                "current_step": getattr(run, "current_step_key", None),
                "pending_action": getattr(run, "pending_action", None),
                "error_message": getattr(run, "error_message", None),
                "phase_message": getattr(run, "phase_message", None),
                "step_progress": step_progress if isinstance(step_progress, dict) else {},
                "completed_steps": sum(1 for step in steps if step.get("status") == "success"),
                "total_steps": len(steps),
                "is_history": True,
                "is_active": (run.status or "") in ACTIVE_HISTORY_STATUSES,
                "run_instance_id": run.run_instance_id,
                "readonly": True,
            }
        )
        return summary

    def serialize_results(self, run: EvaluationHistoryRun, db: Session | None = None) -> dict:
        snapshot = self._load_json(run.results_snapshot_json, {})
        if not snapshot:
            return {
                "status": "missing",
                "message": "该历史评标缺少评分结果快照",
                "history_run_id": run.id,
            }
        snapshot = dict(snapshot)
        snapshot["history_run_id"] = run.id
        snapshot["is_history"] = True
        snapshot["display_no"] = run.display_no
        snapshot["run_instance_id"] = run.run_instance_id
        snapshot["tender_file_ids"] = self._load_json(run.tender_file_ids_json, [])
        snapshot["bid_file_ids"] = self._load_json(run.bid_file_ids_json, [])
        snapshot["aspect_scores"] = self._load_json(run.aspect_scores_json, [])
        snapshot["models"] = self._model_labels(self._load_json(run.model_selection_json, {}))
        if db is not None:
            from app.services.history_manual_score_service import history_manual_score_service

            snapshot = history_manual_score_service.merge_into_results_payload(db, run.id, snapshot)
        return snapshot

    def get_score_item_detail_from_snapshot(
        self,
        run: EvaluationHistoryRun,
        score_item_id: int,
        db: Session | None = None,
    ) -> dict | None:
        snapshot = self._load_json(run.results_snapshot_json, {})
        if not snapshot:
            return None
        if db is not None:
            from app.services.history_manual_score_service import history_manual_score_service

            snapshot = history_manual_score_service.merge_into_results_payload(db, run.id, snapshot)
        results = snapshot.get("score_results") or []
        result = next((item for item in results if int(item.get("score_item_id") or 0) == score_item_id), None)
        evidences = (snapshot.get("evidence_map") or {}).get(str(score_item_id)) or []
        # Also try integer keys that may have been stored as int in older snapshots.
        if not evidences:
            evidences = (snapshot.get("evidence_map") or {}).get(score_item_id) or []
        node = self._find_tree_node(snapshot.get("score_tree") or [], score_item_id)
        manual = None
        scoring_meta = None
        if db is not None:
            from app.services.history_manual_score_service import history_manual_score_service

            manual = history_manual_score_service.map_for_run(db, run.id).get(int(score_item_id))
            scoring_meta = history_manual_score_service.scoring_meta(
                db,
                score_item_id,
                node=node or {},
                score_result=result or {},
            )
        return {
            "history_run_id": run.id,
            "is_history": True,
            "score_item_id": score_item_id,
            "score_result": result,
            "evidences": evidences,
            "node": node,
            "manual_score": manual,
            "scoring_meta": scoring_meta,
            "status": "completed" if (result or node) else "missing",
        }

    def backfill_from_existing_completed_tasks(self, db: Session, project_id: int | None = None) -> int:
        """Best-effort: create a history row for each completed execution that lacks one.

        Dedup key is run_instance_id. Same source_evaluation_task_id may backfill
        again after a model-switch re-run minted a new run_instance_id.

        Prior overwritten live scores cannot reconstruct earlier executions; only
        the current completed task state can be snapshotted.
        Never raises: callers (history list API) must remain usable when one task fails.
        """
        created = 0
        try:
            query = db.query(EvaluationTask).filter(EvaluationTask.status == "completed")
            if project_id is not None:
                query = query.filter(EvaluationTask.project_id == project_id)
            tasks = query.order_by(EvaluationTask.id.asc()).all()
        except Exception:
            logger.exception("查询待补录评标任务失败 project_id=%s", project_id)
            return 0

        if not tasks:
            return 0
        existing = db.query(
            EvaluationHistoryRun.project_id, EvaluationHistoryRun.source_evaluation_task_id,
            EvaluationHistoryRun.run_instance_id, EvaluationHistoryRun.id,
        ).filter(EvaluationHistoryRun.project_id.in_({task.project_id for task in tasks})).all()
        known_runs = {(row.project_id, row.run_instance_id) for row in existing}
        known_tasks = {row.source_evaluation_task_id for row in existing}
        before_ids = {row.id for row in existing}
        longtext_ready = self._results_snapshot_column_is_longtext(db)

        for task in tasks:
            try:
                instance = self._load_json(task.context_json, {}).get("run_instance_id")
                if ((task.project_id, instance) in known_runs if instance else task.id in known_tasks):
                    continue
                if self._should_skip_backfill_attempt(task, longtext_ready=longtext_ready):
                    continue
                run = self.create_from_completed_task(db, task)
                if run and run.id not in before_ids:
                    created += 1
            except Exception:
                db.rollback()
                logger.exception(
                    "补录历史评标失败（已隔离，不影响列表查询） task_id=%s project_id=%s",
                    getattr(task, "id", None),
                    getattr(task, "project_id", None),
                )
        return created

    def _history_already_exists_for_task_execution(
        self,
        db: Session,
        task: EvaluationTask,
    ) -> bool:
        context = self._load_json(task.context_json, {})
        run_instance_id = str(context.get("run_instance_id") or "").strip() or None
        if run_instance_id:
            existing = (
                db.query(EvaluationHistoryRun.id)
                .filter(
                    EvaluationHistoryRun.project_id == task.project_id,
                    EvaluationHistoryRun.run_instance_id == run_instance_id,
                )
                .first()
            )
            return existing is not None

        # Legacy task without run_instance_id: keep one-shot backfill per task row.
        existing = (
            db.query(EvaluationHistoryRun.id)
            .filter(
                EvaluationHistoryRun.project_id == task.project_id,
                EvaluationHistoryRun.source_evaluation_task_id == task.id,
            )
            .first()
        )
        return existing is not None

    def _classify_persist_error(self, exc: Exception) -> str:
        message = str(exc).lower()
        if isinstance(exc, DataError) or "1406" in message or "data too long" in message:
            return DATA_TOO_LONG_CODE
        if isinstance(exc, SQLAlchemyError):
            return "sqlalchemy_error"
        return "unknown"

    def _results_snapshot_column_is_longtext(self, db: Session) -> bool:
        try:
            row = db.execute(
                text(
                    "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'evaluation_history_runs' "
                    "AND COLUMN_NAME = 'results_snapshot_json'"
                )
            ).first()
            if not row:
                return False
            return str(row[0] or "").lower() == "longtext"
        except Exception:
            logger.exception("检查 evaluation_history_runs.results_snapshot_json 类型失败")
            return False

    def _should_skip_backfill_attempt(self, task: EvaluationTask, *, longtext_ready: bool) -> bool:
        context = self._load_json(task.context_json, {})
        if not context.get("history_backfill_failed"):
            return False
        error_code = context.get("history_backfill_error_code") or "unknown"
        # After LONGTEXT migration, allow retry of previous capacity failures.
        if error_code == DATA_TOO_LONG_CODE:
            if longtext_ready:
                return False
            logger.info(
                "跳过历史补录：results_snapshot_json 仍非 LONGTEXT task_id=%s",
                task.id,
            )
            return True
        attempted_at = context.get("history_backfill_attempted_at")
        if not attempted_at:
            return False
        try:
            when = datetime.fromisoformat(str(attempted_at))
        except Exception:
            return False
        if datetime.now() - when < BACKFILL_COOLDOWN:
            logger.info(
                "跳过历史补录：冷却中 task_id=%s error_code=%s",
                task.id,
                error_code,
            )
            return True
        return False

    def _mark_backfill_failure(
        self,
        db: Session,
        task_id: int,
        exc: Exception,
        *,
        error_code: str,
    ) -> None:
        try:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()
            if not task:
                return
            context = self._load_json(task.context_json, {})
            context["history_backfill_failed"] = True
            context["history_backfill_error_code"] = error_code
            context["history_backfill_error"] = str(exc)[:800]
            context["history_backfill_attempted_at"] = datetime.now().isoformat()
            # Never mark incomplete snapshot as a successful history.
            context.pop("history_run_id", None)
            context.pop("history_snapshot_at", None)
            task.context_json = json.dumps(context, ensure_ascii=False)
            db.add(task)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("记录历史补录失败标记时出错 task_id=%s", task_id)

    def _next_display_no(self, db: Session, project_id: int) -> int:
        current = (
            db.query(func.max(EvaluationHistoryRun.display_no))
            .filter(EvaluationHistoryRun.project_id == project_id)
            .scalar()
        )
        return int(current or 0) + 1

    def _read_file_ids(self, task: EvaluationTask) -> tuple[list[int], list[int]]:
        tender_ids = self._load_json(task.selected_tender_file_ids, [])
        bid_ids = self._load_json(task.selected_bid_file_ids, [])
        if not tender_ids and task.tender_file_id:
            tender_ids = [task.tender_file_id]
        if not bid_ids and task.bid_file_id:
            bid_ids = [task.bid_file_id]
        return [int(x) for x in tender_ids], [int(x) for x in bid_ids]

    def _file_names(self, db: Session, file_ids: list[int]) -> list[str]:
        if not file_ids:
            return []
        files = (
            db.query(UploadedFile)
            .filter(UploadedFile.id.in_(file_ids))
            .all()
        )
        by_id = {item.id: (item.original_filename or item.filename or f"file-{item.id}") for item in files}
        return [by_id.get(file_id, f"file-{file_id}") for file_id in file_ids]

    def _progress_from_steps(self, steps: list[dict]) -> int:
        if not steps:
            return 100
        completed = sum(1 for step in steps if step.get("status") == "success")
        return int(completed / len(steps) * 100)

    def _model_labels(self, model_selection: dict[str, Any]) -> dict[str, str | None]:
        effective = (model_selection or {}).get("effective") or (model_selection or {}).get("selected") or {}
        labels: dict[str, str | None] = {}
        for category, key in (
            ("llm", "llm"),
            ("document_parse", "document_parse"),
            ("embedding", "embedding"),
            ("reranker", "reranker"),
        ):
            model_id = effective.get(key)
            if not model_id:
                labels[category] = None
                continue
            spec = get_model(str(model_id))
            labels[category] = normalize_display_name(
                spec.display_name if spec else str(model_id)
            )
        labels["llm_model_id"] = effective.get("llm")
        labels["source"] = ((model_selection or {}).get("sources") or {}).get("llm")
        switch_events = (model_selection or {}).get("switch_events") or []
        labels["switch_events_count"] = len(switch_events) if isinstance(switch_events, list) else 0
        return labels

    def _build_aspect_scores(
        self,
        db: Session,
        *,
        tender_ids: list[int],
        tender_names: list[str],
        score_tree: list[dict],
    ) -> list[dict]:
        name_by_id = {
            tender_ids[index]: tender_names[index]
            for index in range(min(len(tender_ids), len(tender_names)))
        }
        cards: dict[int, dict] = {}
        for file_id in tender_ids:
            cards[file_id] = {
                "tender_file_id": file_id,
                "name": self._stem(name_by_id.get(file_id, f"file-{file_id}")),
                "suggested_score": None,
                "max_score": None,
                "status": "pending",
            }

        def collect_leaves(node: dict) -> list[dict]:
            children = node.get("children") or []
            if children:
                leaves: list[dict] = []
                for child in children:
                    leaves.extend(collect_leaves(child))
                return leaves
            if node.get("node_type") == "item" or node.get("score_item_id") or node.get("ai_score_result"):
                return [node]
            return []

        for root in score_tree or []:
            file_id = int(root.get("tender_file_id") or root.get("source_file_id") or root.get("file_id") or 0)
            if file_id not in cards:
                continue
            leaves = collect_leaves(root)
            scored = []
            max_values = []
            for leaf in leaves:
                score = public_result(leaf.get("ai_score_result") or {}).get("suggested_score")
                if score is not None and score != "":
                    scored.append(float(score))
                max_score = leaf.get("max_score")
                if max_score is not None and max_score != "":
                    max_values.append(float(max_score))
            cards[file_id]["name"] = root.get("title") or root.get("category") or cards[file_id]["name"]
            cards[file_id]["max_score"] = sum(max_values) if max_values else None
            if leaves and len(scored) == len(leaves):
                cards[file_id]["suggested_score"] = sum(scored)
                cards[file_id]["status"] = "ready"
            elif scored:
                cards[file_id]["status"] = "incomplete"
        return [cards[file_id] for file_id in tender_ids if file_id in cards]

    def _find_tree_node(self, nodes: list[dict], score_item_id: int) -> dict | None:
        # Tree IDs may be strings or collide with unrelated score item IDs.
        legacy = None
        stack = list(nodes or [])
        while stack:
            node = stack.pop()
            children = node.get("children") or []
            stack.extend(children)
            if children or node.get("node_type") == "category":
                continue
            item_id = node.get("score_item_id") or (node.get("ai_score_result") or {}).get("score_item_id")
            if str(item_id) == str(score_item_id):
                return node
            if not item_id and str(node.get("id")) == str(score_item_id):
                legacy = node
        return legacy

    @staticmethod
    def _stem(name: str) -> str:
        text = str(name or "")
        if "." in text:
            return text.rsplit(".", 1)[0] or text
        return text or "未命名方面"

    @staticmethod
    def _load_json(raw: str | None, fallback):
        if not raw:
            return fallback
        try:
            value = json.loads(raw)
            return value if value is not None else fallback
        except Exception:
            return fallback


evaluation_history_service = EvaluationHistoryService()
