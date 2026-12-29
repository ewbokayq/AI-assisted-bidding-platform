"""Run an asymmetric comparison in the existing durable evaluation queue."""
import hashlib
import json
import logging
from datetime import datetime
from uuid import uuid4

from app.core.config import settings
from app.models import EvaluationHistoryRun as Run, EvaluationTask, Project, ScoreItem, UploadedFile
from app.services.comparison_review import review_rule, summarize
from app.services.model_registry import get_model
from app.services.project_scope import comparison_role, project_type
from app.services.evaluation_history_service import evaluation_history_service as history
from app.services.evaluation_workflow_service import WorkflowContext, evaluation_workflow_service as flow
from app.utils.json_utils import json_dumps_safe as dump
from app.workflow.lifecycle import ACTIVE, COMPARISON_PREFIX, LeaseLost, check_owner
from app.workflow.runner import execute

log = logging.getLogger(__name__)
STAGES = {
    "parse_files": "解析三组文件", "generate_chunks": "生成文档切片",
    "extract_score_rules": "提取招标评分规则", "vector_index": "建立双方证据索引",
    "compare": "逐项核对与综合评审",
}


def submit_comparison(db, project_id, tender, ours, winner, model_selection=None):
    project = db.query(Project).filter_by(id=project_id).with_for_update().first()
    if not project:
        raise ValueError("项目不存在")
    if project_type(project) != "comparison":
        raise ValueError("请在项目管理的 AI 对标分区新建项目并上传独立文件")
    groups = dict(tender=sorted(tender), ours=sorted(ours), winner=sorted(winner))
    all_ids = tender + ours + winner
    if len(set(all_ids)) != len(all_ids):
        raise ValueError("同一份文件不能重复选择或同时归属双方")
    flow.validate_workflow_files(db, project_id, tender, ours + winner)
    names = dict(db.query(UploadedFile.id, UploadedFile.saved_filename).filter(
        UploadedFile.project_id == project_id, UploadedFile.id.in_(all_ids)).all())
    if any(comparison_role(names.get(fid, "")) != role for role, ids in groups.items() for fid in ids):
        raise ValueError("文件归属与对标分组不符，请核对招标文件、我方标书和中标方标书")
    digest = hashlib.sha256(dump([project_id, groups]).encode()).hexdigest()
    scope = (COMPARISON_PREFIX + digest)[:64]
    active = db.query(Run).filter(Run.project_id == project_id, Run.selection_hash == scope,
                                  Run.status.in_(ACTIVE)).with_for_update().first()
    if active:
        return active
    task = flow.get_task_by_selection_hash(db, project_id, scope, lock=True)
    if not task:
        task = EvaluationTask(project_id=project_id, selection_hash=scope)
        db.add(task)
    task.selected_tender_file_ids = dump(tender)
    task.selected_bid_file_ids = dump(ours + winner)
    task.status, task.error_message, task.steps_json = "pending", None, "[]"
    task.context_json = dump({"chunk_modes": {str(fid): "plain" for fid in all_ids}})
    models = flow._bind_model_selection(task, model_selection)
    for category, model_id in models["manual_overrides"].items():
        spec = get_model(model_id)
        if not spec or spec.category != category or not models["effective"].get(category):
            raise ValueError("指定模型不可用或类型不符，请重新检测并选择对标模型")
    if not models["effective"].get("llm"):
        raise ValueError("暂无可用大模型，请检查对标模型状态或重新选择")
    db.flush()
    files = {role: [{"id": fid, "name": name} for fid, name in zip(ids, history._file_names(db, ids))]
             for role, ids in groups.items()}
    return history.create_at_accept(
        db, task, run_instance_id=uuid4().hex, model_selection=models,
        steps=[{"key": key, "status": "pending"} for key in STAGES],
        summary={"files": files, "model": models["effective"]["llm"], "models": models["effective"]},
    )


def execute_comparison(db, task, run, owner):
    """API restarts, timeouts and cancellation use the same lease and child processes as scoring."""
    claim = (run.id, owner)
    context = WorkflowContext(run.project_id, json.loads(run.tender_file_ids_json),
                              json.loads(run.bid_file_ids_json), run.selection_hash, task.id,
                              json.loads(run.frozen_model_selection_json), claim)
    steps = json.loads(run.steps_json)
    task.status = "running"
    for index, step in enumerate(steps):
        if step["status"] == "success":
            continue
        key = step["key"]
        check_owner(db.connection(), *claim)
        run.current_step_key = key
        run.phase_message = STAGES[key]
        run.progress_percent = index * 10
        db.commit()
        try:
            if key == "compare":
                result = execute(key, context, settings.EVALUATION_STEP_TIMEOUT_IMPROVEMENT_SUGGESTIONS)
            else:
                result = flow._run_step_with_timeout(key, context)
        except LeaseLost:
            raise
        except Exception as exc:
            log.warning("对标步骤失败 run=%s step=%s type=%s", claim[0], key, type(exc).__name__)
            check_owner(db.connection(), *claim)
            run.status = task.status = "failed"
            run.error_message = f"{STAGES[key]}失败，请核实源文件和模型服务后重试"
            if key == "extract_score_rules":
                run.error_message = "评分规则提取失败，请检查表头、分值列、扫描件文字识别及模型服务"
            if isinstance(exc, TimeoutError):
                run.error_message = f"{STAGES[key]}超时，已保留本次已完成的结果"
            break
        check_owner(db.connection(), *claim)
        step["status"] = "success"
        if key == "extract_score_rules":
            step["warnings"] = result["result"].get("quality_warnings", [])
        run.steps_json = dump(steps)
        if key == "compare":
            run.status = result["status"]
            run.phase_message = result["message"]
            run.progress_percent = 100
            # Keep comparison tasks out of legacy completed-score backfills.
            task.status = "compared"
        else:
            db.commit()
    run.finished_at = datetime.now()
    run.worker_id = run.lease_expires_at = None
    db.commit()


def compare_rules(db, context):
    run = db.get(Run, context.claim[0])
    files = json.loads(run.summary_json)["files"]
    sides = {key: [f["id"] for f in files[key]] for key in ("ours", "winner")}
    rules = db.query(ScoreItem).filter(
        ScoreItem.project_id == context.project_id, ScoreItem.selection_hash == context.selection_hash,
        ScoreItem.file_id.in_(context.tender_file_ids), ScoreItem.live_clause(),
    ).order_by(ScoreItem.item_index, ScoreItem.id).all()
    if not rules:
        raise ValueError("本次对标没有可用评分规则")
    # A reclaimed lease resumes at the last published batch. No mixed-run results.
    result = json.loads(run.results_snapshot_json or "{}")
    rows = result.setdefault("rows", [])
    result["warnings"] = [w for s in json.loads(run.steps_json) for w in s.get("warnings", [])]
    total = len(rules)
    # This session belongs solely to the comparison step subprocess. Avoid
    # reloading every rule and the entire result snapshot on each progress tick.
    db.expire_on_commit = False
    for n, rule in enumerate(rules[len(rows):], len(rows) + 1):
        rows.append(review_rule(db, rule, sides))
        run.phase_message = f"逐项对标 {n} / {total}" if n < total else "正在生成综合评审"
        run.progress_percent = 40 + 55 * n // total
        if n % 5 == 0 or n == total:
            run.results_snapshot_json = dump(result)
        db.commit()
    summary, incomplete = summarize(rows)
    result["summary"] = summary
    run.results_snapshot_json = dump(result)
    db.commit()
    failures = sum(bool(row.get("error")) for row in rows)
    partial = failures or incomplete
    message = f"已核对 {total} 条规则"
    if failures:
        message += f"，其中 {failures} 条分析失败"
    if incomplete:
        message += "，综合评审未完整生成"
    status = "partial_failed" if partial else "completed"
    return {"status": "failed" if failures == total else status, "message": message}
