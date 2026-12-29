"""One OS process per leased step so cancellation stops even a blocked SDK."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from app.core.config import settings
from app.core.database import SessionLocal
from app.workflow.lifecycle import check_owner, LeaseLost

RESOURCES = {
    "parse_files": "parse", "vector_index": "embedding", "reranker_search": "reranker",
    "compare": "llm", "ai_score": "llm", "extract_score_rules": "llm", "generate_report": "llm",
    "improvement_suggestions": "llm", "recognize_outline": "llm",
}


def _stop(process):
    if process.poll() is None:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
    process.wait()


def supervise(process, deadline, claim, stopping):
    try:
        while True:
            left = deadline - monotonic() if deadline is not None else 1.0
            if left <= 0:
                raise TimeoutError("工作流步骤已超过时限，已停止本地执行进程")
            try:
                return process.wait(timeout=min(left, 1.0))
            except subprocess.TimeoutExpired:
                if deadline is not None and monotonic() >= deadline:
                    continue
                if stopping.is_set():
                    raise LeaseLost("工作进程正在关闭")
                with SessionLocal() as db:
                    check_owner(db.connection(), *claim, lock=False)
    finally:
        _stop(process)


def execute(step, context, timeout):
    from app.services.evaluation_worker_pool import evaluation_worker_pool as pool
    from app.services.evaluation_workflow_service import WorkflowPauseSignal, WorkflowStepError

    deadline = monotonic() + timeout if timeout else None
    resource = RESOURCES.get(step)
    if resource:
        while True:
            if pool._stop.is_set():
                raise LeaseLost("工作进程正在关闭")
            left = deadline - monotonic() if deadline is not None else 1.0
            if left <= 0:
                raise TimeoutError("等待评标资源超时")
            if pool.resources.acquire(resource, timeout=min(left, 1.0)):
                break
            with SessionLocal() as db:
                check_owner(db.connection(), *context.claim, lock=False)
    try:
        if pool._stop.is_set():
            raise LeaseLost("工作进程正在关闭")
        with TemporaryDirectory(prefix="bid-step-") as folder:
            request = Path(folder) / "request.json"
            response = Path(folder) / "response.json"
            request.write_text(json.dumps([step, asdict(context)]), encoding="utf-8")
            process = subprocess.Popen(
                [sys.executable, "-m", "app.workflow.step", str(request), str(response)],
                cwd=settings.backend_root, start_new_session=os.name == "posix",
            )
            code = supervise(process, deadline, context.claim, pool._stop)
            if code or not response.exists():
                raise WorkflowStepError(f"评标步骤进程异常退出 ({code})")
            result = json.loads(response.read_text(encoding="utf-8"))
            if result["status"] == "pause":
                raise WorkflowPauseSignal(result["message"], result=result["data"])
            if result["status"] == "error":
                raise WorkflowStepError(result["message"], error_detail=result["data"])
            return result["data"]
    finally:
        if resource:
            pool.resources.release(resource)
