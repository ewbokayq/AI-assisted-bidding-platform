"""Child entry point. Do not import app.main or start another scheduler."""
import json
from pathlib import Path
import sys

from app.utils.secret_redaction import install_secret_log_redaction

install_secret_log_redaction()

from app.core.database import SessionLocal
from app.services.evaluation_workflow_service import (
    WorkflowContext, WorkflowPauseSignal, evaluation_workflow_service,
)
from app.workflow.lifecycle import check_owner, guard_commits


def main(request, response):
    step, payload = json.loads(request.read_text(encoding="utf-8"))
    context = WorkflowContext(**payload)
    if not context.claim:
        raise RuntimeError("缺少执行租约")
    guard_commits(SessionLocal, context.claim)
    try:
        with SessionLocal() as db:
            check_owner(db.connection(), *context.claim, lock=False)
        data = evaluation_workflow_service.execute_step(step, context)
        result = {"status": "ok", "data": data}
    except WorkflowPauseSignal as exc:
        result = {"status": "pause", "message": str(exc), "data": exc.result}
    except Exception as exc:
        result = {"status": "error", "message": str(exc), "data": getattr(exc, "error_detail", None)}
    response.write_text(json.dumps(result, default=str), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
