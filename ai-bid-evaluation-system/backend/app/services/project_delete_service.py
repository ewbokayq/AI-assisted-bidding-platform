"""Safe whole-project deletion independent of evaluation workflow health.

Deletes all project-scoped DB rows (including failed/interrupted history) and
project-owned files. Does NOT require resetting evaluation flow state.
Never disables FOREIGN_KEY_CHECKS; deletes children before parents.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.ai_score_result import AIScoreResult
from app.models.chunk_strategy_confirmation import ChunkStrategyConfirmation
from app.models.document_chunk import DocumentChunk
from app.models.document_outline_profile import DocumentOutlineProfile
from app.models.evaluation_history_run import EvaluationHistoryRun, EvaluationRunArtifact
from app.models.evaluation_task import EvaluationTask
from app.models.evidence_candidate import EvidenceCandidate
from app.models.history_improvement_suggestion import HistoryImprovementSuggestion
from app.models.history_manual_score import HistoryManualScore
from app.models.parsed_document import ParsedDocument
from app.models.project import Project
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.models.structured_score_rule import StructuredScoreRule
from app.models.uploaded_file import UploadedFile
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.services.vector_store_service import vector_store_service


logger = logging.getLogger(__name__)

# Wait for in-process workers to stop writing before DB delete.
_DEFAULT_WORKER_WAIT_SECONDS = 45.0
_WORKER_POLL_INTERVAL_SECONDS = 0.5


class ProjectDeleteBusyError(ValueError):
    """Raised when active workers could not be stopped safely in time."""


class ProjectDeleteService:
    def preview_delete(self, db: Session, project_id: int) -> dict:
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            raise ValueError("项目不存在")

        tasks = (
            db.query(EvaluationTask)
            .filter(EvaluationTask.project_id == project_id)
            .all()
        )
        history_runs = (
            db.query(EvaluationHistoryRun)
            .filter(EvaluationHistoryRun.project_id == project_id)
            .all()
        )
        active_task_statuses = {"pending", "running", "awaiting_confirmation"}
        active_history_statuses = {
            "queued",
            "running",
            "awaiting_confirmation",
            "interrupted",
        }
        active_tasks = [t for t in tasks if (t.status or "") in active_task_statuses]
        active_runs = [r for r in history_runs if (r.status or "") in active_history_statuses]
        return {
            "project_id": project_id,
            "project_name": project.project_name,
            "task_count": len(tasks),
            "history_run_count": len(history_runs),
            "has_active_evaluation": bool(active_tasks or active_runs),
            "active_task_count": len(active_tasks),
            "active_history_run_count": len(active_runs),
            "failed_task_count": sum(1 for t in tasks if (t.status or "") == "failed"),
            "failed_history_run_count": sum(
                1 for r in history_runs if (r.status or "") in {"failed", "partial_failed"}
            ),
        }

    def _cancel_evaluation_work(self, db: Session, project_id: int) -> dict:
        from datetime import datetime

        from app.services.evaluation_worker_pool import evaluation_worker_pool

        history_runs = (
            db.query(EvaluationHistoryRun)
            .filter(EvaluationHistoryRun.project_id == project_id)
            .all()
        )

        # Stop WorkerPool from reclaiming / continuing this project.
        cancel_info = evaluation_worker_pool.request_cancel_project(project_id)

        cancelled_tasks = evaluation_workflow_service.prepare_tasks_for_project_deletion(
            db, project_id
        )

        # Mark all non-terminal history runs cancelled and clear leases.
        cancelled_runs = 0
        now = datetime.now()
        for run in history_runs:
            if (run.status or "") in {"completed", "cancelled", "failed", "partial_failed"}:
                # Still clear lease so a stuck row with worker_id cannot heartbeat.
                if run.worker_id or run.lease_expires_at:
                    run.worker_id = None
                    run.lease_expires_at = None
                continue
            run.status = "cancelled"
            run.phase_message = "项目删除，执行已取消"
            run.error_message = run.error_message or "项目删除，执行已取消"
            run.pending_action = None
            run.worker_id = None
            run.lease_expires_at = None
            run.finished_at = run.finished_at or now
            cancelled_runs += 1

        db.flush()
        return {
            "cancelled_tasks": cancelled_tasks,
            "cancelled_history_runs": cancelled_runs,
            "cancel_requested_run_ids": cancel_info.get("run_ids") or [],
            "was_active_in_pool": bool(cancel_info.get("active_count")),
        }

    def _wait_for_workers_idle(self, project_id: int, *, timeout_seconds: float) -> bool:
        from app.services.evaluation_worker_pool import evaluation_worker_pool

        deadline = time.monotonic() + max(1.0, timeout_seconds)
        while time.monotonic() < deadline:
            if not evaluation_worker_pool.has_active_work_for_project(project_id):
                return True
            time.sleep(_WORKER_POLL_INTERVAL_SECONDS)
        return not evaluation_worker_pool.has_active_work_for_project(project_id)

    def _delete_rule_nodes_for_project(self, db: Session, project_id: int) -> int:
        node_ids = [
            row[0]
            for row in db.query(ScoreRuleNode.id)
            .filter(ScoreRuleNode.project_id == project_id)
            .all()
        ]
        if not node_ids:
            return 0
        (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.parent_id.in_(node_ids))
            .update({ScoreRuleNode.parent_id: None}, synchronize_session=False)
        )
        (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.id.in_(node_ids))
            .update({ScoreRuleNode.parent_id: None}, synchronize_session=False)
        )
        deleted = (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.project_id == project_id)
            .delete(synchronize_session=False)
        )
        db.flush()
        return deleted

    def _safe_project_subdir(self, root: Path, project_id: int) -> Path | None:
        """Resolve project subdir under root; reject path traversal / wrong id."""
        root_resolved = root.resolve()
        candidate = (root / str(project_id)).resolve()
        if candidate.name != str(project_id):
            logger.error("拒绝删除：目标目录名与 project_id 不符 path=%s", candidate)
            return None
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            logger.error(
                "拒绝删除：目标不在允许根目录下 root=%s path=%s",
                root_resolved,
                candidate,
            )
            return None
        return candidate

    def _remove_report_files(self, report_paths: list[Path]) -> int:
        deleted = 0
        for report_path in report_paths:
            if not report_path.exists() or not report_path.is_file():
                continue
            try:
                report_path.unlink()
                deleted += 1
            except OSError as exc:
                logger.warning("删除报告文件失败：%s error=%s", report_path, exc)
        return deleted

    def _remove_project_directories(self, project_id: int) -> dict:
        result = {
            "uploads_dir_removed": False,
            "parsed_results_dir_removed": False,
            "exports_dir_removed": False,
            "artifacts_dir_removed": False,
            "file_cleanup_errors": [],
        }
        dirs = {
            "uploads_dir_removed": (settings.upload_root_path, "uploads"),
            "parsed_results_dir_removed": (settings.parsed_results_root_path, "parsed"),
            "preview_cache_dir_removed": (settings.preview_cache_root_path, "preview_cache"),
            "exports_dir_removed": (settings.export_root_path, "exports"),
            "artifacts_dir_removed": (settings.artifact_root_path, "artifacts"),
        }
        for key, (root, label) in dirs.items():
            path = self._safe_project_subdir(root, project_id)
            if path is None:
                result["file_cleanup_errors"].append(f"{label}:invalid_path")
                continue
            if not path.exists():
                continue
            try:
                shutil.rmtree(path)
                result[key] = True
            except OSError as exc:
                logger.warning("删除项目目录失败：%s error=%s", path, exc)
                result["file_cleanup_errors"].append(f"{label}:{exc}")
        return result

    def cleanup_orphaned_project_files(self, db: Session, project_id: int) -> dict:
        """Retry disk cleanup only when the project row is already gone."""
        exists = db.query(Project.id).filter(Project.id == project_id).first()
        if exists:
            raise ValueError("项目仍存在，请使用正常删除接口")
        dir_result = self._remove_project_directories(project_id)
        vectors = vector_store_service.delete_project_collections(project_id)
        return {
            "project_id": project_id,
            "vector_collections_deleted": vectors,
            **dir_result,
        }

    def delete_project(
        self,
        db: Session,
        project_id: int,
        *,
        worker_wait_seconds: float | None = None,
    ) -> dict:
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            # Idempotent: already deleted.
            orphan = self.cleanup_orphaned_project_files(db, project_id)
            return {
                "project_id": project_id,
                "already_deleted": True,
                "message": "项目不存在或已删除，已尝试清理残留文件",
                **orphan,
            }

        tasks = (
            db.query(EvaluationTask)
            .filter(EvaluationTask.project_id == project_id)
            .all()
        )
        report_paths = evaluation_workflow_service.collect_report_paths_from_tasks(tasks)
        wait_seconds = (
            _DEFAULT_WORKER_WAIT_SECONDS
            if worker_wait_seconds is None
            else float(worker_wait_seconds)
        )

        result: dict = {
            "project_id": project_id,
            "already_deleted": False,
            "phase": "stopping_workers",
            "cancelled_tasks": 0,
            "cancelled_history_runs": 0,
            "deleted_reports": 0,
            "deleted_improvement_suggestions": 0,
            "deleted_manual_scores": 0,
            "deleted_run_artifacts": 0,
            "deleted_history_runs": 0,
            "deleted_ai_scores": 0,
            "deleted_evidences": 0,
            "deleted_rule_nodes": 0,
            "deleted_score_items": 0,
            "deleted_structured_rules": 0,
            "deleted_chunks": 0,
            "deleted_parsed_documents": 0,
            "deleted_outline_profiles": 0,
            "deleted_chunk_confirmations": 0,
            "deleted_evaluation_tasks": 0,
            "deleted_uploaded_files": 0,
            "vector_collections_deleted": 0,
            "workers_stopped": False,
        }

        try:
            cancel_stats = self._cancel_evaluation_work(db, project_id)
            result["cancelled_tasks"] = cancel_stats["cancelled_tasks"]
            result["cancelled_history_runs"] = cancel_stats["cancelled_history_runs"]
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("取消项目评标任务失败：project_id=%s", project_id)
            raise ValueError(f"删除项目失败：停止评标任务时出错：{exc}") from exc

        result["phase"] = "waiting_workers"
        if not self._wait_for_workers_idle(project_id, timeout_seconds=wait_seconds):
            result["phase"] = "waiting_workers_timeout"
            raise ProjectDeleteBusyError(
                "该项目仍有评标任务正在停止中，为避免后台写入冲突暂未删除数据库。"
                "请稍后再次点击删除；其他项目不受影响。"
            )
        result["workers_stopped"] = True
        result["phase"] = "deleting_database"

        # Re-load project after cancel commit (new transaction).
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            orphan = self.cleanup_orphaned_project_files(db, project_id)
            return {**result, "already_deleted": True, **orphan}

        try:
            result["deleted_reports"] = self._remove_report_files(report_paths)

            # FK order: history children → history runs → scoring → rules → docs → tasks → files → project
            result["deleted_improvement_suggestions"] = (
                db.query(HistoryImprovementSuggestion)
                .filter(HistoryImprovementSuggestion.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_manual_scores"] = (
                db.query(HistoryManualScore)
                .filter(HistoryManualScore.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_run_artifacts"] = (
                db.query(EvaluationRunArtifact)
                .filter(EvaluationRunArtifact.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_history_runs"] = (
                db.query(EvaluationHistoryRun)
                .filter(EvaluationHistoryRun.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_ai_scores"] = (
                db.query(AIScoreResult)
                .filter(AIScoreResult.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_evidences"] = (
                db.query(EvidenceCandidate)
                .filter(EvidenceCandidate.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_rule_nodes"] = self._delete_rule_nodes_for_project(db, project_id)
            # Includes is_archived / legacy preserved score_items for this project.
            result["deleted_score_items"] = (
                db.query(ScoreItem)
                .filter(ScoreItem.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_structured_rules"] = (
                db.query(StructuredScoreRule)
                .filter(StructuredScoreRule.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_chunks"] = (
                db.query(DocumentChunk)
                .filter(DocumentChunk.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_parsed_documents"] = (
                db.query(ParsedDocument)
                .filter(ParsedDocument.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_outline_profiles"] = (
                db.query(DocumentOutlineProfile)
                .filter(DocumentOutlineProfile.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_chunk_confirmations"] = (
                db.query(ChunkStrategyConfirmation)
                .filter(ChunkStrategyConfirmation.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_evaluation_tasks"] = (
                db.query(EvaluationTask)
                .filter(EvaluationTask.project_id == project_id)
                .delete(synchronize_session=False)
            )
            result["deleted_uploaded_files"] = (
                db.query(UploadedFile)
                .filter(UploadedFile.project_id == project_id)
                .delete(synchronize_session=False)
            )

            db.delete(project)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("删除项目数据库失败：project_id=%s error=%s", project_id, exc)
            # Keep cancel flags so retry remains safe.
            raise ValueError(f"删除项目失败：{exc}") from exc

        result["phase"] = "cleaning_files"
        result["vector_collections_deleted"] = vector_store_service.delete_project_collections(
            project_id
        )
        dir_result = self._remove_project_directories(project_id)
        result.update(dir_result)

        from app.services.evaluation_worker_pool import evaluation_worker_pool

        evaluation_worker_pool.clear_project_cancel(project_id)

        if result.get("file_cleanup_errors"):
            result["phase"] = "completed_with_file_warnings"
            result["message"] = (
                "项目数据库记录已删除，但部分磁盘文件清理失败，可稍后重试清理残留文件。"
            )
        else:
            result["phase"] = "completed"
            result["message"] = "项目已删除"

        logger.info(
            "项目删除完成：project_id=%s cancelled_tasks=%s cancelled_history_runs=%s "
            "deleted_history_runs=%s deleted_score_items=%s deleted_files=%s "
            "vector_collections_deleted=%s file_errors=%s",
            project_id,
            result["cancelled_tasks"],
            result["cancelled_history_runs"],
            result["deleted_history_runs"],
            result["deleted_score_items"],
            result["deleted_uploaded_files"],
            result["vector_collections_deleted"],
            result.get("file_cleanup_errors"),
        )
        return result


project_delete_service = ProjectDeleteService()
