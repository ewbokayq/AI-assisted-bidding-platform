"""Durable execution identity. Transaction boundaries belong to the caller."""
from datetime import datetime
import uuid

from sqlalchemy import select
from app.models import EvaluationHistoryRun as Run

ACTIVE = {"queued", "running", "awaiting_confirmation", "interrupted"}
TERMINAL = {"completed", "partial_failed", "failed", "cancelled"}


class LeaseLost(RuntimeError):
    pass


def check_owner(connection, run_id, owner, *, lock=True):
    stmt = select(Run.id).where(
        Run.id == run_id, Run.worker_id == owner, Run.status == "running",
        Run.lease_expires_at > datetime.now(),
    )
    if connection.execute(stmt.with_for_update() if lock else stmt).scalar() is None:
        raise LeaseLost("任务已取消或租约已移交")


def cancel_active(db, task):
    rows = db.query(Run).filter(
        Run.source_evaluation_task_id == task.id, Run.status.in_(ACTIVE),
    ).with_for_update().all()
    for row in rows:
        row.status = "cancelled"
        row.phase_message = "流程已重置"
        row.finished_at = datetime.now()
        row.pending_action = row.worker_id = row.lease_expires_at = None


def next_attempt(context, *, keep_upstream):
    previous = context.get("history_run_id")
    for key in ("history_snapshot_at", "history_run_id", "ai_score_progress",
                "improvement_progress", "excel_name", "word_name", "excel_path",
                "word_path", "ai_report_status", "parent_history_run_id"):
        context.pop(key, None)
    if keep_upstream:
        context["parent_history_run_id"] = previous
    else:
        for key in ("chunk_modes", "chunk_versions", "confirmation_id"):
            context.pop(key, None)
    context["run_instance_id"] = str(uuid.uuid4())
    context["run_started_at"] = datetime.now().isoformat()
    return context


def guard_commits(target, claim):
    """Serialize final writes with cancellation and reassignment, even in nested services."""
    from sqlalchemy import event

    @event.listens_for(target, "before_commit")
    def guard(session):
        check_owner(session.connection(), *claim)
