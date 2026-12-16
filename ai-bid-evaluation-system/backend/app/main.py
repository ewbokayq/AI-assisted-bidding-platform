import logging
import traceback

from app.utils.secret_redaction import install_secret_log_redaction, redact_sensitive

install_secret_log_redaction()

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import app.models  # noqa: F401
from app.api import chunks, evaluation, evidence, files, llm, outline, parse, projects, reports, score_items, structured_score_rules, tables, vector
from app.api.ai_scoring import router as ai_scoring_router
from app.api.evaluation_history import router as evaluation_history_router
from app.api.models import router as models_router
from app.api.score_rule_nodes import router as score_rule_nodes_router
from app.api.review_workbench import router as review_workbench_router
from app.api.reranker import router as reranker_router
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.migrations import run_startup_migrations
from app.models.uploaded_file import UploadedFile
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.services.model_health_service import model_health_service
from app.utils.response import success_response


logger = logging.getLogger(__name__)

for runtime_dir in settings.ensure_runtime_dirs():
    logger.info("运行时目录已就绪：%s", runtime_dir.name)

_llm_summary = settings.llm_runtime_summary()
logger.info(
    "LLM 配置：provider=%s model=%s api_configured=%s key_configured=%s timeout=%s auth_scheme=%s",
    _llm_summary["provider"],
    _llm_summary["model"],
    bool(str(_llm_summary.get("api_url") or "").strip()),
    _llm_summary["key_configured"],
    _llm_summary["timeout"],
    _llm_summary["auth_scheme"],
)

run_startup_migrations()

def recover_stale_evaluation_tasks() -> None:
    db = SessionLocal()
    try:
        # Prefer lease-based interrupt+resume via worker pool; optional hard-fail fallback.
        recovered = evaluation_workflow_service.recover_interrupted_tasks_on_startup(db)
        if recovered:
            logger.info("启动时已处理 %s 个因服务重启中断的一键评标任务", recovered)
        from app.services.evaluation_worker_pool import evaluation_worker_pool

        interrupted = evaluation_worker_pool.mark_orphaned_runs_interrupted(db)
        if interrupted:
            logger.info("启动时已将 %s 个失联评标运行标记为 interrupted 待续跑", interrupted)
    except Exception as exc:
        logger.exception("恢复一键评标任务失败：%s", exc)
    finally:
        db.close()


recover_stale_evaluation_tasks()

try:
    from app.services.evaluation_worker_pool import evaluation_worker_pool

    evaluation_worker_pool.start()
except Exception as exc:
    logger.exception("启动评标 WorkerPool 失败：%s", exc)


def log_uploaded_files_count() -> None:
    db = SessionLocal()
    try:
        count = db.query(UploadedFile).count()
        logger.info("当前 uploaded_files 表记录数量：%s", count)
    except Exception as exc:
        logger.exception("读取 uploaded_files 表记录数量失败：%s", exc)
    finally:
        db.close()


log_uploaded_files_count()

try:
    model_health_service.start_background()
except Exception as exc:
    logger.exception("启动模型健康检测失败：%s", exc)

app = FastAPI(title="AI辅助评标系统", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


def _json_error(status_code: int, code: int, message: str, error: str | None = None) -> JSONResponse:
    safe_message = redact_sensitive(message)
    safe_error = redact_sensitive(error) if error else None
    return JSONResponse(
        status_code=status_code,
        content={
            "code": code,
            "message": safe_message,
            "data": {"error": safe_error} if safe_error else None,
        },
    )


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    details = []
    for item in exc.errors():
        loc = ".".join(str(part) for part in item.get("loc", []) if part != "body")
        details.append(f"{loc}: {item.get('msg')}" if loc else str(item.get("msg")))
    error_text = redact_sensitive("; ".join(details) or str(exc))
    logger.warning("请求体验证失败：%s %s error=%s", request.method, request.url.path, error_text)
    return _json_error(400, 400, "请求参数无效", error_text)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    detail = redact_sensitive(detail)
    logger.warning("HTTP异常：%s %s status=%s detail=%s", request.method, request.url.path, exc.status_code, detail)
    return _json_error(exc.status_code, exc.status_code, detail, detail)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error(
        "未捕获异常：%s %s\n%s",
        request.method,
        request.url.path,
        traceback.format_exc(),
    )
    return _json_error(500, 500, "服务器内部错误", redact_sensitive(f"{type(exc).__name__}: {exc}"))


app.include_router(projects.router)
app.include_router(files.router)
app.include_router(llm.router)
app.include_router(parse.router)
app.include_router(tables.router)
app.include_router(chunks.router)
app.include_router(score_items.router)
app.include_router(structured_score_rules.router)
app.include_router(score_rule_nodes_router)
app.include_router(evidence.router)
app.include_router(vector.router)
app.include_router(reranker_router)
app.include_router(ai_scoring_router)
app.include_router(reports.router)
app.include_router(evaluation.router)
app.include_router(evaluation_history_router)
app.include_router(models_router)
app.include_router(outline.router)
app.include_router(review_workbench_router)


@app.get("/health")
def health_check():
    summary = settings.llm_runtime_summary()
    api_configured = bool(str(summary.get("api_url") or "").strip())
    return success_response(
        {
            "status": "ok",
            "llm_provider": summary["provider"],
            "llm_model": summary["model"],
            "llm_api_url": "",
            "llm_api_configured": api_configured,
            "llm_key_configured": summary["key_configured"],
        }
    )
