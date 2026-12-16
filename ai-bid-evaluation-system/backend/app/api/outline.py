import json
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.chunk_strategy_confirmation import ChunkStrategyConfirmation
from app.models.evaluation_task import EvaluationTask
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.schemas.outline import (
    OutlineConfirmAllRequest,
    OutlineConfirmRequest,
    OutlineEstimateRequest,
    OutlineFileChunkStrategyRequest,
    OutlineFileRulesRequest,
    OutlineRebuildRequest,
)
from app.services.chunk_service import chunk_service
from app.services.chunk_strategy_service import chunk_strategy_service
from app.services.document_outline_service import document_outline_service
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.utils.json_utils import json_dumps_safe
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/outline", tags=["outline"])


def _parse_json_text(raw: str | None, fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _task_or_error(db: Session, task_id: int) -> EvaluationTask | None:
    return db.query(EvaluationTask).filter(EvaluationTask.id == task_id).first()


def _load_file_map(db: Session, file_ids: list[int]) -> dict[int, UploadedFile]:
    if not file_ids:
        return {}
    return {
        item.id: item
        for item in db.query(UploadedFile).filter(UploadedFile.id.in_(file_ids)).all()
    }


def _serialize_profiles_for_task(db: Session, task_id: int) -> list[dict]:
    profiles = document_outline_service.list_profiles_by_task(db, task_id)
    file_ids = [profile.file_id for profile in profiles]
    file_map = _load_file_map(db, file_ids)
    return [
        document_outline_service.serialize_profile(profile, uploaded_file=file_map.get(profile.file_id))
        for profile in profiles
    ]


def _profile_or_error(db: Session, task_id: int, file_id: int):
    profile = document_outline_service.get_profile_by_task_file(db, task_id, file_id)
    if not profile:
        return None, None, error_response("未找到该文件的大纲识别结果", code=404, status_code=404)
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    serialized = document_outline_service.serialize_profile(profile, uploaded_file=uploaded_file)
    return profile, uploaded_file, serialized


def _estimate_for_profiles(
    profiles: list[dict],
    level_rules: list[dict],
) -> dict:
    by_level: dict[int, dict] = {}
    for profile in profiles:
        outline_nodes = profile.get("outline_tree") or []
        file_estimates = chunk_strategy_service.estimate_by_level_rules(
            outline_nodes,
            level_rules,
            chunk_service.MAX_CHUNK_LENGTH,
        )
        for level_index, item in file_estimates.items():
            current = by_level.get(level_index)
            if not current:
                current = {
                    "level_index": level_index,
                    "pattern_key": item["pattern_key"],
                    "label": item["label"],
                    "estimated_chunk_count": 0,
                    "section_count": 0,
                }
                by_level[level_index] = current
            current["estimated_chunk_count"] += int(item.get("estimated_chunk_count") or 0)
            current["section_count"] += int(item.get("section_count") or 0)
    return by_level


def _build_file_preview(
    profile: dict,
    level_rules: list[dict],
    selected_chunk_level: int,
) -> dict:
    pattern_key = chunk_strategy_service.selected_pattern_key(level_rules, selected_chunk_level)
    label = ""
    for rule in level_rules:
        if int(rule.get("level_index") or 0) == int(selected_chunk_level):
            label = str(rule.get("label") or rule.get("pattern_key") or "")
            break
    outline_nodes = profile.get("outline_tree") or []
    sections = []
    if pattern_key:
        sections = chunk_strategy_service.section_preview_for_level(
            outline_nodes,
            pattern_key,
            chunk_service.MAX_CHUNK_LENGTH,
            level_rules,
            selected_chunk_level,
        )
    file_chunk = sum(int(item["estimated_chunk_count"]) for item in sections)
    return {
        "file_id": profile.get("file_id"),
        "file_name": profile.get("file_name"),
        "file_type": profile.get("file_type"),
        "level_index": int(selected_chunk_level),
        "pattern_key": pattern_key,
        "label": label,
        "estimated_chunk_count": file_chunk,
        "section_count": len(sections),
        "sections": sections,
        "max_chunk_length": chunk_service.MAX_CHUNK_LENGTH,
        "includes_fallback_section": any(item.get("is_fallback_section") for item in sections),
    }


def _build_file_strategy_summary(
    profile_payload: dict,
    *,
    level_rules: list[dict],
    selected_chunk_level: int,
    preview: dict | None = None,
) -> dict:
    """确认记录中只保存摘要，完整 preview 留在 document_outline_profiles.preview_result_json。"""
    preview = preview or {}
    return {
        "file_id": profile_payload.get("file_id"),
        "file_name": profile_payload.get("file_name"),
        "file_type": profile_payload.get("file_type"),
        "level_rules": level_rules,
        "selected_chunk_level": int(selected_chunk_level),
        "estimated_chunk_count": int(preview.get("estimated_chunk_count") or 0),
        "section_count": int(preview.get("section_count") or 0),
        "includes_fallback_section": bool(preview.get("includes_fallback_section")),
        "max_chunk_length": int(preview.get("max_chunk_length") or chunk_service.MAX_CHUNK_LENGTH),
    }


def _build_selected_preview(
    profiles: list[dict],
    level_rules: list[dict],
    selected_chunk_level: int,
) -> dict:
    files: list[dict] = []
    total_chunk = 0
    total_section = 0
    pattern_key = chunk_strategy_service.selected_pattern_key(level_rules, selected_chunk_level)
    label = ""
    for rule in level_rules:
        if int(rule.get("level_index") or 0) == int(selected_chunk_level):
            label = str(rule.get("label") or rule.get("pattern_key") or "")
            break
    for profile in profiles:
        preview = _build_file_preview(profile, level_rules, selected_chunk_level)
        if not preview.get("sections"):
            continue
        files.append(preview)
        total_chunk += int(preview.get("estimated_chunk_count") or 0)
        total_section += int(preview.get("section_count") or 0)
    return {
        "level_index": int(selected_chunk_level),
        "pattern_key": pattern_key,
        "label": label,
        "estimated_chunk_count": total_chunk,
        "section_count": total_section,
        "files": files,
    }


def _collect_unconfirmed_bid_files(db: Session, task: EvaluationTask) -> list[dict]:
    pending: list[dict] = []
    for file_id in evaluation_workflow_service.files_requiring_outline(task):
        profile = document_outline_service.get_profile_by_task_file(db, task.id, file_id)
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        file_name = uploaded_file.original_filename if uploaded_file else f"文件#{file_id}"
        if not profile:
            pending.append({"file_id": file_id, "file_name": file_name, "reason": "未识别大纲"})
            continue
        if not profile.outline_rules_confirmed:
            pending.append({"file_id": file_id, "file_name": file_name, "reason": "未确认标题层级规则"})
            continue
        if not profile.chunk_strategy_confirmed:
            pending.append({"file_id": file_id, "file_name": file_name, "reason": "未确认切片策略"})
            continue
    return pending


@router.get("/task/{task_id}")
def get_task_outline(task_id: int, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    serialized_profiles = _serialize_profiles_for_task(db, task_id)
    confirmation = (
        db.query(ChunkStrategyConfirmation)
        .filter(
            ChunkStrategyConfirmation.evaluation_task_id == task_id,
            ChunkStrategyConfirmation.status == "confirmed",
        )
        .order_by(ChunkStrategyConfirmation.confirmed_at.desc(), ChunkStrategyConfirmation.update_time.desc())
        .first()
    )
    confirmation_payload = None
    if confirmation:
        confirmation_payload = {
            "id": confirmation.id,
            "selected_chunk_level": confirmation.selected_chunk_level,
            "level_rules": _parse_json_text(confirmation.level_rules_json, []),
            "applies_to_file_ids": _parse_json_text(confirmation.applies_to_file_ids_json, []),
            "estimated_chunk_count": _parse_json_text(confirmation.estimated_chunk_count_json, {}),
            "confirmed_by": confirmation.confirmed_by,
            "confirmed_at": confirmation.confirmed_at.isoformat() if confirmation.confirmed_at else None,
            "status": confirmation.status,
        }
    _, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
    pending_files = _collect_unconfirmed_bid_files(db, task)
    return success_response(
        {
            "task_id": task.id,
            "project_id": task.project_id,
            "selection_hash": task.selection_hash,
            "profiles": serialized_profiles,
            "bid_file_ids": bid_ids,
            "confirmation": confirmation_payload,
            "pending_files": pending_files,
            "all_bid_files_confirmed": not pending_files,
            "pending_action": task.pending_action,
            "task_status": task.status,
            "title_format_options": document_outline_service.title_format_options(),
        }
    )


@router.get("/task/{task_id}/files")
def list_task_outline_files(task_id: int, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
    serialized_profiles = _serialize_profiles_for_task(db, task_id)
    profile_map = {int(item["file_id"]): item for item in serialized_profiles}
    files: list[dict] = []
    for file_id in list(dict.fromkeys(tender_ids + bid_ids)):
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        profile_payload = profile_map.get(file_id)
        files.append(
            {
                "file_id": file_id,
                "file_name": uploaded_file.original_filename if uploaded_file else f"文件#{file_id}",
                "file_type": uploaded_file.file_type if uploaded_file else None,
                "requires_confirmation": file_id in evaluation_workflow_service.files_requiring_outline(task),
                "confirmation_status": profile_payload.get("confirmation_status") if profile_payload else "not_configured",
                "outline_rules_confirmed": bool(profile_payload and profile_payload.get("outline_rules_confirmed")),
                "chunk_strategy_confirmed": bool(profile_payload and profile_payload.get("chunk_strategy_confirmed")),
                "selected_chunk_level": profile_payload.get("selected_chunk_level") if profile_payload else None,
                "level_rules": profile_payload.get("level_rules") if profile_payload else [],
                "preview_result": profile_payload.get("preview_result") if profile_payload else None,
            }
        )
    pending_files = _collect_unconfirmed_bid_files(db, task)
    return success_response(
        {
            "task_id": task_id,
            "files": files,
            "pending_files": pending_files,
            "all_bid_files_confirmed": not pending_files,
        }
    )


@router.get("/task/{task_id}/file/{file_id}")
def get_task_file_outline(task_id: int, file_id: int, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profile, uploaded_file, serialized = _profile_or_error(db, task_id, file_id)
    if profile is None:
        return serialized
    return success_response(
        {
            "task_id": task_id,
            "profile": serialized,
            "title_format_options": document_outline_service.title_format_options(),
        }
    )


@router.get("/title-formats")
def list_title_formats():
    return success_response(document_outline_service.title_format_options())


@router.post("/recognize/task/{task_id}")
def recognize_outline(task_id: int, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
    file_ids = list(dict.fromkeys(tender_ids + bid_ids))
    if not file_ids:
        return error_response("任务未绑定评标文件组合", code=400, status_code=400)
    profiles: list[dict] = []
    for current_file_id in file_ids:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == current_file_id).first()
        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == current_file_id).first()
        if not uploaded_file or not parsed_document or parsed_document.parse_status != "success":
            return error_response("存在未解析成功的文件，无法识别大纲", code=400, status_code=400)
        payload = document_outline_service.recognize_for_task_file(db, task, uploaded_file, parsed_document)
        profiles.append(payload)
    db.commit()
    return success_response(
        {
            "task_id": task_id,
            "profile_count": len(profiles),
            "profiles": profiles,
            "title_format_options": document_outline_service.title_format_options(),
        },
        message="大纲识别完成",
    )


@router.post("/task/{task_id}/file/{file_id}/rules")
def save_file_outline_rules(
    task_id: int,
    file_id: int,
    body: OutlineFileRulesRequest,
    db: Session = Depends(get_db),
):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profile, uploaded_file, serialized = _profile_or_error(db, task_id, file_id)
    if profile is None:
        return serialized
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, [])
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    payload = document_outline_service.save_file_level_rules(
        db,
        profile,
        level_rules,
        uploaded_file=uploaded_file,
    )
    db.commit()
    return success_response(
        {
            "task_id": task_id,
            "file_id": file_id,
            "profile": payload,
            "level_rules": level_rules,
        },
        message="已保存规则并重新生成当前文件大纲",
    )


@router.post("/task/{task_id}/file/{file_id}/confirm-rules")
def confirm_file_outline_rules(
    task_id: int,
    file_id: int,
    body: OutlineFileRulesRequest,
    db: Session = Depends(get_db),
):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profile, uploaded_file, serialized = _profile_or_error(db, task_id, file_id)
    if profile is None:
        return serialized
    fallback_rules = serialized.get("default_level_rules") or []
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, fallback_rules)
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    document_outline_service.confirm_file_outline_rules(db, profile, level_rules)
    db.commit()
    serialized = document_outline_service.serialize_profile(profile, uploaded_file=uploaded_file)
    return success_response(
        {
            "task_id": task_id,
            "file_id": file_id,
            "profile": serialized,
            "level_rules": level_rules,
        },
        message="已确认当前文件标题层级规则",
    )


@router.post("/task/{task_id}/file/{file_id}/preview")
def preview_file_chunks(
    task_id: int,
    file_id: int,
    body: OutlineFileChunkStrategyRequest,
    db: Session = Depends(get_db),
):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profile, _, serialized = _profile_or_error(db, task_id, file_id)
    if profile is None:
        return serialized
    if not serialized.get("outline_rules_confirmed"):
        return error_response("请先确认当前文件的标题层级规则", code=400, status_code=400)
    fallback_rules = serialized.get("default_level_rules") or []
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, fallback_rules)
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    selected_chunk_level = int(body.selected_chunk_level or 1)
    by_level = _estimate_for_profiles([serialized], level_rules)
    if selected_chunk_level not in by_level:
        return error_response("所选切片层级无对应标题模式", code=400, status_code=400)
    preview = _build_file_preview(serialized, level_rules, selected_chunk_level)
    return success_response(
        {
            "task_id": task_id,
            "file_id": file_id,
            "level_rules": level_rules,
            "selected_chunk_level": selected_chunk_level,
            "by_level": by_level,
            "preview": preview,
        }
    )


@router.post("/task/{task_id}/file/{file_id}/chunk-strategy")
def save_file_chunk_strategy(
    task_id: int,
    file_id: int,
    body: OutlineFileChunkStrategyRequest,
    db: Session = Depends(get_db),
):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profile, uploaded_file, serialized = _profile_or_error(db, task_id, file_id)
    if profile is None:
        return serialized
    if not serialized.get("outline_rules_confirmed"):
        return error_response("请先确认当前文件的标题层级规则", code=400, status_code=400)
    fallback_rules = serialized.get("default_level_rules") or []
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, fallback_rules)
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    selected_chunk_level = int(body.selected_chunk_level or 1)
    by_level = _estimate_for_profiles([serialized], level_rules)
    if selected_chunk_level not in by_level:
        return error_response("所选切片层级无对应标题模式", code=400, status_code=400)
    preview = _build_file_preview(serialized, level_rules, selected_chunk_level)
    document_outline_service.save_file_chunk_strategy(
        db,
        profile,
        level_rules=level_rules,
        selected_chunk_level=selected_chunk_level,
        preview_result=preview,
    )
    db.commit()
    serialized = document_outline_service.serialize_profile(profile, uploaded_file=uploaded_file)
    return success_response(
        {
            "task_id": task_id,
            "file_id": file_id,
            "profile": serialized,
            "level_rules": level_rules,
            "selected_chunk_level": selected_chunk_level,
            "preview": preview,
        },
        message="已确认当前文件切片策略",
    )


@router.post("/task/{task_id}/confirm-all")
def confirm_all_outline_strategies(
    task_id: int,
    body: OutlineConfirmAllRequest,
    db: Session = Depends(get_db),
):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    pending_files = _collect_unconfirmed_bid_files(db, task)
    if pending_files:
        return error_response(
            "以下投标文件尚未完成大纲与切片策略确认",
            code=400,
            status_code=400,
            data={"pending_files": pending_files},
        )

    tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
    all_file_ids = list(dict.fromkeys(tender_ids + bid_ids))
    serialized_profiles = _serialize_profiles_for_task(db, task_id)
    profile_map = {int(item["file_id"]): item for item in serialized_profiles}
    file_strategies: dict[str, dict] = {}
    aggregate_by_level: dict[int, dict] = {}

    for current_file_id in all_file_ids:
        profile_payload = profile_map.get(current_file_id)
        if not profile_payload:
            continue
        level_rules = profile_payload.get("level_rules") or profile_payload.get("default_level_rules") or []
        selected_chunk_level = int(
            profile_payload.get("selected_chunk_level") or profile_payload.get("default_chunk_level") or 1
        )
        if current_file_id in bid_ids and not profile_payload.get("chunk_strategy_confirmed"):
            continue
        preview = profile_payload.get("preview_result") or _build_file_preview(
            profile_payload,
            level_rules,
            selected_chunk_level,
        )
        file_strategies[str(current_file_id)] = _build_file_strategy_summary(
            profile_payload,
            level_rules=level_rules,
            selected_chunk_level=selected_chunk_level,
            preview=preview,
        )
        file_by_level = _estimate_for_profiles([profile_payload], level_rules)
        for level_index, item in file_by_level.items():
            current = aggregate_by_level.get(level_index)
            if not current:
                aggregate_by_level[level_index] = dict(item)
            else:
                current["estimated_chunk_count"] += int(item.get("estimated_chunk_count") or 0)
                current["section_count"] += int(item.get("section_count") or 0)

    if not file_strategies:
        return error_response("没有可确认的文件策略", code=400, status_code=400)

    first_bid = next((profile_map[fid] for fid in bid_ids if fid in profile_map), None)
    first_rules = (first_bid or {}).get("level_rules") or []
    first_level = int((first_bid or {}).get("selected_chunk_level") or 1)

    (
        db.query(ChunkStrategyConfirmation)
        .filter(
            ChunkStrategyConfirmation.evaluation_task_id == task_id,
            ChunkStrategyConfirmation.selection_hash == (task.selection_hash or ""),
            ChunkStrategyConfirmation.status == "confirmed",
        )
        .update({"status": "superseded"}, synchronize_session=False)
    )
    confirmation = ChunkStrategyConfirmation(
        project_id=task.project_id,
        evaluation_task_id=task.id,
        selection_hash=task.selection_hash or "",
        applies_to_file_ids_json=json_dumps_safe(all_file_ids),
        level_rules_json=json_dumps_safe(first_rules),
        selected_chunk_level=first_level,
        estimated_chunk_count_json=json_dumps_safe(
            {
                "by_level": aggregate_by_level,
                "file_strategies": file_strategies,
            }
        ),
        status="confirmed",
        confirmed_by=body.confirmed_by or "user",
        confirmed_at=datetime.now(),
    )
    db.add(confirmation)
    db.flush()
    evaluation_workflow_service.mark_outline_confirmation(db, task, confirmation)
    db.commit()
    return success_response(
        {
            "task_id": task_id,
            "confirmation_id": confirmation.id,
            "file_strategies": file_strategies,
            "pending_files": [],
            "all_bid_files_confirmed": True,
        },
        message="所有投标文件大纲与切片策略已确认",
    )


@router.post("/task/{task_id}/rebuild")
def rebuild_outline(task_id: int, body: OutlineRebuildRequest, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    profiles = document_outline_service.list_profiles_by_task(db, task_id)
    if not profiles:
        return error_response("请先完成文档大纲识别", code=400, status_code=400)
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, [])
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    include_ids = set(int(item) for item in (body.applies_to_file_ids or []))
    file_ids = [profile.file_id for profile in profiles]
    file_map = _load_file_map(db, file_ids)
    rebuilt_profiles: list[dict] = []
    for profile in profiles:
        if include_ids and profile.file_id not in include_ids:
            rebuilt_profiles.append(
                document_outline_service.serialize_profile(
                    profile, uploaded_file=file_map.get(profile.file_id)
                )
            )
            continue
        payload = document_outline_service.rebuild_outline_with_rules(
            db,
            profile,
            level_rules,
            uploaded_file=file_map.get(profile.file_id),
        )
        rebuilt_profiles.append(payload)
    db.commit()
    return success_response(
        {
            "task_id": task_id,
            "level_rules": level_rules,
            "profiles": rebuilt_profiles,
            "title_format_options": document_outline_service.title_format_options(),
        },
        message="已按新规则重新生成大纲",
    )


@router.post("/task/{task_id}/estimate")
def estimate_chunks(task_id: int, body: OutlineEstimateRequest, db: Session = Depends(get_db)):
    task = _task_or_error(db, task_id)
    if not task:
        return error_response("评标任务不存在", code=404, status_code=404)
    serialized_profiles = _serialize_profiles_for_task(db, task_id)
    if body.applies_to_file_ids:
        include_ids = set(body.applies_to_file_ids)
        serialized_profiles = [item for item in serialized_profiles if int(item["file_id"]) in include_ids]
    if not serialized_profiles:
        return error_response("未找到可估算的大纲识别结果", code=400, status_code=400)
    fallback_rules = serialized_profiles[0].get("default_level_rules") or []
    level_rules = chunk_strategy_service.normalize_level_rules(body.level_rules, fallback_rules)
    if not level_rules:
        return error_response("请至少配置1条标题层级规则", code=400, status_code=400)
    by_level = _estimate_for_profiles(serialized_profiles, level_rules)
    selected_key = int(body.selected_chunk_level or 1)
    selected = by_level.get(selected_key, {"estimated_chunk_count": 0, "section_count": 0})
    selected_preview = _build_selected_preview(serialized_profiles, level_rules, selected_key)
    return success_response(
        {
            "task_id": task_id,
            "level_rules": level_rules,
            "by_level": by_level,
            "selected_chunk_level": selected_key,
            "selected_estimated_chunk_count": int(selected.get("estimated_chunk_count") or 0),
            "selected_preview": selected_preview,
        }
    )


@router.post("/task/{task_id}/confirm")
def confirm_strategy(task_id: int, body: OutlineConfirmRequest, db: Session = Depends(get_db)):
    return confirm_all_outline_strategies(
        task_id,
        OutlineConfirmAllRequest(confirmed_by=body.confirmed_by),
        db,
    )
