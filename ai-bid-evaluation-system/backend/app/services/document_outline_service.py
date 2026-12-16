import json
import logging
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.document_outline_profile import DocumentOutlineProfile
from app.models.evaluation_task import EvaluationTask
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.services.chunk_service import chunk_service
from app.utils.json_utils import json_dumps_safe


logger = logging.getLogger(__name__)


class DocumentOutlineService:
    OUTLINE_VERSION = "v1"
    MAX_TITLE_LENGTH = 80
    SHORT_TITLE_KEYWORDS = {
        "技术方案",
        "质量保证措施",
        "工艺保证措施",
        "项目概况",
        "设备供货方案",
        "项目实施方案",
        "运维服务方案",
        "售后服务方案",
        "商务响应表",
        "技术响应表",
        "报价文件",
    }

    # 顺序非常重要：更具体的模式必须排在更宽松的模式之前，
    # 例如 数字三级(1.1.1) > 数字二级(1.1) > 数字一级带点(1.) > 数字一级带顿号(1、) > 数字一级不带点(1)。
    PATTERN_DEFINITIONS = [
        {"key": "part_num", "label": "第X部分", "example": "第X部分", "level": 1, "regex": re.compile(r"^第[一二三四五六七八九十百千万\d]+部分(?:\s.*)?$")},
        {"key": "chapter_num", "label": "第X章", "example": "第X章", "level": 2, "regex": re.compile(r"^第[一二三四五六七八九十百千万\d]+章(?:\s.*)?$")},
        {"key": "section_num", "label": "第X节", "example": "第X节", "level": 3, "regex": re.compile(r"^第[一二三四五六七八九十百千万\d]+节(?:\s.*)?$")},
        {"key": "digit_l3", "label": "数字三级", "example": "1.1.1", "level": 5, "regex": re.compile(r"^\d+\.\d+\.\d+[\.、．]?\s*\S.*$")},
        {"key": "digit_l2", "label": "数字二级", "example": "1.1", "level": 4, "regex": re.compile(r"^\d+\.\d+(?!\.\d)[\.、．]?\s*\S.*$")},
        {"key": "digit_l1_dot", "label": "数字一级带点", "example": "1.", "level": 3, "regex": re.compile(r"^\d+[.．]\s*\S.*$")},
        {"key": "digit_l1_dunhao", "label": "数字一级带顿号", "example": "1、", "level": 3, "regex": re.compile(r"^\d+、\s*\S.*$")},
        {"key": "digit_l1", "label": "数字一级不带点", "example": "1", "level": 3, "regex": re.compile(r"^\d+\s+\S.*$")},
        {"key": "cn_l1", "label": "中文一级", "example": "一、", "level": 3, "regex": re.compile(r"^[一二三四五六七八九十百]+[、.．]\s*\S.*$")},
        {"key": "cn_paren", "label": "中文括号", "example": "（一）", "level": 4, "regex": re.compile(r"^[（(][一二三四五六七八九十百]+[）)]\s*\S?.*$")},
        {"key": "num_paren", "label": "阿拉伯括号", "example": "（1）", "level": 5, "regex": re.compile(r"^[（(]\d+[）)]\s*\S?.*$")},
        {"key": "circled_num", "label": "圆圈序号", "example": "①", "level": 5, "regex": re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]\s*\S?.*$")},
    ]

    SHORT_TITLE_PATTERN_KEY = "short_title"
    SHORT_TITLE_LABEL = "无编号短标题"

    @classmethod
    def title_format_options(cls) -> list[dict]:
        options = [
            {"pattern_key": item["key"], "label": item["label"], "example": item.get("example") or item["label"]}
            for item in cls.PATTERN_DEFINITIONS
        ]
        options.append(
            {
                "pattern_key": cls.SHORT_TITLE_PATTERN_KEY,
                "label": cls.SHORT_TITLE_LABEL,
                "example": cls.SHORT_TITLE_LABEL,
            }
        )
        return options

    def recognize_for_task_file(
        self,
        db: Session,
        task: EvaluationTask,
        uploaded_file: UploadedFile,
        parsed_document: ParsedDocument,
    ) -> dict:
        if not parsed_document.json_path:
            raise ValueError(f"文件缺少解析结果：{uploaded_file.original_filename}")
        result_path = Path(parsed_document.json_path)
        pages, source = chunk_service._load_pages(result_path, file_id=uploaded_file.id)
        if not pages:
            raise ValueError(f"未找到可用于大纲识别的页面：{uploaded_file.original_filename}")

        analysis = self._analyze_pages(pages)
        profile = (
            db.query(DocumentOutlineProfile)
            .filter(
                DocumentOutlineProfile.evaluation_task_id == task.id,
                DocumentOutlineProfile.file_id == uploaded_file.id,
            )
            .order_by(DocumentOutlineProfile.update_time.desc())
            .first()
        )
        if not profile:
            profile = DocumentOutlineProfile(
                project_id=task.project_id,
                file_id=uploaded_file.id,
                evaluation_task_id=task.id,
                selection_hash=task.selection_hash or "",
                source_json_path=str(result_path),
                outline_version=self.OUTLINE_VERSION,
                recognition_status="success",
                recognized_schema_json="{}",
                outline_tree_json="[]",
            )
            db.add(profile)

        profile.selection_hash = task.selection_hash or ""
        profile.source_json_path = str(result_path)
        profile.outline_version = self.OUTLINE_VERSION
        profile.recognition_status = "success"
        profile.error_message = None
        profile.recognized_schema_json = json_dumps_safe(analysis["recognized_schema"])
        profile.outline_tree_json = json_dumps_safe(analysis["outline_tree"])
        profile.default_chunk_level = int(analysis["default_chunk_level"])
        profile.recommended_chunk_count = int(analysis["recommended_chunk_count"])
        profile.level_rules_json = None
        profile.selected_chunk_level = None
        profile.preview_result_json = None
        profile.outline_rules_confirmed = False
        profile.chunk_strategy_confirmed = False
        profile.strategy_confirmed_at = None
        db.flush()
        return self.serialize_profile(profile, uploaded_file=uploaded_file, source=source)

    def rebuild_outline_with_rules(
        self,
        db: Session,
        profile: DocumentOutlineProfile,
        level_rules: list[dict],
        *,
        uploaded_file: UploadedFile | None = None,
    ) -> dict:
        """根据用户配置的标题层级规则重新识别/重建大纲。

        - 仅保留命中所配置标题模式的标题节点；
        - 节点层级按规则中的 level_index 重新分配；
        - 重新计算标题路径与每个章节的内容字数。
        """
        source_path = Path(profile.source_json_path) if profile.source_json_path else None
        if not source_path or not source_path.exists():
            raise ValueError("缺少解析结果，无法按规则重建大纲")
        pages, source = chunk_service._load_pages(source_path, file_id=profile.file_id)
        if not pages:
            raise ValueError("未找到可用于大纲识别的页面")

        analysis = self._analyze_pages(pages)
        full_tree = analysis["outline_tree"]
        level_map: dict[str, int] = {}
        for rule in level_rules or []:
            key = str(rule.get("pattern_key") or "").strip()
            if not key:
                continue
            try:
                level_map[key] = int(rule.get("level_index") or 1)
            except (TypeError, ValueError):
                level_map[key] = 1

        rebuilt_tree = self._rebuild_tree_with_level_map(full_tree, level_map)
        schema = self._build_schema(rebuilt_tree)
        default_chunk_level = 1
        normalized_rules = sorted(level_map.values()) if level_map else []
        if normalized_rules:
            default_chunk_level = normalized_rules[0]
        recommended_chunk_count = sum(
            1 for node in rebuilt_tree if int(node.get("level") or 0) == default_chunk_level
        )

        profile.outline_version = self.OUTLINE_VERSION
        profile.recognition_status = "success"
        profile.error_message = None
        profile.recognized_schema_json = json_dumps_safe(schema)
        profile.outline_tree_json = json_dumps_safe(rebuilt_tree)
        profile.default_chunk_level = int(default_chunk_level)
        profile.recommended_chunk_count = int(recommended_chunk_count)
        profile.level_rules_json = json_dumps_safe(level_rules)
        profile.selected_chunk_level = None
        profile.preview_result_json = None
        profile.outline_rules_confirmed = False
        profile.chunk_strategy_confirmed = False
        profile.strategy_confirmed_at = None
        db.flush()
        return self.serialize_profile(profile, uploaded_file=uploaded_file, source=source)

    def _rebuild_tree_with_level_map(self, full_tree: list[dict], level_map: dict[str, int]) -> list[dict]:
        if not full_tree:
            return []
        kept_positions = [
            index
            for index, node in enumerate(full_tree)
            if str(node.get("pattern_key") or "") in level_map
        ]
        if not kept_positions:
            return []
        rebuilt: list[dict] = []
        title_stack: list[dict] = []
        for order, position in enumerate(kept_positions, start=1):
            node = full_tree[position]
            level = int(level_map[str(node.get("pattern_key"))])
            next_position = kept_positions[order] if order < len(kept_positions) else len(full_tree)
            content_chars = sum(
                int(full_tree[j].get("content_chars") or 0)
                for j in range(position, next_position)
            )
            while title_stack and int(title_stack[-1]["level"]) >= level:
                title_stack.pop()
            title_stack.append({"level": level, "title": node.get("title") or ""})
            rebuilt.append(
                {
                    "node_id": f"h{order}",
                    "title": node.get("title") or "",
                    "title_path": " > ".join(item["title"] for item in title_stack),
                    "pattern_key": node.get("pattern_key"),
                    "pattern_label": node.get("pattern_label"),
                    "level": level,
                    "confidence": node.get("confidence", 0.9),
                    "page_start": int(node.get("page_start") or 1),
                    "page_end": int(node.get("page_end") or node.get("page_start") or 1),
                    "line_start": int(node.get("line_start") or 0),
                    "line_end": int(node.get("line_end") or node.get("line_start") or 0),
                    "content_chars": content_chars,
                }
            )
        return rebuilt

    def _build_schema(self, outline_tree: list[dict]) -> list[dict]:
        schema: dict[str, dict] = {}
        for node in outline_tree:
            pattern_key = str(node.get("pattern_key") or "")
            if not pattern_key:
                continue
            item = schema.get(pattern_key)
            if not item:
                item = {
                    "pattern_key": pattern_key,
                    "label": node.get("pattern_label") or pattern_key,
                    "count": 0,
                    "min_level": int(node.get("level") or 9),
                }
                schema[pattern_key] = item
            item["count"] += 1
            item["min_level"] = min(int(item["min_level"]), int(node.get("level") or 9))
        return sorted(schema.values(), key=lambda item: (item["min_level"], -item["count"]))

    def list_profiles_by_task(self, db: Session, task_id: int) -> list[DocumentOutlineProfile]:
        return (
            db.query(DocumentOutlineProfile)
            .filter(DocumentOutlineProfile.evaluation_task_id == task_id)
            .order_by(DocumentOutlineProfile.file_id.asc(), DocumentOutlineProfile.update_time.desc())
            .all()
        )

    def get_profile_by_task_file(
        self,
        db: Session,
        task_id: int,
        file_id: int,
    ) -> DocumentOutlineProfile | None:
        return (
            db.query(DocumentOutlineProfile)
            .filter(
                DocumentOutlineProfile.evaluation_task_id == task_id,
                DocumentOutlineProfile.file_id == file_id,
            )
            .order_by(DocumentOutlineProfile.update_time.desc())
            .first()
        )

    def effective_level_rules(self, profile: DocumentOutlineProfile, outline_tree: list[dict] | None = None) -> list[dict]:
        stored = self._parse_json(profile.level_rules_json, [])
        if stored:
            return stored
        tree = outline_tree if outline_tree is not None else self._parse_json(profile.outline_tree_json, [])
        return self._derive_default_level_rules(tree)

    def confirmation_status(self, profile: DocumentOutlineProfile) -> str:
        if profile.chunk_strategy_confirmed:
            return "completed"
        if profile.outline_rules_confirmed:
            return "strategy_pending"
        if profile.level_rules_json:
            return "rules_saved"
        return "not_configured"

    def save_file_level_rules(
        self,
        db: Session,
        profile: DocumentOutlineProfile,
        level_rules: list[dict],
        *,
        uploaded_file: UploadedFile | None = None,
    ) -> dict:
        return self.rebuild_outline_with_rules(db, profile, level_rules, uploaded_file=uploaded_file)

    def confirm_file_outline_rules(
        self,
        db: Session,
        profile: DocumentOutlineProfile,
        level_rules: list[dict],
    ) -> None:
        profile.level_rules_json = json_dumps_safe(level_rules)
        profile.outline_rules_confirmed = True
        profile.chunk_strategy_confirmed = False
        profile.preview_result_json = None
        profile.strategy_confirmed_at = None
        db.flush()

    def save_file_chunk_strategy(
        self,
        db: Session,
        profile: DocumentOutlineProfile,
        *,
        level_rules: list[dict],
        selected_chunk_level: int,
        preview_result: dict,
    ) -> None:
        profile.level_rules_json = json_dumps_safe(level_rules)
        profile.selected_chunk_level = int(selected_chunk_level)
        profile.preview_result_json = json_dumps_safe(preview_result)
        profile.outline_rules_confirmed = True
        profile.chunk_strategy_confirmed = True
        profile.strategy_confirmed_at = datetime.now()
        db.flush()

    def serialize_profile(
        self,
        profile: DocumentOutlineProfile,
        *,
        uploaded_file: UploadedFile | None = None,
        source: str | None = None,
    ) -> dict:
        recognized_schema = self._parse_json(profile.recognized_schema_json, {})
        outline_tree = self._parse_json(profile.outline_tree_json, [])
        rules = self.effective_level_rules(profile, outline_tree)
        return {
            "id": profile.id,
            "project_id": profile.project_id,
            "file_id": profile.file_id,
            "evaluation_task_id": profile.evaluation_task_id,
            "selection_hash": profile.selection_hash,
            "source_json_path": profile.source_json_path,
            "outline_version": profile.outline_version,
            "recognition_status": profile.recognition_status,
            "error_message": profile.error_message,
            "recognized_schema": recognized_schema,
            "outline_tree": outline_tree,
            "default_level_rules": rules,
            "level_rules": rules,
            "default_chunk_level": profile.default_chunk_level,
            "selected_chunk_level": profile.selected_chunk_level or profile.default_chunk_level,
            "recommended_chunk_count": profile.recommended_chunk_count,
            "preview_result": self._parse_json(profile.preview_result_json, None),
            "outline_rules_confirmed": bool(profile.outline_rules_confirmed),
            "chunk_strategy_confirmed": bool(profile.chunk_strategy_confirmed),
            "confirmation_status": self.confirmation_status(profile),
            "strategy_confirmed_at": profile.strategy_confirmed_at.isoformat()
            if profile.strategy_confirmed_at
            else None,
            "file_name": uploaded_file.original_filename if uploaded_file else None,
            "file_type": uploaded_file.file_type if uploaded_file else None,
            "source": source,
        }

    def build_sections_for_chunking(
        self,
        result_json_path: str,
        outline_tree: list[dict],
        selected_pattern_key: str,
    ) -> list[dict]:
        pages, _ = chunk_service._load_pages(Path(result_json_path))
        lines = self._collect_lines(pages)
        if not lines:
            return []
        target_nodes = [item for item in outline_tree if item.get("pattern_key") == selected_pattern_key]
        target_nodes = sorted(target_nodes, key=lambda item: int(item.get("line_start") or 0))
        if not target_nodes:
            return []

        sections: list[dict] = []
        for index, node in enumerate(target_nodes):
            start_line = int(node.get("line_start") or 0)
            next_start = len(lines)
            if index + 1 < len(target_nodes):
                next_start = int(target_nodes[index + 1].get("line_start") or len(lines))
            content_lines = [line["text"] for line in lines[start_line + 1 : next_start] if line["text"]]
            content = "\n".join(content_lines).strip() or str(node.get("title") or "")
            sections.append(
                {
                    "title": str(node.get("title") or ""),
                    "title_path": str(node.get("title_path") or node.get("title") or ""),
                    "level": int(node.get("level") or 1),
                    "page_start": int(node.get("page_start") or 1),
                    "page_end": int(node.get("page_end") or node.get("page_start") or 1),
                    "content": content,
                }
            )
        return sections

    def _analyze_pages(self, pages: list[dict]) -> dict:
        lines = self._collect_lines(pages)
        headings: list[dict] = []
        for line in lines:
            heading = self._detect_heading(line["text"])
            if not heading:
                continue
            headings.append(
                {
                    "title": line["text"],
                    "line_start": line["line_index"],
                    "page_start": line["page_no"],
                    **heading,
                }
            )

        outline_tree = self._build_outline_tree(headings, lines)
        schema: dict[str, dict] = {}
        for node in outline_tree:
            pattern_key = node["pattern_key"]
            item = schema.get(pattern_key)
            if not item:
                item = {
                    "pattern_key": pattern_key,
                    "label": node["pattern_label"],
                    "count": 0,
                    "min_level": node["level"],
                }
                schema[pattern_key] = item
            item["count"] += 1
            item["min_level"] = min(int(item["min_level"]), int(node["level"]))
        recognized_schema = sorted(schema.values(), key=lambda item: (item["min_level"], -item["count"]))
        rules = self._derive_default_level_rules(outline_tree)
        default_chunk_level = 1
        if rules:
            default_chunk_level = min(3, len(rules))
        recommended_chunk_count = 0
        if rules:
            pattern_key = rules[default_chunk_level - 1]["pattern_key"]
            recommended_chunk_count = sum(1 for node in outline_tree if node["pattern_key"] == pattern_key)
        return {
            "recognized_schema": recognized_schema,
            "outline_tree": outline_tree,
            "default_chunk_level": default_chunk_level,
            "recommended_chunk_count": recommended_chunk_count,
        }

    def _collect_lines(self, pages: list[dict]) -> list[dict]:
        lines: list[dict] = []
        line_index = 0
        ordered_pages = sorted(pages, key=lambda item: int(item.get("page_no") or 0))
        for page in ordered_pages:
            page_no = int(page.get("page_no") or 1)
            blocks = sorted(page.get("blocks") or [], key=lambda item: item.get("position_order", 0))
            if blocks:
                for block in blocks:
                    if block.get("type") != "text":
                        continue
                    for raw in str(block.get("text") or "").splitlines():
                        text = self._clean_line(raw)
                        if not text:
                            continue
                        lines.append({"line_index": line_index, "page_no": page_no, "text": text})
                        line_index += 1
                continue

            merged = page.get("merged_text") or page.get("text") or ""
            for raw in str(merged).splitlines():
                text = self._clean_line(raw)
                if not text:
                    continue
                lines.append({"line_index": line_index, "page_no": page_no, "text": text})
                line_index += 1
        return lines

    def _build_outline_tree(self, headings: list[dict], lines: list[dict]) -> list[dict]:
        if not headings:
            return []
        outline_tree: list[dict] = []
        title_stack: list[dict] = []
        for index, heading in enumerate(headings, start=1):
            level = int(heading["level"])
            while title_stack and int(title_stack[-1]["level"]) >= level:
                title_stack.pop()
            title_stack.append({"level": level, "title": heading["title"]})
            next_line_start = len(lines)
            if index < len(headings):
                next_line_start = int(headings[index]["line_start"])
            current_line_start = int(heading["line_start"])
            line_end = max(current_line_start, next_line_start - 1)
            content_chars = sum(
                len(lines[i]["text"]) + 1
                for i in range(current_line_start + 1, min(next_line_start, len(lines)))
            )
            page_end = lines[line_end]["page_no"] if lines else heading["page_start"]
            outline_tree.append(
                {
                    "node_id": f"h{index}",
                    "title": heading["title"],
                    "title_path": " > ".join(item["title"] for item in title_stack),
                    "pattern_key": heading["pattern_key"],
                    "pattern_label": heading["pattern_label"],
                    "level": level,
                    "confidence": heading["confidence"],
                    "page_start": int(heading["page_start"]),
                    "page_end": int(page_end),
                    "line_start": current_line_start,
                    "line_end": line_end,
                    "content_chars": content_chars,
                }
            )
        return outline_tree

    def _derive_default_level_rules(self, outline_tree: list[dict]) -> list[dict]:
        seen: dict[str, dict] = {}
        for node in outline_tree:
            key = str(node.get("pattern_key") or "")
            if not key:
                continue
            if key not in seen:
                seen[key] = {
                    "pattern_key": key,
                    "label": str(node.get("pattern_label") or key),
                    "first_level": int(node.get("level") or 9),
                    "count": 0,
                }
            seen[key]["count"] += 1
            seen[key]["first_level"] = min(seen[key]["first_level"], int(node.get("level") or 9))
        ordered = sorted(seen.values(), key=lambda item: (item["first_level"], -item["count"]))
        return [
            {
                "level_index": idx + 1,
                "pattern_key": item["pattern_key"],
                "label": item["label"],
            }
            for idx, item in enumerate(ordered[:5])
        ]

    def _detect_heading(self, line: str) -> dict | None:
        if not line or len(line) > self.MAX_TITLE_LENGTH:
            return None
        for pattern in self.PATTERN_DEFINITIONS:
            if pattern["regex"].match(line):
                return {
                    "pattern_key": pattern["key"],
                    "pattern_label": pattern["label"],
                    "level": pattern["level"],
                    "confidence": 0.95,
                }

        normalized = re.sub(r"[：:。.!！?？、\s]+$", "", line)
        if len(normalized) <= 18 and normalized in self.SHORT_TITLE_KEYWORDS:
            return {
                "pattern_key": self.SHORT_TITLE_PATTERN_KEY,
                "pattern_label": self.SHORT_TITLE_LABEL,
                "level": 3,
                "confidence": 0.8,
            }
        return None

    def _parse_json(self, raw: str | None, fallback):
        if not raw:
            return fallback
        try:
            return json.loads(raw)
        except Exception:
            return fallback

    def _clean_line(self, line: str) -> str:
        return re.sub(r"\s+", " ", str(line or "").strip())


document_outline_service = DocumentOutlineService()
