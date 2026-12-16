"""Model catalog, health, and selection APIs."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.evaluation_task import EvaluationTask
from app.models.project import Project
from app.services.model_health_service import model_health_service
from app.services.model_selection_service import model_selection_service
from app.utils.response import error_response, success_response


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/models", tags=["models"])


class ModelSelectionPayload(BaseModel):
    selected: dict[str, str | None] = Field(default_factory=dict)
    sources: dict[str, str] = Field(default_factory=dict)
    manual_overrides: dict[str, str] = Field(default_factory=dict)
    reset_to_default: bool = False


class HealthRecheckRequest(BaseModel):
    model_ids: list[str] | None = None


def _resolve_selection_from_request(body: ModelSelectionPayload | None) -> dict[str, Any]:
    health_map = model_health_service.get_all()
    if body is None or body.reset_to_default:
        return model_selection_service.build_default_selection(health_map)
    return model_selection_service.build_default_selection(
        health_map,
        manual_overrides=body.manual_overrides
        or {
            category: model_id
            for category, model_id in (body.selected or {}).items()
            if model_id and (body.sources or {}).get(category) == "manual"
        },
    )


@router.get("/catalog")
def get_model_catalog(selection: str | None = None):
    """Return all models grouped by category with live health + default selection."""
    model_health_service.ensure_initial_states()
    health_map = model_health_service.get_all()
    current = model_selection_service.build_default_selection(health_map)
    payload = model_selection_service.catalog_with_selection(health_map, current)
    payload["health"] = health_map
    return success_response(payload)


@router.post("/health/recheck")
def recheck_model_health(body: HealthRecheckRequest | None = None):
    states = model_health_service.recheck(body.model_ids if body else None)
    health_map = states
    selection = model_selection_service.build_default_selection(health_map)
    catalog = model_selection_service.catalog_with_selection(health_map, selection)
    catalog["health"] = health_map
    return success_response(catalog, message="健康检测已完成")


@router.post("/selection/preview")
def preview_model_selection(body: ModelSelectionPayload):
    selection = _resolve_selection_from_request(body)
    health_map = model_health_service.get_all()
    catalog = model_selection_service.catalog_with_selection(health_map, selection)
    catalog["health"] = health_map
    return success_response(catalog)


@router.get("/project/{project_id}/selection")
def get_project_model_selection(
    project_id: int,
    tender_file_ids: str | None = None,
    bid_file_ids: str | None = None,
    db: Session = Depends(get_db),
):
    from app.services.evaluation_workflow_service import evaluation_workflow_service

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    model_health_service.ensure_initial_states()
    health_map = model_health_service.get_all()
    selection = model_selection_service.build_default_selection(health_map)

    tender_ids = [int(x) for x in tender_file_ids.split(",") if x.strip()] if tender_file_ids else []
    bid_ids = [int(x) for x in bid_file_ids.split(",") if x.strip()] if bid_file_ids else []
    if tender_ids and bid_ids:
        task_state = evaluation_workflow_service.get_task_state(db, project_id, tender_ids, bid_ids)
        bound = (task_state.get("context") or {}).get("model_selection")
        if isinstance(bound, dict) and bound.get("selected"):
            selection = bound

    catalog = model_selection_service.catalog_with_selection(health_map, selection)
    catalog["health"] = health_map
    return success_response(catalog)


@router.put("/project/{project_id}/selection")
def put_project_model_selection(
    project_id: int,
    body: ModelSelectionPayload,
    tender_file_ids: str | None = None,
    bid_file_ids: str | None = None,
    db: Session = Depends(get_db),
):
    """Persist draft selection onto the current evaluation task context (if any)."""
    import json

    from app.services.evaluation_workflow_service import evaluation_workflow_service

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    selection = _resolve_selection_from_request(body)
    health_map = model_health_service.get_all()
    selected_llm = (selection.get("selected") or {}).get("llm")
    healthy_llm = [
        mid
        for mid, state in health_map.items()
        if (state or {}).get("category") == "llm" and state.get("status") == "healthy"
    ]
    if not selected_llm and not healthy_llm and not body.reset_to_default:
        return error_response(
            "当前没有可用的大语言模型",
            code=400,
            status_code=400,
            data={"selection": selection, "health": health_map},
        )

    tender_ids = [int(x) for x in tender_file_ids.split(",") if x.strip()] if tender_file_ids else []
    bid_ids = [int(x) for x in bid_file_ids.split(",") if x.strip()] if bid_file_ids else []
    if tender_ids and bid_ids:
        selection_hash = evaluation_workflow_service.compute_selection_hash(
            project_id, tender_ids, bid_ids
        )
        task = (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.project_id == project_id,
                EvaluationTask.selection_hash == selection_hash,
            )
            .first()
        )
        if task and task.status != "running":
            context = evaluation_workflow_service._load_task_context(task)
            context["model_selection_draft"] = selection
            task.context_json = json.dumps(context, ensure_ascii=False)
            db.commit()

    catalog = model_selection_service.catalog_with_selection(health_map, selection)
    catalog["health"] = health_map
    return success_response(catalog, message="模型选择已更新")
