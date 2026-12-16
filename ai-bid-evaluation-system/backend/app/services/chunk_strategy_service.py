import math

from app.services.chunk_service import chunk_service


class ChunkStrategyService:
    def normalize_level_rules(self, level_rules: list[dict] | None, fallback_rules: list[dict] | None = None) -> list[dict]:
        source_rules = level_rules or fallback_rules or []
        normalized: list[dict] = []
        for idx, rule in enumerate(source_rules, start=1):
            pattern_key = str(rule.get("pattern_key") or "").strip()
            if not pattern_key:
                continue
            level_index = rule.get("level_index")
            if not isinstance(level_index, int) or level_index <= 0:
                level_index = idx
            normalized.append(
                {
                    "level_index": level_index,
                    "pattern_key": pattern_key,
                    "label": str(rule.get("label") or pattern_key),
                }
            )
        normalized.sort(key=lambda item: item["level_index"])
        return normalized

    def estimate_by_level_rules(self, outline_nodes: list[dict], level_rules: list[dict], max_chunk_length: int) -> dict:
        estimates: dict[int, dict] = {}
        ordered = sorted(outline_nodes or [], key=lambda item: int(item.get("line_start") or 0))
        for rule in level_rules:
            level_index = int(rule["level_index"])
            pattern_key = rule["pattern_key"]
            label = rule.get("label") or pattern_key
            plans = chunk_service.plan_sections_from_outline(
                outline_nodes,
                pattern_key,
                level_rules,
                level_index,
            )
            section_count = len(plans)
            chunk_count = sum(
                self._estimate_plan_parts(plan, ordered, max_chunk_length)
                for plan in plans
            )
            estimates[level_index] = {
                "level_index": level_index,
                "pattern_key": pattern_key,
                "label": label,
                "section_count": section_count,
                "estimated_chunk_count": chunk_count,
            }
        return estimates

    def section_preview_for_level(
        self,
        outline_nodes: list[dict],
        pattern_key: str,
        max_chunk_length: int,
        level_rules: list[dict] | None = None,
        selected_chunk_level: int = 1,
    ) -> list[dict]:
        """返回某一切片层级下的 section 预览（含目标层级与 fallback section）。"""
        ordered = sorted(outline_nodes or [], key=lambda item: int(item.get("line_start") or 0))
        plans = chunk_service.plan_sections_from_outline(
            outline_nodes,
            pattern_key,
            level_rules or [],
            selected_chunk_level,
        )
        sections: list[dict] = []
        for plan in plans:
            content_chars = chunk_service.estimate_plan_content_chars(plan, ordered)
            parts = max(1, math.ceil(content_chars / max_chunk_length)) if content_chars > 0 else 1
            sections.append(
                {
                    "title": str(plan.get("title") or ""),
                    "title_path": str(plan.get("title_path") or plan.get("title") or ""),
                    "content_chars": content_chars,
                    "estimated_chunk_count": parts,
                    "over_limit": content_chars > max_chunk_length,
                    "is_fallback_section": bool(plan.get("is_fallback_section")),
                    "fallback_reason": plan.get("fallback_reason") or "",
                    "source_heading_level": int(plan.get("source_heading_level") or 0),
                }
            )
        return sections

    def selected_pattern_key(self, level_rules: list[dict], selected_chunk_level: int) -> str | None:
        for rule in level_rules:
            if int(rule.get("level_index") or 0) == int(selected_chunk_level):
                return str(rule.get("pattern_key") or "").strip() or None
        return None

    def _estimate_plan_parts(self, plan: dict, ordered_outline: list[dict], max_chunk_length: int) -> int:
        content_chars = chunk_service.estimate_plan_content_chars(plan, ordered_outline)
        if content_chars <= 0:
            return 1
        return max(1, math.ceil(content_chars / max_chunk_length))


chunk_strategy_service = ChunkStrategyService()
