import json
from difflib import SequenceMatcher

from app.services.llm_client import llm_client


class HeaderMappingEngine:
    STANDARD_FIELDS = (
        "item_name",
        "category",
        "sub_category",
        "max_score",
        "score_mode",
        "rule_text",
        "evidence_required",
        "is_objective",
    )

    KEYWORD_MAP = {
        "item_name": ("评分因素", "评分内容", "评分项", "条款名称", "条款", "指标", "评分名称", "项目名称"),
        "category": ("评分类别", "评分类型", "类别", "分类", "评分部分", "部分"),
        "sub_category": ("子类别", "子项", "二级分类", "细分项"),
        "rule_text": ("评分说明", "评审标准", "评分办法", "打分规则", "评分标准", "得分办法", "评审办法"),
        "max_score": ("分值", "满分", "权重", "最高分", "得分", "分数", "总分"),
        "evidence_required": ("证明材料", "响应文件要求", "佐证材料", "材料要求", "依据", "提供材料"),
        "is_objective": ("客观分", "是否客观", "主客观", "客观", "主观"),
        "score_mode": ("打分形式", "评分方式", "计分方式", "打分方式", "评分模式"),
    }

    FIELD_ALIASES = {
        "item_name": ("评分项", "评分条目", "条款名称"),
        "category": ("评分类别", "评分类型"),
        "sub_category": ("子类别", "二级类别"),
        "max_score": ("最高分", "满分", "分值"),
        "score_mode": ("打分形式", "评分方式"),
        "rule_text": ("评分标准", "评分说明", "评审标准"),
        "evidence_required": ("证明材料", "佐证材料"),
        "is_objective": ("主客观", "客观分"),
    }

    def map_headers(self, headers: list[str]) -> dict:
        mapping: dict[str, dict] = {}
        unknown_headers: list[str] = []
        used_fields: set[str] = set()

        for header in headers:
            field, confidence, strategy = self._keyword_map(header)
            if field:
                field = self._allocate_field(field, used_fields)
                mapping[header] = {
                    "standard_field": field,
                    "confidence": confidence,
                    "strategy": strategy,
                    "status": "auto_mapped",
                }
            else:
                unknown_headers.append(header)

        for header in unknown_headers:
            field, confidence = self._similarity_map(header, used_fields)
            if field:
                mapping[header] = {
                    "standard_field": field,
                    "confidence": confidence,
                    "strategy": "similarity",
                    "status": "auto_mapped" if confidence >= 0.75 else "need_review",
                }
                used_fields.add(field)

        unresolved = [header for header in headers if header not in mapping]
        if unresolved:
            llm_result = self._llm_map(unresolved)
            for header in unresolved:
                candidate = llm_result.get(header) or {}
                field = candidate.get("standard_field")
                confidence = float(candidate.get("confidence") or 0)
                if field not in self.STANDARD_FIELDS:
                    field = None
                if field and field in used_fields and field not in {"rule_text", "evidence_required"}:
                    field = None
                if field:
                    mapping[header] = {
                        "standard_field": field,
                        "confidence": confidence,
                        "strategy": "llm",
                        "status": "auto_mapped" if confidence >= 0.75 else "need_review",
                    }
                    used_fields.add(field)
                else:
                    mapping[header] = {
                        "standard_field": None,
                        "confidence": 0.0,
                        "strategy": "unmapped",
                        "status": "need_review",
                    }
        return mapping

    def _keyword_map(self, header: str) -> tuple[str | None, float, str]:
        text = header.strip()
        if not text:
            return None, 0.0, "keyword"
        compact = "".join(text.split())
        if any(word in compact for word in ("评审内容", "评分细则", "评审细则")):
            return "rule_text", 0.95, "keyword"
        if any(word in compact for word in ("评审要素", "评分要素")):
            return "sub_category", 0.95, "keyword"
        if compact in {"项目", "一级项目", "评审项目"} or (
            compact.endswith("项目") and "内容" not in compact and "名称" not in compact
        ):
            return "category", 0.95, "keyword"
        for field, keywords in self.KEYWORD_MAP.items():
            if any(keyword in text for keyword in keywords):
                return field, 0.95, "keyword"
        return None, 0.0, "keyword"

    def _similarity_map(self, header: str, used_fields: set[str]) -> tuple[str | None, float]:
        best_field = None
        best_score = 0.0
        for field, aliases in self.FIELD_ALIASES.items():
            if field in used_fields and field not in {"rule_text", "evidence_required"}:
                continue
            for alias in aliases:
                score = SequenceMatcher(None, header, alias).ratio()
                if score > best_score:
                    best_score = score
                    best_field = field
        if best_score < 0.52:
            return None, 0.0
        return best_field, round(best_score, 4)

    def _llm_map(self, headers: list[str]) -> dict[str, dict]:
        if not headers:
            return {}
        prompt = (
            "请将以下评分表头映射为标准字段，输出JSON对象，键是原始表头，值包含 standard_field 和 confidence(0-1)。\n"
            f"标准字段只能使用: {', '.join(self.STANDARD_FIELDS)}。\n"
            "如果无法判断则 standard_field=null confidence=0。\n"
            f"原始表头: {headers}"
        )
        try:
            raw = llm_client.chat(
                system_prompt="你是表头语义映射助手，只输出JSON。",
                user_prompt=prompt,
                temperature=0,
                json_mode=True,
            )
            payload = json.loads(raw)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    def _allocate_field(self, field: str, used_fields: set[str]) -> str:
        if field not in used_fields or field in {"rule_text", "evidence_required"}:
            used_fields.add(field)
            return field
        return field


header_mapping_engine = HeaderMappingEngine()
