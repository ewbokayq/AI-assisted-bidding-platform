"""Resolve and persist per-task model selections."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from app.services.model_registry import (
    CATEGORY_DOCUMENT_PARSE,
    CATEGORY_EMBEDDING,
    CATEGORY_LABELS,
    CATEGORY_LLM,
    CATEGORY_RERANKER,
    DEFAULT_PRIORITY,
    get_model,
    list_models_by_category,
    normalize_display_name,
)


ALL_CATEGORIES = (
    CATEGORY_LLM,
    CATEGORY_DOCUMENT_PARSE,
    CATEGORY_EMBEDDING,
    CATEGORY_RERANKER,
)


class ModelSelectionService:
    def build_default_selection(
        self,
        health_map: dict[str, dict[str, Any]] | None = None,
        *,
        manual_overrides: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        health_map = health_map or {}
        manual_overrides = manual_overrides or {}
        selected: dict[str, str | None] = {}
        sources: dict[str, str] = {}
        unavailable: dict[str, str] = {}

        for category in ALL_CATEGORIES:
            override_id = (manual_overrides.get(category) or "").strip() or None
            if override_id:
                override_health = health_map.get(override_id) or {}
                override_status = override_health.get("status", "unknown")
                if override_status == "healthy":
                    selected[category] = override_id
                    sources[category] = "manual"
                    continue
                unavailable[category] = (
                    f"手动指定模型 {override_id} 当前不可用："
                    f"{override_health.get('reason') or override_status}"
                )
                # Keep manual intent but do not silently switch.
                selected[category] = None
                sources[category] = "manual_unavailable"
                continue

            chosen = self._pick_highest_priority_healthy(category, health_map)
            selected[category] = chosen
            sources[category] = "auto" if chosen else "none"
            if not chosen:
                unavailable[category] = f"{CATEGORY_LABELS.get(category, category)} 暂无可用模型"

        return {
            "selected": selected,
            "sources": sources,
            "manual_overrides": {
                key: value for key, value in manual_overrides.items() if value
            },
            "unavailable": unavailable,
            "updated_at": datetime.now().isoformat(),
        }

    def resolve_for_run(
        self,
        requested: dict[str, Any] | None,
        health_map: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Bind selections for a new evaluation run."""
        health_map = health_map or {}
        requested = requested or {}
        selected_input = requested.get("selected") or {}
        sources_input = requested.get("sources") or {}
        manual_overrides: dict[str, str] = {}

        # Prefer explicit manual_overrides; fall back to selected+sources.
        raw_overrides = requested.get("manual_overrides") or {}
        if isinstance(raw_overrides, dict):
            for category, model_id in raw_overrides.items():
                if category in ALL_CATEGORIES and model_id:
                    manual_overrides[category] = str(model_id)

        for category in ALL_CATEGORIES:
            if category in manual_overrides:
                continue
            model_id = selected_input.get(category)
            source = sources_input.get(category)
            if model_id and source == "manual":
                manual_overrides[category] = str(model_id)

        resolved = self.build_default_selection(
            health_map,
            manual_overrides=manual_overrides,
        )
        resolved["bound_at"] = datetime.now().isoformat()
        resolved["effective"] = deepcopy(resolved.get("selected") or {})
        resolved["switch_events"] = []
        return resolved

    def apply_health_update(
        self,
        current: dict[str, Any] | None,
        health_map: dict[str, dict[str, Any]] | None,
        *,
        task_running: bool = False,
    ) -> dict[str, Any]:
        """Refresh auto selections when health changes; respect manual overrides.

        Never interrupts an already-running task's effective models.
        """
        health_map = health_map or {}
        current = deepcopy(current or {})
        manual_overrides = dict(current.get("manual_overrides") or {})
        sources = dict(current.get("sources") or {})
        selected = dict(current.get("selected") or {})
        effective = dict(current.get("effective") or selected)

        refreshed = self.build_default_selection(
            health_map,
            manual_overrides=manual_overrides,
        )

        for category in ALL_CATEGORIES:
            source = sources.get(category) or refreshed["sources"].get(category)
            if source == "manual" or source == "manual_unavailable":
                # Keep user's manual choice; only update availability flags.
                selected[category] = refreshed["selected"].get(category)
                sources[category] = refreshed["sources"].get(category)
                continue

            # Auto mode: follow refreshed defaults.
            selected[category] = refreshed["selected"].get(category)
            sources[category] = refreshed["sources"].get(category)
            if not task_running:
                effective[category] = selected[category]

        current["selected"] = selected
        current["sources"] = sources
        current["manual_overrides"] = manual_overrides
        current["unavailable"] = refreshed.get("unavailable") or {}
        current["effective"] = effective
        current["updated_at"] = datetime.now().isoformat()
        return current

    def record_runtime_switch(
        self,
        selection: dict[str, Any],
        *,
        category: str,
        from_model_id: str | None,
        to_model_id: str | None,
        reason: str,
    ) -> dict[str, Any]:
        payload = deepcopy(selection or {})
        events = list(payload.get("switch_events") or [])
        events.append(
            {
                "at": datetime.now().isoformat(),
                "category": category,
                "from": from_model_id,
                "to": to_model_id,
                "reason": reason,
            }
        )
        effective = dict(payload.get("effective") or payload.get("selected") or {})
        if to_model_id:
            effective[category] = to_model_id
        payload["effective"] = effective
        payload["switch_events"] = events
        payload["updated_at"] = datetime.now().isoformat()
        return payload

    def _pick_highest_priority_healthy(
        self,
        category: str,
        health_map: dict[str, dict[str, Any]],
    ) -> str | None:
        priority = DEFAULT_PRIORITY.get(category) or [
            spec.id for spec in list_models_by_category(category)
        ]
        for model_id in priority:
            spec = get_model(model_id)
            if not spec or not spec.is_enabled():
                continue
            health = health_map.get(model_id) or {}
            if health.get("status") == "healthy":
                return model_id
        # If health unknown (not checked yet), still pick first configured default.
        for model_id in priority:
            spec = get_model(model_id)
            if not spec or not spec.is_enabled():
                continue
            health = health_map.get(model_id) or {}
            status = health.get("status")
            if status in {None, "unknown", "checking", "unverified"} and spec.key_configured():
                return model_id
            if status is None and spec.api_url():
                return model_id
        return None

    def catalog_with_selection(
        self,
        health_map: dict[str, dict[str, Any]] | None,
        selection: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        health_map = health_map or {}
        selection = selection or self.build_default_selection(health_map)
        categories = []
        for category in ALL_CATEGORIES:
            models = []
            for model_id in DEFAULT_PRIORITY.get(category, []):
                spec = get_model(model_id)
                if not spec:
                    continue
                health = health_map.get(model_id) or {
                    "status": "unverified",
                    "reason": "尚未完成健康检测",
                }
                status = health.get("status") or "unverified"
                selectable = status == "healthy"
                models.append(
                    {
                        "id": spec.id,
                        "display_name": spec.display_name,
                        "category": spec.category,
                        "request_model": spec.request_model,
                        "priority": DEFAULT_PRIORITY[category].index(model_id) + 1,
                        "is_default_candidate": DEFAULT_PRIORITY[category][0] == model_id,
                        "health_status": status,
                        "health_reason": health.get("reason") or "",
                        "health_detail": health.get("detail") or "",
                        "checked_at": health.get("checked_at"),
                        "selectable": selectable,
                        "selected": selection.get("selected", {}).get(category) == model_id,
                        "key_configured": spec.key_configured(),
                    }
                )
            categories.append(
                {
                    "key": category,
                    "label": CATEGORY_LABELS.get(category, category),
                    "selected_model_id": (selection.get("selected") or {}).get(category),
                    "source": (selection.get("sources") or {}).get(category),
                    "models": models,
                }
            )
        return {
            "categories": categories,
            "selection": selection,
            "labels": CATEGORY_LABELS,
        }

    def effective_model_map(self, selection: dict[str, Any] | None) -> dict[str, str | None]:
        selection = selection or {}
        effective = selection.get("effective") or selection.get("selected") or {}
        if not isinstance(effective, dict):
            effective = {}
        return {
            category: (str(effective[category]) if effective.get(category) else None)
            for category in ALL_CATEGORIES
        }

    def model_config_fingerprint(self, selection: dict[str, Any] | None) -> str:
        """Stable fingerprint for the effective model combo (LLM/parse/embedding/reranker)."""
        effective = self.effective_model_map(selection)
        return "|".join(f"{category}={effective.get(category) or ''}" for category in ALL_CATEGORIES)

    def fingerprints_equal(
        self,
        left: dict[str, Any] | None,
        right: dict[str, Any] | None,
    ) -> bool:
        return self.model_config_fingerprint(left) == self.model_config_fingerprint(right)

    def draft_matches_bound(
        self,
        requested: dict[str, Any] | None,
        bound: dict[str, Any] | None,
    ) -> bool:
        """Compare draft vs bound using only categories explicitly present in the draft."""
        requested_map = self.effective_model_map(requested)
        bound_map = self.effective_model_map(bound)
        provided = {key: value for key, value in requested_map.items() if value}
        if not provided:
            return True
        return all(bound_map.get(key) == value for key, value in provided.items())

    def display_label_for_model_id(self, model_id: str | None) -> str | None:
        if not model_id:
            return None
        spec = get_model(str(model_id))
        if spec:
            return normalize_display_name(spec.display_name)
        return normalize_display_name(str(model_id))

    def summarize_models(self, selection: dict[str, Any] | None) -> dict[str, str | None]:
        effective = self.effective_model_map(selection)
        return {
            category: self.display_label_for_model_id(model_id)
            for category, model_id in effective.items()
        }


model_selection_service = ModelSelectionService()
