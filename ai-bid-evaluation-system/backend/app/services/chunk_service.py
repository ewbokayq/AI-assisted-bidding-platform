import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.ai_score_result import AIScoreResult
from app.models.document_chunk import DocumentChunk
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile
from app.services.chunk_versions import VERSION_FIELD, version_expression
from app.services.vector_store_service import vector_store_service
from app.utils.json_utils import json_dumps_safe
from app.utils.content_blocks import (
    blocks_to_chunk_lines,
    make_table_block,
    page_has_blocks,
    structured_table_to_chunk_text,
)
from app.utils.page_text_utils import (
    extract_pages_from_mineru_json,
    page_text_for_chunk,
)


logger = logging.getLogger(__name__)

CHUNK_REGENERATE_HINT = (
    "切片已重新生成。由于切片变化，已清理旧证据结果和AI评分结果，"
    "请重新建立向量索引、重新检索证据并重新生成AI评分。"
)
PLAIN_CHUNK_LENGTH = 1500
_PLAIN_BREAKS = set("。！？；!?\n")


def split_plain_text(text: str, limit: int = PLAIN_CHUNK_LENGTH) -> list[str]:
    """Split text into contiguous pieces of about `limit` characters. No overlap and no dropped text."""
    if not text:
        return []
    parts: list[str] = []
    start = 0
    length = len(text)
    min_cut = max(1, int(limit * 0.6))
    while start < length:
        if length - start <= limit:
            parts.append(text[start:])
            break
        window = text[start : start + limit]
        cut_at = 0
        for index in range(len(window) - 1, min_cut - 1, -1):
            if window[index] in _PLAIN_BREAKS:
                cut_at = index + 1
                break
        if cut_at <= 0:
            cut_at = limit
        parts.append(text[start : start + cut_at])
        start += cut_at
    return parts


def _pages_for_span(spans: list[tuple[int, int, int]], start: int, end: int) -> tuple[int | None, int | None]:
    pages = [page for span_start, span_end, page in spans if span_end > start and span_start < end]
    if not pages:
        return None, None
    return pages[0], pages[-1]


@dataclass
class Section:
    title: str
    title_path: str
    level: int
    page_start: int
    page_end: int
    lines: list[str] = field(default_factory=list)
    is_fallback_section: bool = False
    fallback_reason: str = ""
    source_heading_level: int = 0

    @property
    def content(self) -> str:
        return "\n".join(self.lines).strip()


class ChunkService:
    MAX_CHUNK_LENGTH = 3000
    TARGET_CHUNK_LENGTH = 2400

    SPECIAL_TITLES = {
        "评分标准",
        "评审办法",
        "商务部分",
        "技术部分",
        "报价部分",
        "资格审查",
        "类似项目案例",
        "项目团队",
        "售后服务",
        "实施方案",
        "服务承诺",
        "企业资质",
        "人员资质",
    }

    def generate_chunks(
        self,
        project_id: int,
        file_id: int,
        result_json_path: str,
        strategy: dict | None = None,
        version_key: str | None = None,
    ) -> tuple[list[dict], Path]:
        result_path = Path(result_json_path)
        pages, source = self._load_pages(result_path, file_id=file_id)
        if not pages:
            raise ValueError("未找到可切片内容")
        self._log_pages_for_chunking(file_id, pages, source)

        if strategy and strategy.get("chunk_mode") == "plain":
            chunks = self._build_plain_chunks(pages, source=source)
        else:
            chunks = self._build_strategy_chunks(pages, strategy, source)
        source_data = self._read_result_json(result_path)
        if source_data.get("page_numbers_verified") is False:
            source_pages = {int(page.get("page_no") or 0): page for page in source_data.get("pages") or []}
            for chunk in chunks:
                start, end = chunk.get("page_start"), chunk.get("page_end")
                metadata = dict(chunk.get("metadata") or {})
                metadata["page_numbers_verified"] = False
                metadata["source_location"] = source_data.get("source_location") or "document"
                sheets = [source_pages[index].get("source_sheet") for index in range(start or 0, (end or 0) + 1)
                          if index in source_pages and source_pages[index].get("source_sheet")]
                if sheets:
                    metadata["source_sheets"] = list(dict.fromkeys(sheets))
                chunk["metadata"] = metadata
                chunk["page_start"] = None
                chunk["page_end"] = None
        preview = (chunks[0]["content"] if chunks else "")[:500]
        logger.info(
            "切片生成预览 file_id=%s chunk_count=%s first500=%s",
            file_id,
            len(chunks),
            preview.replace("\n", " "),
        )
        output_path = result_path.parent / (f"chunks-{version_key}.json" if version_key else "chunks.json")
        self.write_chunks_file(project_id, file_id, chunks, output_path)
        return chunks, output_path

    def _build_strategy_chunks(self, pages: list[dict], strategy: dict | None, source: str) -> list[dict]:
        sections = []
        selected_pattern_key = ""
        selected_chunk_level = 1
        if strategy:
            sections = self._build_sections_from_strategy(pages, strategy)
            selected_pattern_key = str(strategy.get("selected_pattern_key") or "")
            selected_chunk_level = int(strategy.get("selected_chunk_level") or 1)
        if not sections:
            use_blocks = any(page_has_blocks(page) for page in pages)
            if use_blocks:
                sections = self._build_sections_from_blocks(pages)
                source = f"{source}_blocks" if source != "none" else "result_json_blocks"
            else:
                sections = self._build_sections(pages)
        fallback_by_page = False
        if not sections:
            sections = self._build_page_sections(pages)
            fallback_by_page = True
        return self._sections_to_chunks(
            sections,
            fallback_by_page=fallback_by_page,
            source=source,
            pages_by_no={page["page_no"]: page for page in pages},
            selected_pattern_key=selected_pattern_key,
            selected_chunk_level=selected_chunk_level,
        )

    def _build_plain_chunks(self, pages: list[dict], source: str) -> list[dict]:
        """Cover the parsed text in order, about 1500 characters each, without inventing headings."""
        parts: list[str] = []
        spans: list[tuple[int, int, int]] = []
        for page in pages:
            text = str(page.get("text") or "")
            if not text:
                continue
            if parts:
                parts.append("\n")
            start = sum(len(part) for part in parts)
            parts.append(text)
            spans.append((start, start + len(text), int(page.get("page_no") or 1)))
        full_text = "".join(parts)
        pieces = split_plain_text(full_text, PLAIN_CHUNK_LENGTH)
        chunks = []
        cursor = 0
        total = len(pieces)
        for index, content in enumerate(pieces, start=1):
            end = cursor + len(content)
            page_start, page_end = _pages_for_span(spans, cursor, end)
            label = f"片段{index}"
            chunks.append(
                {
                    "chunk_index": index,
                    "title": label,
                    "title_path": label,
                    "level": 1,
                    "content": content,
                    "page_start": page_start,
                    "page_end": page_end,
                    "content_length": len(content),
                    "chunk_type": "plain",
                    "section_title": None,
                    "section_path": None,
                    "chunk_part_index": index,
                    "chunk_part_total": total,
                    "chunk_level_rule": None,
                    "metadata": {
                        "source": source,
                        "chunk_mode": "plain",
                        "target_length": PLAIN_CHUNK_LENGTH,
                        "section_title": None,
                    },
                }
            )
            cursor = end
        return chunks

    def plan_sections_from_outline(
        self,
        outline_tree: list[dict],
        selected_pattern_key: str,
        level_rules: list[dict],
        selected_chunk_level: int,
    ) -> list[dict]:
        """按确认大纲与切片层级规划 section（含目标层级与 fallback section）。"""
        ordered = sorted(outline_tree or [], key=lambda item: int(item.get("line_start") or 0))
        if not ordered or not selected_pattern_key:
            return []

        max_line = max(int(item.get("line_start") or 0) for item in ordered) + 1
        parent_pattern_key = None
        if int(selected_chunk_level) > 1:
            parent_pattern_key = self._pattern_key_for_level(level_rules, int(selected_chunk_level) - 1)

        if parent_pattern_key:
            containers = [item for item in ordered if item.get("pattern_key") == parent_pattern_key]
        else:
            containers = [
                {
                    "line_start": 0,
                    "title": "全文",
                    "title_path": "全文",
                    "level": 0,
                    "page_start": int(ordered[0].get("page_start") or 1),
                    "page_end": int(ordered[-1].get("page_end") or ordered[-1].get("page_start") or 1),
                }
            ]

        plans: list[dict] = []
        if parent_pattern_key and containers:
            first_start = int(containers[0].get("line_start") or 0)
            if first_start > 0:
                plans.append(
                    self._make_section_plan(
                        title="文首未细分内容",
                        title_path="文首未细分内容",
                        level=0,
                        line_start=0,
                        line_end=first_start,
                        page_start=int(ordered[0].get("page_start") or 1),
                        page_end=int(containers[0].get("page_start") or 1),
                        is_fallback=True,
                        fallback_reason="preamble",
                        source_heading_level=0,
                    )
                )

        for index, container in enumerate(containers):
            container_start = int(container.get("line_start") or 0)
            container_end = (
                int(containers[index + 1].get("line_start") or max_line)
                if index + 1 < len(containers)
                else max_line
            )
            plans.extend(
                self._plan_container_sections(
                    ordered,
                    container,
                    container_start,
                    container_end,
                    selected_pattern_key,
                )
            )
        return plans

    def _pattern_key_for_level(self, level_rules: list[dict], level_index: int) -> str | None:
        for rule in level_rules or []:
            if int(rule.get("level_index") or 0) == int(level_index):
                return str(rule.get("pattern_key") or "").strip() or None
        return None

    def _plan_container_sections(
        self,
        ordered: list[dict],
        container: dict,
        container_start: int,
        container_end: int,
        selected_pattern_key: str,
    ) -> list[dict]:
        container_path = str(container.get("title_path") or container.get("title") or "未命名章节")
        container_level = int(container.get("level") or 0)
        sub_nodes = [
            item
            for item in ordered
            if container_start < int(item.get("line_start") or 0) < container_end
        ]
        plans: list[dict] = []

        if not sub_nodes:
            if container_end > container_start + 1:
                plans.append(
                    self._make_section_plan(
                        title=f"{container_path} > 章内未细分内容",
                        title_path=f"{container_path} > 章内未细分内容",
                        level=container_level,
                        line_start=container_start,
                        line_end=container_end,
                        page_start=int(container.get("page_start") or 1),
                        page_end=int(container.get("page_end") or container.get("page_start") or 1),
                        is_fallback=True,
                        fallback_reason="no_target_in_container",
                        source_heading_level=container_level,
                    )
                )
            return plans

        first_child_line = int(sub_nodes[0].get("line_start") or 0)
        if first_child_line > container_start + 1:
            plans.append(
                self._make_section_plan(
                    title=f"{container_path} > 章内前置内容",
                    title_path=f"{container_path} > 章内前置内容",
                    level=container_level,
                    line_start=container_start,
                    line_end=first_child_line,
                    page_start=int(container.get("page_start") or 1),
                    page_end=int(sub_nodes[0].get("page_start") or container.get("page_start") or 1),
                    is_fallback=True,
                    fallback_reason="leading_content",
                    source_heading_level=container_level,
                )
            )

        position = 0
        while position < len(sub_nodes):
            node = sub_nodes[position]
            if node.get("pattern_key") == selected_pattern_key:
                end_line = (
                    int(sub_nodes[position + 1].get("line_start") or container_end)
                    if position + 1 < len(sub_nodes)
                    else container_end
                )
                plans.append(
                    self._make_section_plan(
                        title=str(node.get("title") or ""),
                        title_path=str(node.get("title_path") or node.get("title") or ""),
                        level=int(node.get("level") or 1),
                        line_start=int(node.get("line_start") or 0),
                        line_end=end_line,
                        page_start=int(node.get("page_start") or 1),
                        page_end=int(node.get("page_end") or node.get("page_start") or 1),
                        is_fallback=False,
                        fallback_reason="",
                        source_heading_level=int(node.get("level") or 1),
                        anchor_node=node,
                    )
                )
                position += 1
                continue

            fallback_nodes: list[dict] = []
            fallback_start = int(node.get("line_start") or 0)
            while position < len(sub_nodes) and sub_nodes[position].get("pattern_key") != selected_pattern_key:
                fallback_nodes.append(sub_nodes[position])
                position += 1
            fallback_end = (
                int(sub_nodes[position].get("line_start") or container_end)
                if position < len(sub_nodes)
                else container_end
            )
            fallback_title = self._build_fallback_section_title(container_path, fallback_nodes)
            plans.append(
                self._make_section_plan(
                    title=fallback_title,
                    title_path=fallback_title,
                    level=int(fallback_nodes[0].get("level") or container_level) if fallback_nodes else container_level,
                    line_start=fallback_start,
                    line_end=fallback_end,
                    page_start=int(fallback_nodes[0].get("page_start") or container.get("page_start") or 1),
                    page_end=int(fallback_nodes[-1].get("page_end") or fallback_nodes[-1].get("page_start") or 1),
                    is_fallback=True,
                    fallback_reason="between_targets",
                    source_heading_level=int(fallback_nodes[0].get("level") or container_level) if fallback_nodes else container_level,
                    fallback_nodes=fallback_nodes,
                )
            )
        return plans

    def _make_section_plan(
        self,
        *,
        title: str,
        title_path: str,
        level: int,
        line_start: int,
        line_end: int,
        page_start: int,
        page_end: int,
        is_fallback: bool,
        fallback_reason: str,
        source_heading_level: int,
        anchor_node: dict | None = None,
        fallback_nodes: list[dict] | None = None,
    ) -> dict:
        return {
            "title": title,
            "title_path": title_path,
            "level": level,
            "line_start": line_start,
            "line_end": line_end,
            "page_start": page_start,
            "page_end": page_end,
            "is_fallback_section": is_fallback,
            "fallback_reason": fallback_reason,
            "source_heading_level": source_heading_level,
            "anchor_node": anchor_node,
            "fallback_nodes": fallback_nodes or [],
        }

    def _build_fallback_section_title(self, container_path: str, nodes: list[dict]) -> str:
        if not nodes:
            return f"{container_path} > 未细分内容"
        if len(nodes) == 1:
            return f"{container_path} > {nodes[0].get('title') or '未细分内容'}"
        first_label = self._heading_short_label(str(nodes[0].get("title") or ""))
        last_label = self._heading_short_label(str(nodes[-1].get("title") or ""))
        if first_label and last_label and first_label != last_label:
            return f"{container_path} > {first_label}-{last_label} 未细分内容"
        return f"{container_path} > 未细分内容"

    def _heading_short_label(self, title: str) -> str:
        title = title.strip()
        if not title:
            return ""
        match = re.match(r"^([\d\.]+)", title)
        if match:
            return match.group(1).rstrip(".")
        match = re.match(r"^([一二三四五六七八九十百]+)", title)
        if match:
            return match.group(1)
        return title[:12]

    def estimate_plan_content_chars(self, plan: dict, ordered_outline: list[dict]) -> int:
        if plan.get("anchor_node") and not plan.get("is_fallback_section"):
            node = plan["anchor_node"]
            return max(1, int(node.get("content_chars") or 0) + len(str(node.get("title") or "")) + 1)

        total = 0
        for node in plan.get("fallback_nodes") or []:
            total += int(node.get("content_chars") or 0) + len(str(node.get("title") or "")) + 1

        if plan.get("fallback_reason") in {"leading_content", "preamble", "no_target_in_container"}:
            line_gap = max(0, int(plan.get("line_end") or 0) - int(plan.get("line_start") or 0) - 1)
            if line_gap > 0:
                total += line_gap * 40

        if total <= 0:
            for node in ordered_outline:
                line_start = int(node.get("line_start") or 0)
                if int(plan.get("line_start") or 0) < line_start < int(plan.get("line_end") or 0):
                    total += int(node.get("content_chars") or 0) + len(str(node.get("title") or "")) + 1
        return max(1, total)

    def _build_sections_from_strategy(self, pages: list[dict], strategy: dict) -> list[Section]:
        selected_pattern_key = str(strategy.get("selected_pattern_key") or "").strip()
        outline_tree = strategy.get("outline_tree") or []
        level_rules = strategy.get("level_rules") or []
        selected_chunk_level = int(strategy.get("selected_chunk_level") or 1)
        if not selected_pattern_key or not outline_tree:
            return []

        units = self._collect_ordered_chunk_units(pages)
        if not units:
            return []

        plans = self.plan_sections_from_outline(
            outline_tree,
            selected_pattern_key,
            level_rules,
            selected_chunk_level,
        )
        sections: list[Section] = []
        for plan in plans:
            start_line = int(plan.get("line_start") or 0)
            end_line = int(plan.get("line_end") or 0)
            inclusive_start = bool(plan.get("is_fallback_section")) and plan.get("fallback_reason") == "between_targets"
            content_lines = [
                str(unit["text"])
                for unit in units
                if unit.get("text")
                and self._unit_belongs_to_strategy_section(
                    unit,
                    start_line,
                    end_line,
                    inclusive_start=inclusive_start,
                )
            ]
            if not content_lines:
                content_lines = [str(plan.get("title") or "")]
            section_pages = [
                int(unit.get("page_no") or 1)
                for unit in units
                if self._unit_belongs_to_strategy_section(
                    unit,
                    start_line,
                    end_line,
                    inclusive_start=inclusive_start,
                )
            ]
            page_start = int(plan.get("page_start") or 1)
            page_end = max(section_pages) if section_pages else int(plan.get("page_end") or page_start)
            sections.append(
                Section(
                    title=str(plan.get("title") or ""),
                    title_path=str(plan.get("title_path") or plan.get("title") or ""),
                    level=int(plan.get("level") or 1),
                    page_start=page_start,
                    page_end=page_end,
                    lines=content_lines,
                    is_fallback_section=bool(plan.get("is_fallback_section")),
                    fallback_reason=str(plan.get("fallback_reason") or ""),
                    source_heading_level=int(plan.get("source_heading_level") or 0),
                )
            )
        return sections

    def _collect_ordered_chunk_units(self, pages: list[dict]) -> list[dict]:
        """Collect chunk body lines in source order while keeping title line indexes text-only.

        Outline recognition indexes only text lines, because image/table blocks must not become
        titles. Non-text units carry the count of text lines already seen so they can be placed
        into the correct section without participating in heading detection.
        """
        units: list[dict] = []
        text_line_index = 0
        for page in sorted(pages, key=lambda item: int(item.get("page_no") or 0)):
            page_no = int(page.get("page_no") or 1)
            blocks = sorted(page.get("blocks") or [], key=lambda item: item.get("position_order", 0))
            if blocks:
                for block in blocks:
                    btype = block.get("type")
                    if btype == "text":
                        for raw_line in str(block.get("text") or "").splitlines():
                            line = self._clean_line(raw_line)
                            if not line:
                                continue
                            units.append(
                                {
                                    "text": line,
                                    "page_no": page_no,
                                    "text_line_index": text_line_index,
                                    "after_text_index": text_line_index + 1,
                                    "block_type": "text",
                                }
                            )
                            text_line_index += 1
                        continue

                    if btype == "table":
                        chunk_lines = [
                            self._clean_line(line)
                            for line in blocks_to_chunk_lines([block])
                            if self._clean_line(line)
                        ]
                        for line in chunk_lines:
                            units.append(
                                {
                                    "text": line,
                                    "page_no": page_no,
                                    "text_line_index": None,
                                    "after_text_index": text_line_index,
                                    "block_type": btype,
                                }
                            )
                        continue
                    if btype in {"image_ocr", "image"}:
                        continue
                continue

            merged = page.get("merged_text") or page.get("text") or ""
            for raw_line in merged.splitlines():
                line = self._clean_line(raw_line)
                if not line:
                    continue
                units.append(
                    {
                        "text": line,
                        "page_no": page_no,
                        "text_line_index": text_line_index,
                        "after_text_index": text_line_index + 1,
                        "block_type": "text",
                    }
                )
                text_line_index += 1
        return units

    def _unit_belongs_to_strategy_section(
        self,
        unit: dict,
        start_line: int,
        next_start: int,
        *,
        inclusive_start: bool = False,
    ) -> bool:
        text_line_index = unit.get("text_line_index")
        if text_line_index is not None:
            index = int(text_line_index)
            if inclusive_start:
                return start_line <= index < next_start
            return start_line < index < next_start
        after_text_index = int(unit.get("after_text_index") or 0)
        return start_line < after_text_index <= next_start

    def write_chunks_file(self, project_id: int, file_id: int, chunks: list[dict], output_path: Path) -> None:
        output_path.write_text(
            json_dumps_safe(
                {
                    "file_id": file_id,
                    "project_id": project_id,
                    "total_chunks": len(chunks),
                    "chunks": chunks,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def _read_result_json(self, result_path: Path) -> dict:
        if not result_path.exists():
            raise ValueError(f"result.json 不存在：{result_path}")

        try:
            raw_text = result_path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise ValueError(f"result.json 读取失败：无法读取文件 {result_path}，{exc}") from exc

        if not raw_text.strip():
            raise ValueError(f"result.json 读取失败：文件为空（{result_path}）")

        try:
            content = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"result.json 读取失败：JSON 格式错误（{result_path}，第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
            ) from exc
        except Exception as exc:
            raise ValueError(f"result.json 读取失败：{exc}") from exc

        if not isinstance(content, dict):
            raise ValueError(
                f"result.json 读取失败：根节点必须为 JSON 对象，当前为 {type(content).__name__}（{result_path}）"
            )
        return content

    def _load_pages(self, result_path: Path, file_id: int | None = None) -> tuple[list[dict], str]:
        json_error: ValueError | None = None
        data: dict = {}
        logger.info(
            "切片数据源检查 file_id=%s result_json_path=%s exists=%s",
            file_id,
            result_path,
            result_path.exists(),
        )

        if result_path.exists():
            try:
                data = self._read_result_json(result_path)
                self._log_table_diagnostics(file_id=file_id, result_path=result_path, data=data)
                pages = self._extract_pages(data)
                if pages:
                    return pages, "result_json_pages"

                mineru_pages = self._extract_pages_from_result_data(data)
                if mineru_pages:
                    return mineru_pages, "result_json_mineru_pages"
            except ValueError as exc:
                json_error = exc

        result_txt = result_path.parent / "result.txt"
        text_pages = self._load_text_file_pages(result_txt, is_markdown=False)
        if text_pages:
            logger.warning(
                "切片回退到 result.txt：file_id=%s（result.json 无有效 pages）",
                file_id,
            )
            return text_pages, "result_txt"

        result_md = result_path.parent / "result.md"
        markdown_pages = self._load_text_file_pages(result_md, is_markdown=True)
        if markdown_pages:
            logger.warning(
                "切片回退到 result.md：file_id=%s（result.json 无有效 pages）",
                file_id,
            )
            return markdown_pages, "result_md"

        if json_error is not None:
            raise json_error
        return [], "none"

    def _log_table_diagnostics(self, *, file_id: int | None, result_path: Path, data: dict) -> None:
        tables = data.get("tables") or []
        logger.info(
            "切片数据源详情 file_id=%s path=%s read_result_json=%s table_count=%s",
            file_id,
            result_path,
            True,
            len(tables),
        )
        for idx, table in enumerate(tables, start=1):
            rows = table.get("rows") or []
            image_cells = 0
            image_items = 0
            for row in rows:
                for cell in row.get("cells") or []:
                    images = cell.get("images") or []
                    if images:
                        image_cells += 1
                        image_items += len(images)
            logger.info(
                "切片表格诊断 file_id=%s idx=%s table_id=%s page_no=%s has_structured=%s has_corrected=%s image_cells=%s image_items=%s",
                file_id,
                idx,
                table.get("table_id"),
                table.get("page_no"),
                bool(table.get("rows")),
                bool(table.get("corrected_table_json")),
                image_cells,
                image_items,
            )

    def _extract_pages_from_result_data(self, data: dict) -> list[dict]:
        pages = extract_pages_from_mineru_json(data)
        if not pages:
            return []
        return self._extract_pages({"pages": pages})

    def _extract_pages(self, data: dict) -> list[dict]:
        pages = data.get("pages") or []
        root_tables = data.get("tables") or []
        table_blocks_by_page = self._build_root_table_blocks(root_tables)
        if not pages and table_blocks_by_page:
            pages = [
                {
                    "page_no": page_no,
                    "text": "",
                    "merged_text": "",
                    "blocks": blocks,
                    "images": [],
                }
                for page_no, blocks in sorted(table_blocks_by_page.items())
            ]
        normalized_pages = []
        for index, page in enumerate(pages, start=1):
            page_no = page.get("page_no") or index
            blocks = list(page.get("blocks") or [])
            extra_table_blocks = table_blocks_by_page.get(int(page_no), [])
            if extra_table_blocks:
                existing_table_ids = {str(block.get("table_id") or "") for block in blocks if block.get("type") == "table"}
                for table_block in extra_table_blocks:
                    table_id = str(table_block.get("table_id") or "")
                    if table_id and table_id in existing_table_ids:
                        continue
                    blocks.append(table_block)
            if blocks:
                chunk_lines = blocks_to_chunk_lines(blocks)
                chunk_text = "\n".join(chunk_lines).strip()
            else:
                chunk_text = page_text_for_chunk(page)
            if not chunk_text:
                continue

            normalized_pages.append(
                {
                    "page_no": int(page_no),
                    "text": chunk_text,
                    "merged_text": chunk_text,
                    "blocks": blocks,
                    "source_text_len": len(str(page.get("text") or "")),
                    "source_merged_len": len(str(page.get("merged_text") or "")),
                }
            )
        return normalized_pages

    def _build_root_table_blocks(self, tables: list[dict]) -> dict[int, list[dict]]:
        by_page: dict[int, list[dict]] = {}
        for index, table in enumerate(tables or [], start=1):
            table_obj = table.get("corrected_table_json") or table.get("structured_table_json") or table
            if not isinstance(table_obj, dict):
                table_obj = {}
            table_lines = structured_table_to_chunk_text(table_obj, fallback_text=table.get("plain_text") or "")
            table_text = "\n".join(table_lines).strip()
            if not table_text:
                continue
            page_no = int(table.get("page_no") or table_obj.get("page_no") or 1)
            block = make_table_block(
                table_text,
                position_order=index,
                page_no=page_no,
                table_id=table.get("table_id"),
                title=table.get("title") or table_obj.get("title"),
                markdown_table=table.get("markdown_table"),
                structured_table_json=table_obj,
            )
            by_page.setdefault(page_no, []).append(block)
        for blocks in by_page.values():
            blocks.sort(key=lambda item: item.get("position_order", 0))
        return by_page

    def _log_pages_for_chunking(self, file_id: int, pages: list[dict], source: str) -> None:
        logger.info("生成切片 file_id=%s source=%s page_count=%s", file_id, source, len(pages))
        for page in pages:
            logger.info(
                "切片页文本 file_id=%s page_no=%s text_len=%s merged_len=%s chunk_len=%s",
                file_id,
                page.get("page_no"),
                page.get("source_text_len", len(str(page.get("text") or ""))),
                page.get("source_merged_len", len(str(page.get("merged_text") or ""))),
                len(str(page.get("text") or "")),
            )

    def _load_text_file_pages(self, path: Path, is_markdown: bool) -> list[dict]:
        if not path.exists():
            return []

        text = path.read_text(encoding="utf-8", errors="ignore").strip()
        if not text:
            return []

        if is_markdown:
            text = self._markdown_to_plain_text(text)

        return self._split_text_into_pages(text)

    def _split_text_into_pages(self, text: str) -> list[dict]:
        page_pattern = re.compile(r"【第(\d+)页】")
        matches = list(page_pattern.finditer(text))
        if not matches:
            return [{"page_no": 1, "text": text.strip(), "merged_text": text.strip()}] if text.strip() else []

        pages = []
        for index, match in enumerate(matches):
            page_no = int(match.group(1))
            start = match.end()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            page_text = text[start:end].strip()
            if page_text:
                pages.append({"page_no": page_no, "text": page_text, "merged_text": page_text})
        return pages

    def _markdown_to_plain_text(self, text: str) -> str:
        text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
        text = re.sub(r"__(.*?)__", r"\1", text)
        text = re.sub(r"`([^`]*)`", r"\1", text)
        text = re.sub(r"!\[[^\]]*]\([^)]*\)", "", text)
        text = re.sub(r"\[([^\]]+)]\([^)]*\)", r"\1", text)
        return text.strip()

    def _build_sections_from_blocks(self, pages: list[dict]) -> list[Section]:
        sections: list[Section] = []
        title_stack: list[dict] = []
        current = self._new_section("未命名章节", 1, pages[0]["page_no"], title_stack)
        found_title = False

        for page in pages:
            page_no = page["page_no"]
            blocks = sorted(page.get("blocks") or [], key=lambda item: item.get("position_order", 0))
            for block in blocks:
                btype = block.get("type")
                if btype in {"image_ocr", "image"}:
                    current.page_end = page_no
                    continue

                if btype == "table":
                    table_lines = blocks_to_chunk_lines([block])
                    for raw_line in table_lines:
                        line = self._clean_line(raw_line)
                        if line:
                            current.lines.append(line)
                    current.page_end = page_no
                    continue

                allow_title = block.get("allow_as_title", True)
                for raw_line in (block.get("text") or "").splitlines():
                    line = self._clean_line(raw_line)
                    if not line:
                        continue
                    if allow_title:
                        title_info = self._detect_title(line)
                        if title_info:
                            found_title = True
                            self._append_section_if_valid(sections, current)
                            level = title_info["level"]
                            title_stack = [item for item in title_stack if item["level"] < level]
                            title_stack.append({"level": level, "title": title_info["title"]})
                            current = self._new_section(title_info["title"], level, page_no, title_stack)
                            continue
                    current.lines.append(line)
                    current.page_end = page_no

        self._append_section_if_valid(sections, current)
        if not found_title:
            return []
        return sections

    def _build_sections(self, pages: list[dict]) -> list[Section]:
        sections: list[Section] = []
        title_stack: list[dict] = []
        current = self._new_section("未命名章节", 1, pages[0]["page_no"], title_stack)
        found_title = False

        for page in pages:
            page_no = page["page_no"]
            merged = page.get("merged_text") or page.get("text") or ""
            for raw_line in merged.splitlines():
                line = self._clean_line(raw_line)
                if not line:
                    continue

                title_info = self._detect_title(line)
                if title_info:
                    found_title = True
                    self._append_section_if_valid(sections, current)
                    level = title_info["level"]
                    title_stack = [item for item in title_stack if item["level"] < level]
                    title_stack.append({"level": level, "title": title_info["title"]})
                    current = self._new_section(title_info["title"], level, page_no, title_stack)
                    continue

                current.lines.append(line)
                current.page_end = page_no

        self._append_section_if_valid(sections, current)
        if not found_title:
            return []
        return sections

    def _build_page_sections(self, pages: list[dict]) -> list[Section]:
        sections = []
        for page in pages:
            title = f"第{page['page_no']}页"
            section = Section(
                title=title,
                title_path=title,
                level=1,
                page_start=page["page_no"],
                page_end=page["page_no"],
                lines=[page["text"]],
            )
            sections.append(section)
        return sections

    def _sections_to_chunks(
        self,
        sections: list[Section],
        fallback_by_page: bool = False,
        source: str = "unknown",
        pages_by_no: dict | None = None,
        selected_pattern_key: str = "",
        selected_chunk_level: int = 1,
    ) -> list[dict]:
        chunks = []
        chunk_index = 1
        for section in sections:
            content = section.content or section.title
            chunk_type = "page" if fallback_by_page else "section"
            base_metadata = {
                "source": source,
                "chunk_level_rule": selected_pattern_key or "",
                "selected_chunk_level": selected_chunk_level,
                "section_title": section.title,
                "section_path": section.title_path,
                "source_heading_level": section.source_heading_level,
                "is_fallback_section": section.is_fallback_section,
                "fallback_reason": section.fallback_reason or None,
            }
            split_parts = (
                [content]
                if len(content) <= self.MAX_CHUNK_LENGTH
                else self.split_long_section(content)
            )
            total_parts = len(split_parts)
            for part_index, part in enumerate(split_parts, start=1):
                if len(part) > self.MAX_CHUNK_LENGTH:
                    part = part[: self.MAX_CHUNK_LENGTH]
                chunks.append(
                    self._build_chunk(
                        chunk_index,
                        section,
                        part,
                        chunk_type,
                        {**base_metadata, "part_index": part_index, "part_total": total_parts},
                        part_index=part_index,
                        part_total=total_parts,
                        chunk_level_rule=selected_pattern_key,
                    )
                )
                chunk_index += 1
        return chunks

    def split_long_section(self, content: str) -> list[str]:
        """将超长 section 安全拆分为多个不超过 MAX_CHUNK_LENGTH 的片段。"""
        return self._split_long_content(content)

    def _build_chunk(
        self,
        chunk_index: int,
        section: Section,
        content: str,
        chunk_type: str,
        metadata: dict,
        part_index: int = 1,
        part_total: int = 1,
        chunk_level_rule: str = "",
    ) -> dict:
        display_title = section.title
        if part_total > 1:
            display_title = f"{section.title}（第{part_index}/{part_total}段）"
        return {
            "chunk_index": chunk_index,
            "title": display_title,
            "title_path": section.title_path,
            "level": section.level,
            "content": content,
            "page_start": section.page_start,
            "page_end": section.page_end,
            "content_length": len(content),
            "chunk_type": chunk_type,
            "section_title": section.title,
            "section_path": section.title_path,
            "chunk_part_index": part_index,
            "chunk_part_total": part_total,
            "chunk_level_rule": chunk_level_rule or None,
            "metadata": metadata,
        }

    def _split_long_content(self, content: str) -> list[str]:
        paragraph_parts = self._split_by_paragraphs(content)
        parts: list[str] = []
        for paragraph in paragraph_parts:
            if len(paragraph) <= self.MAX_CHUNK_LENGTH:
                parts.append(paragraph)
            else:
                parts.extend(self._split_by_lines(paragraph))
        final_parts: list[str] = []
        for part in parts:
            if len(part) <= self.MAX_CHUNK_LENGTH:
                final_parts.append(part)
            else:
                final_parts.extend(self._split_by_chars(part))
        return final_parts or [content[: self.MAX_CHUNK_LENGTH]]

    def _split_by_paragraphs(self, content: str) -> list[str]:
        paragraphs = [paragraph.strip() for paragraph in re.split(r"\n\s*\n", content) if paragraph.strip()]
        if not paragraphs:
            return [content]
        parts: list[str] = []
        current = ""
        for paragraph in paragraphs:
            if not current:
                current = paragraph
                continue
            if len(current) + len(paragraph) + 2 <= self.TARGET_CHUNK_LENGTH:
                current = f"{current}\n\n{paragraph}"
            else:
                parts.append(current)
                current = paragraph
        if current:
            parts.append(current)
        return parts

    def _split_by_lines(self, content: str) -> list[str]:
        lines = content.splitlines()
        parts: list[str] = []
        current = ""
        for line in lines:
            if not current:
                current = line
                continue
            if len(current) + len(line) + 1 <= self.TARGET_CHUNK_LENGTH:
                current = f"{current}\n{line}"
            else:
                if len(current) > self.MAX_CHUNK_LENGTH:
                    parts.extend(self._split_by_chars(current))
                else:
                    parts.append(current)
                current = line
        if current:
            if len(current) > self.MAX_CHUNK_LENGTH:
                parts.extend(self._split_by_chars(current))
            else:
                parts.append(current)
        return parts

    def _split_by_chars(self, content: str) -> list[str]:
        return [
            content[index : index + self.TARGET_CHUNK_LENGTH]
            for index in range(0, len(content), self.TARGET_CHUNK_LENGTH)
        ]

    def _detect_title(self, line: str) -> dict | None:
        if len(line) > 80:
            return None

        patterns = [
            (r"^(第[一二三四五六七八九十百千万\d]+[章节]\s*.+)$", 1),
            (r"^([一二三四五六七八九十]+、\s*.+)$", 1),
            (r"^(（[一二三四五六七八九十]+）\s*.+)$", 2),
            (r"^(\d+(?:\.\d+){3,})[\.、]?\s*(.+)$", 5),
            (r"^(\d+(?:\.\d+){2})[\.、]?\s*(.+)$", 4),
            (r"^(\d+\.\d+)[\.、]?\s*(.+)$", 3),
            (r"^(\d+)[\.、]\s*(.+)$", 2),
        ]

        for pattern, level in patterns:
            match = re.match(pattern, line)
            if match:
                if pattern.startswith("^(\\d+"):
                    title = line
                    if "." in match.group(1):
                        level = min(match.group(1).count(".") + 2, 5)
                    return {"title": title, "level": level}
                return {"title": match.group(1).strip(), "level": level}

        special_match = self._detect_special_title(line)
        if special_match:
            return special_match
        return None

    def _detect_special_title(self, line: str) -> dict | None:
        normalized = re.sub(r"[:：\s]+$", "", line)
        if normalized in self.SPECIAL_TITLES:
            return {"title": normalized, "level": 3}

        for special_title in self.SPECIAL_TITLES:
            if normalized.startswith(special_title) and len(normalized) <= len(special_title) + 12:
                return {"title": normalized, "level": 3}
        return None

    def _new_section(self, title: str, level: int, page_no: int, title_stack: list[dict]) -> Section:
        title_path = " > ".join(item["title"] for item in title_stack) if title_stack else title
        return Section(
            title=title,
            title_path=title_path,
            level=level,
            page_start=page_no,
            page_end=page_no,
        )

    def _append_section_if_valid(self, sections: list[Section], section: Section) -> None:
        if section.content:
            sections.append(section)

    def _clean_line(self, line: str) -> str:
        return re.sub(r"\s+", " ", line.strip())

    def clear_file_chunks_and_downstream(
        self,
        db: Session,
        file_id: int,
        *,
        delete_vectors: bool = True,
        selection_hash: str | None = None,
    ) -> dict:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")

        project_id = uploaded_file.project_id
        chunk_ids = [
            row[0]
            for row in db.query(DocumentChunk.id).filter(DocumentChunk.file_id == file_id).all()
        ]
        result = {
            "file_id": file_id,
            "project_id": project_id,
            "chunk_ids": chunk_ids,
            "evidence_deleted": 0,
            "chunks_deleted": 0,
            "ai_scores_deleted": 0,
            "score_items_cleared": 0,
            "vectors_deleted": 0,
        }
        if not chunk_ids:
            return result

        evidence_query = db.query(EvidenceCandidate).filter(EvidenceCandidate.chunk_id.in_(chunk_ids))
        if selection_hash:
            evidence_query = evidence_query.filter(EvidenceCandidate.selection_hash == selection_hash)
        result["evidence_deleted"] = evidence_query.delete(synchronize_session=False)

        score_item_query = db.query(ScoreItem).filter(
            ScoreItem.source_chunk_id.in_(chunk_ids),
            ScoreItem.file_id == file_id,
        )
        if selection_hash:
            score_item_query = score_item_query.filter(ScoreItem.selection_hash == selection_hash)
        affected_score_item_ids = [row[0] for row in score_item_query.with_entities(ScoreItem.id).all()]
        result["score_items_cleared"] = score_item_query.update(
            {ScoreItem.source_chunk_id: None},
            synchronize_session=False,
        )

        ai_score_query = db.query(AIScoreResult)
        if selection_hash:
            ai_score_query = ai_score_query.filter(AIScoreResult.selection_hash == selection_hash)
        elif affected_score_item_ids:
            ai_score_query = ai_score_query.filter(AIScoreResult.score_item_id.in_(affected_score_item_ids))
        else:
            ai_score_query = None
        if ai_score_query is not None:
            result["ai_scores_deleted"] = ai_score_query.delete(synchronize_session=False)
        if delete_vectors:
            result["vectors_deleted"] = vector_store_service.delete_chunk_ids(project_id, chunk_ids)
        result["chunks_deleted"] = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.file_id == file_id)
            .delete(synchronize_session=False)
        )
        logger.info(
            "清理切片下游：file_id=%s chunk_ids=%s evidence=%s chunks=%s ai_scores=%s vectors=%s",
            file_id,
            len(chunk_ids),
            result["evidence_deleted"],
            result["chunks_deleted"],
            result["ai_scores_deleted"],
            result["vectors_deleted"],
        )
        return result

    def persist_file_chunks(self, db: Session, uploaded_file: UploadedFile, chunks: list[dict], *, version_key=None) -> int:
        for chunk in chunks:
            metadata = dict(chunk.get("metadata") or {})
            if version_key:
                metadata[VERSION_FIELD] = version_key
            else:
                metadata.pop(VERSION_FIELD, None)
            db.add(
                DocumentChunk(
                    project_id=uploaded_file.project_id,
                    file_id=uploaded_file.id,
                    chunk_index=chunk["chunk_index"],
                    title=chunk["title"],
                    title_path=chunk["title_path"],
                    level=chunk["level"],
                    content=chunk["content"],
                    page_start=chunk["page_start"],
                    page_end=chunk["page_end"],
                    content_length=chunk["content_length"],
                    chunk_type=chunk["chunk_type"],
                    section_title=chunk.get("section_title"),
                    section_path=chunk.get("section_path"),
                    chunk_part_index=int(chunk.get("chunk_part_index") or 1),
                    chunk_part_total=int(chunk.get("chunk_part_total") or 1),
                    chunk_level_rule=chunk.get("chunk_level_rule"),
                    metadata_json=json_dumps_safe(metadata),
                )
            )
        return len(chunks)

    def replace_file_chunks(
        self,
        db: Session,
        uploaded_file: UploadedFile,
        chunks: list[dict],
        chunks_path: Path | str | None = None,
        *,
        selection_hash: str | None = None,
    ) -> dict:
        try:
            if db.query(DocumentChunk.id).filter(
                DocumentChunk.file_id == uploaded_file.id, version_expression().isnot(None),
            ).first():
                raise ValueError("已有评标引用版本化切片，请在评标工作台重新选择切片策略")
            cleanup = self.clear_file_chunks_and_downstream(
                db,
                uploaded_file.id,
                delete_vectors=False,
                selection_hash=selection_hash,
            )
            chunk_count = self.persist_file_chunks(db, uploaded_file, chunks)
            db.commit()
        except Exception:
            db.rollback()
            raise

        if cleanup["chunk_ids"]:
            try:
                cleanup["vectors_deleted"] = vector_store_service.delete_chunk_ids(
                    cleanup["project_id"],
                    cleanup["chunk_ids"],
                )
            except Exception as exc:
                logger.warning(
                    "Chroma 向量清理失败（请重新建立向量索引）：file_id=%s error=%s",
                    uploaded_file.id,
                    exc,
                )
            message = CHUNK_REGENERATE_HINT
        elif chunks and all(chunk["chunk_type"] == "page" for chunk in chunks):
            message = "未识别到有效章节，已按页生成切片"
        else:
            message = "success"

        return {
            "file_id": uploaded_file.id,
            "project_id": uploaded_file.project_id,
            "chunk_count": chunk_count,
            "chunks_path": str(chunks_path) if chunks_path else None,
            "message": message,
            "cleanup": cleanup,
        }


chunk_service = ChunkService()
