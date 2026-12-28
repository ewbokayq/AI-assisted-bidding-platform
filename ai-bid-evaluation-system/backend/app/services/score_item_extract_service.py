import json
import logging
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models.ai_score_result import AIScoreResult
from app.models.document_chunk import DocumentChunk
from app.services.chunk_versions import chunk_filter
from app.models.parsed_document import ParsedDocument
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.models.structured_score_rule import StructuredScoreRule
from app.models.uploaded_file import UploadedFile
from app.services.llm_client import IntranetLLMError, llm_client
from app.services.score_table_extract_service import extract_score_tables, load_score_tables
from app.services.structured_score_rule_service import EXCEL_EXTENSIONS, structured_score_rule_service
from app.services.tender_aspect_policy import (
    aspect_name_from_filename,
    is_allowed_tender_excel,
    validate_tender_upload_filename,
)


logger = logging.getLogger(__name__)

SCORE_RULES_CLEANUP_HINT = (
    "评分规则已重新提取。由于规则变化，已清理旧证据结果和AI评分结果，"
    "请重新建立向量索引、重新检索证据并重新生成AI评分。"
)

# Legacy archive marker written before is_archived existed. Kept for migration/compat only.
_LEGACY_PRESERVED_RE = re.compile(r"^preserved:(.+):item:(\d+)$")


class ScoreItemExtractService:
    @staticmethod
    def restore_selection_hash_from_legacy_preserved(value: str | None) -> str | None:
        """Peel legacy preserved:...:item:ID wrappers until the original hash remains."""
        if value is None:
            return None
        current = str(value)
        for _ in range(32):
            match = _LEGACY_PRESERVED_RE.match(current)
            if not match:
                break
            current = match.group(1)
        return current

    @staticmethod
    def _history_referenced_score_item_ids(db: Session, score_item_ids: list[int]) -> set[int]:
        """Return score_item IDs that history tables still reference (must not DELETE)."""
        ids = [int(item_id) for item_id in score_item_ids if item_id is not None]
        if not ids:
            return set()
        referenced: set[int] = set()
        try:
            from app.models.history_improvement_suggestion import HistoryImprovementSuggestion
            from app.models.history_manual_score import HistoryManualScore

            for model in (HistoryImprovementSuggestion, HistoryManualScore):
                rows = (
                    db.query(model.score_item_id)
                    .filter(model.score_item_id.in_(ids))
                    .distinct()
                    .all()
                )
                referenced.update(int(row[0]) for row in rows if row and row[0] is not None)
        except Exception:
            logger.exception("查询历史引用的 score_item_id 失败，将保守跳过删除")
            # Fail closed: treat all as referenced so we never hard-delete on probe failure.
            return set(ids)
        return referenced

    @staticmethod
    def _archive_score_items_for_history(db: Session, items: list[ScoreItem]) -> int:
        """Keep row IDs + original selection_hash; mark archived so live queries skip them.

        selection_hash must remain the stable file-combination fingerprint (≤64 chars).
        Archive state lives in is_archived / archived_at — never encoded into selection_hash.
        """
        archived = 0
        now = datetime.utcnow()
        for item in items:
            if bool(getattr(item, "is_archived", False)):
                continue
            # Restore any legacy preserved:* marker left by the old archive scheme.
            restored = ScoreItemExtractService.restore_selection_hash_from_legacy_preserved(
                item.selection_hash
            )
            if restored is not None and restored != item.selection_hash:
                if len(restored) > 64:
                    raise ValueError(
                        f"无法归档 score_item id={item.id}：还原后的 selection_hash 仍超过 64 字符"
                    )
                item.selection_hash = restored
            item.is_archived = True
            item.archived_at = now
            archived += 1
        if archived:
            db.flush()
        return archived

    def _delete_or_preserve_score_items(self, db: Session, query) -> tuple[int, int]:
        """Delete unreferenced live score_items; soft-archive rows still used by history FKs.

        Returns (deleted_count, preserved_count).
        """
        rows = query.all()
        if not rows:
            return 0, 0
        ids = [int(row.id) for row in rows]
        referenced = self._history_referenced_score_item_ids(db, ids)
        to_preserve = [row for row in rows if int(row.id) in referenced]
        to_delete_ids = [item_id for item_id in ids if item_id not in referenced]
        preserved = self._archive_score_items_for_history(db, to_preserve)
        deleted = 0
        if to_delete_ids:
            deleted = (
                db.query(ScoreItem)
                .filter(ScoreItem.id.in_(to_delete_ids))
                .delete(synchronize_session=False)
            )
        return int(deleted or 0), int(preserved or 0)

    SECTION_KEYWORDS = [
        "评分标准",
        "评审办法",
        "评分办法",
        "评标办法",
        "评标细则",
        "评审细则",
        "综合评分",
        "综合评分法",
        "商务评分",
        "技术评分",
        "价格评分",
        "报价评分",
        "详细评审",
        "评分细则",
        "分值",
        "得分",
        "满分",
    ]
    EXCLUDE_KEYWORDS = ["投标函", "合同模板", "资格声明", "法定代表人", "授权委托书", "格式"]
    STRUCTURE_PATTERN = re.compile(r"(^|\n)\s*(一、|二、|三、|四、|五、|六、|七、|八、|九、|十、|\d+[.．、]|（\d+）|\(\d+\)|[①②③④⑤⑥⑦⑧⑨⑩]|[A-Z][.．])")

    SYSTEM_PROMPT = (
        "你是招投标评审专家，擅长从招标文件中提取评分标准。"
        "请严格依据原文提取，不得编造。只提取可以用于评分或资格审查的条款。"
    )

    def clear_score_rules_and_downstream(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
        tender_file_ids: list[int] | None = None,
    ) -> dict:
        score_item_filter = [
            ScoreItem.project_id == project_id,
            ScoreItem.file_id == file_id,
            ScoreItem.live_clause(),
        ]
        node_filter = [ScoreRuleNode.project_id == project_id, ScoreRuleNode.file_id == file_id]
        if selection_hash:
            score_item_filter.append(ScoreItem.selection_hash == selection_hash)
            node_filter.append(ScoreRuleNode.selection_hash == selection_hash)

        existing_score_items = db.query(ScoreItem.id).filter(*score_item_filter).count()
        existing_nodes = db.query(ScoreRuleNode.id).filter(*node_filter).count()
        had_existing = existing_score_items > 0 or existing_nodes > 0

        score_items_preserved = 0
        if selection_hash:
            ai_scores_deleted = (
                db.query(AIScoreResult)
                .filter(AIScoreResult.selection_hash == selection_hash)
                .delete(synchronize_session=False)
            )
            evidence_deleted = (
                db.query(EvidenceCandidate)
                .filter(EvidenceCandidate.selection_hash == selection_hash)
                .delete(synchronize_session=False)
            )
            if tender_file_ids:
                score_query = db.query(ScoreItem).filter(
                    ScoreItem.project_id == project_id,
                    ScoreItem.file_id.in_(tender_file_ids),
                    ScoreItem.selection_hash == selection_hash,
                    ScoreItem.live_clause(),
                )
                score_items_deleted, score_items_preserved = self._delete_or_preserve_score_items(
                    db, score_query
                )
                rule_nodes_deleted = 0
                for tender_file_id in tender_file_ids:
                    rule_nodes_deleted += self._delete_score_rule_nodes(
                        db,
                        project_id,
                        tender_file_id,
                        selection_hash=selection_hash,
                    )
            else:
                score_query = db.query(ScoreItem).filter(*score_item_filter)
                score_items_deleted, score_items_preserved = self._delete_or_preserve_score_items(
                    db, score_query
                )
                rule_nodes_deleted = self._delete_score_rule_nodes(
                    db,
                    project_id,
                    file_id,
                    selection_hash=selection_hash,
                )
        else:
            ai_scores_deleted = (
                db.query(AIScoreResult)
                .filter(AIScoreResult.project_id == project_id)
                .delete(synchronize_session=False)
            )
            evidence_deleted = (
                db.query(EvidenceCandidate)
                .filter(EvidenceCandidate.project_id == project_id)
                .delete(synchronize_session=False)
            )
            score_query = db.query(ScoreItem).filter(*score_item_filter)
            score_items_deleted, score_items_preserved = self._delete_or_preserve_score_items(
                db, score_query
            )
            rule_nodes_deleted = self._delete_score_rule_nodes(db, project_id, file_id)

        result = {
            "had_existing": had_existing,
            "ai_scores_deleted": ai_scores_deleted,
            "evidence_deleted": evidence_deleted,
            "score_items_deleted": score_items_deleted,
            "score_items_preserved_for_history": score_items_preserved,
            "rule_nodes_deleted": rule_nodes_deleted,
        }
        logger.info(
            "清理评分规则下游：project_id=%s file_id=%s %s",
            project_id,
            file_id,
            result,
        )
        return result

    def delete_score_rules_for_file(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        *,
        selection_hash: str | None = None,
    ) -> dict:
        score_item_filter = [
            ScoreItem.project_id == project_id,
            ScoreItem.file_id == file_id,
            ScoreItem.live_clause(),
        ]
        if selection_hash:
            score_item_filter.append(ScoreItem.selection_hash == selection_hash)
        score_query = db.query(ScoreItem).filter(*score_item_filter)
        score_items_deleted, score_items_preserved = self._delete_or_preserve_score_items(
            db, score_query
        )
        rule_nodes_deleted = self._delete_score_rule_nodes(
            db,
            project_id,
            file_id,
            selection_hash=selection_hash,
        )
        return {
            "score_items_deleted": score_items_deleted,
            "score_items_preserved_for_history": score_items_preserved,
            "rule_nodes_deleted": rule_nodes_deleted,
        }

    def _delete_score_rule_nodes(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        *,
        selection_hash: str | None = None,
    ) -> int:
        deleted = 0
        for _ in range(10000):
            node_filter = [ScoreRuleNode.project_id == project_id, ScoreRuleNode.file_id == file_id]
            if selection_hash:
                node_filter.append(ScoreRuleNode.selection_hash == selection_hash)
            nodes = db.query(ScoreRuleNode).filter(*node_filter).all()
            if not nodes:
                break

            ids_used_as_parent = {node.parent_id for node in nodes if node.parent_id}
            leaves = [node for node in nodes if node.id not in ids_used_as_parent]
            if not leaves:
                nodes.sort(key=lambda node: (node.level or 0, node.id), reverse=True)
                leaves = nodes[:1]

            for node in leaves:
                db.delete(node)
                deleted += 1
            db.flush()
        return deleted

    def extract_multiple_tender_files(
        self,
        db: Session,
        project_id: int,
        tender_file_ids: list[int],
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> tuple[list[ScoreItem], dict]:
        if not tender_file_ids:
            raise ValueError("请至少选择一个招标文件")

        merged_items: list[ScoreItem] = []
        sources: list[dict] = []
        cleanup_summary: dict = {}
        start_index = 1

        for index, tender_file_id in enumerate(tender_file_ids):
            cleanup_mode = "full" if index == 0 else "file_only"
            items, cleanup = self.extract(
                db,
                project_id,
                tender_file_id,
                start_index=start_index,
                cleanup_mode=cleanup_mode,
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
                tender_file_ids=tender_file_ids if cleanup_mode == "full" else None,
            )
            uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == tender_file_id).first()
            sources.append(
                {
                    "file_id": tender_file_id,
                    "filename": uploaded_file.original_filename if uploaded_file else str(tender_file_id),
                    "item_count": len(items),
                }
            )
            cleanup_summary[str(tender_file_id)] = cleanup
            start_index += len(items)
            merged_items.extend(items)

        return merged_items, {"sources": sources, "cleanup": cleanup_summary}

    def extract(
        self,
        db: Session,
        project_id: int,
        tender_file_id: int,
        *,
        start_index: int = 1,
        cleanup_mode: str = "full",
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
        tender_file_ids: list[int] | None = None,
    ) -> tuple[list[ScoreItem], dict]:
        logger.info(
            "开始提取评分规则：project_id=%s tender_file_id=%s start_index=%s cleanup_mode=%s",
            project_id,
            tender_file_id,
            start_index,
            cleanup_mode,
        )
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == tender_file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")
        if uploaded_file.file_type != "tender":
            raise ValueError("只有招标文件可以提取评分项")
        # New projects only accept tender Excel; keep a clear extract-time guard.
        validate_tender_upload_filename(
            uploaded_file.original_filename,
            file_ext=uploaded_file.file_ext,
        )

        try:
            if cleanup_mode == "file_only":
                cleanup = self.delete_score_rules_for_file(
                    db,
                    project_id,
                    tender_file_id,
                    selection_hash=selection_hash,
                )
            else:
                cleanup = self.clear_score_rules_and_downstream(
                    db,
                    project_id,
                    tender_file_id,
                    selection_hash=selection_hash,
                    evaluation_task_id=evaluation_task_id,
                    tender_file_ids=tender_file_ids,
                )
        except Exception as exc:
            db.rollback()
            raise ValueError(f"清理旧评分规则失败：{exc}") from exc

        if self._is_excel_file(uploaded_file):
            return self._extract_from_structured_excel(
                db,
                project_id,
                tender_file_id,
                uploaded_file,
                cleanup,
                start_index=start_index,
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
            )

        chunks = (
            db.query(DocumentChunk)
            .filter(chunk_filter(db, [tender_file_id], selection_hash))
            .order_by(DocumentChunk.chunk_index.asc())
            .all()
        )
        if not chunks:
            raise ValueError("请先生成切片")

        candidate_chunks = self._select_candidate_chunks(chunks)
        if not candidate_chunks:
            candidate_chunks = chunks[: min(len(chunks), 8)]

        logger.info(
            "提取评分规则上下文：project_id=%s tender_file_id=%s chunks=%s candidate_chunks=%s",
            project_id,
            tender_file_id,
            len(chunks),
            len(candidate_chunks),
        )

        user_prompt = self._build_user_prompt(candidate_chunks)
        quality_warnings: list[str] = []
        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == tender_file_id).first()
        score_tables = []
        if parsed_document and parsed_document.json_path and (uploaded_file.file_ext or "").lower() in {".doc", ".docx"}:
            score_tables = load_score_tables(parsed_document.json_path)
        try:
            logger.info("调用内网 LLM 开始：project_id=%s tender_file_id=%s", project_id, tender_file_id)
            table_items, quality_warnings = extract_score_tables(score_tables) if score_tables else ([], [])
            if table_items:
                raw_response = json.dumps({"score_items": table_items}, ensure_ascii=False)
            else:
                if score_tables:
                    quality_warnings.append("结构化表格未产出有效规则，已尝试原有文本提取，结果需重点核对")
                raw_response = llm_client.chat(
                    system_prompt=self.SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    temperature=0.1,
                    json_mode=True,
                )
            logger.info("内网 LLM 返回成功：project_id=%s tender_file_id=%s", project_id, tender_file_id)
        except TimeoutError:
            db.rollback()
            logger.exception(
                "内网 LLM 返回失败（超时）：project_id=%s tender_file_id=%s",
                project_id,
                tender_file_id,
            )
            raise
        except IntranetLLMError as exc:
            db.rollback()
            logger.warning("评分规则模型请求失败 project_id=%s file_id=%s error_type=%s",
                           project_id, tender_file_id, type(exc).__name__)
            raise ValueError(f"内网大模型请求失败：{exc}") from exc
        except Exception as exc:
            db.rollback()
            logger.exception(
                "评分规则提取处理失败：project_id=%s tender_file_id=%s error_type=%s",
                project_id,
                tender_file_id,
                type(exc).__name__,
            )
            raise ValueError(f"评分规则提取处理失败（{type(exc).__name__}）") from exc

        if not raw_response.strip():
            db.rollback()
            raise ValueError("内网大模型返回为空，无法提取评分项")

        try:
            payload = self._parse_json_response(raw_response)
        except ValueError:
            db.rollback()
            raise
        raw_items = self._extract_raw_items(payload)
        if not isinstance(raw_items, list):
            db.rollback()
            raise ValueError(f"内网大模型返回 JSON 中缺少评分项数组：{self._summarize(raw_response)}")

        score_items = []
        category_nodes = {}
        parent_nodes = {}
        for index, item in enumerate(raw_items, start=start_index):
            if not isinstance(item, dict):
                continue
            category = self._clean_text(item.get("category")) or "其他"
            item_name = self._clean_text(item.get("item_name") or item.get("title")) or f"评分项{index}"
            # Structured DOCX rows have a table/row location, but no reliable PDF-style page.
            source_chunk = None if item.get("source_table_id") else self._find_source_chunk(item, candidate_chunks)
            category_node = category_nodes.get(category)
            if category_node is None:
                category_node = ScoreRuleNode(
                    project_id=project_id,
                    evaluation_task_id=evaluation_task_id,
                    selection_hash=selection_hash,
                    file_id=tender_file_id,
                    parent_id=None,
                    level=1,
                    node_type="category",
                    category=category,
                    title=category,
                    max_score=Decimal("0"),
                    score_rule=None,
                    evidence_required=None,
                    source_text=None,
                    source_page_start=None,
                    source_page_end=None,
                )
                db.add(category_node)
                db.flush()
                category_nodes[category] = category_node

            max_score = self._parse_decimal(item.get("max_score"))
            score_rule = self._clean_text(item.get("score_rule"))
            evidence_required = self._clean_text(item.get("evidence_required"))
            source_text = self._clean_text(item.get("source_text"))
            source_page_start = self._as_int(item.get("source_page_start")) or (source_chunk.page_start if source_chunk else None)
            source_page_end = self._as_int(item.get("source_page_end")) or (source_chunk.page_end if source_chunk else None)
            parent_id = category_node.id
            parent_path = item.get("parent_path") if isinstance(item.get("parent_path"), list) else []
            if not parent_path and self._clean_text(item.get("parent_title")):
                parent_path = [self._clean_text(item.get("parent_title"))]
            for depth, parent_title in enumerate(parent_path, start=1):
                parent_title = self._clean_text(parent_title)
                if not parent_title or parent_title == category:
                    continue
                key = (category, tuple(parent_path[:depth]))
                parent_node = parent_nodes.get(key)
                if parent_node is None:
                    parent_node = ScoreRuleNode(
                        project_id=project_id, evaluation_task_id=evaluation_task_id,
                        selection_hash=selection_hash, file_id=tender_file_id,
                        parent_id=parent_id, level=depth + 1, node_type="group",
                        category=category, title=parent_title, max_score=Decimal("0"),
                        source_text=source_text, source_page_start=source_page_start,
                        source_page_end=source_page_end,
                    )
                    db.add(parent_node)
                    db.flush()
                    parent_nodes[key] = parent_node
                parent_id = parent_node.id
            node = ScoreRuleNode(
                project_id=project_id,
                evaluation_task_id=evaluation_task_id,
                selection_hash=selection_hash,
                file_id=tender_file_id,
                parent_id=parent_id,
                level=len(parent_path) + 2,
                node_type="item",
                category=category,
                title=item_name,
                max_score=max_score,
                score_rule=score_rule,
                evidence_required=evidence_required,
                source_text=source_text,
                source_page_start=source_page_start,
                source_page_end=source_page_end,
            )
            db.add(node)

            score_item = ScoreItem(
                project_id=project_id,
                evaluation_task_id=evaluation_task_id,
                selection_hash=selection_hash,
                file_id=tender_file_id,
                item_index=index,
                category=category,
                item_name=item_name,
                max_score=max_score,
                score_rule=score_rule,
                evidence_required=evidence_required,
                source_chunk_id=source_chunk.id if source_chunk else None,
                source_page_start=source_page_start,
                source_page_end=source_page_end,
                source_text=source_text,
                ai_reason=self._clean_text(item.get("ai_reason")),
            )
            db.add(score_item)
            score_items.append(score_item)

        if not score_items:
            db.rollback()
            raise ValueError("未提取到评分项")

        if quality_warnings:
            cleanup["quality_warnings"] = quality_warnings
            for category, category_node in category_nodes.items():
                related = [warning for warning in quality_warnings if
                           any(part in warning for part in re.findall(r"docx-table-\d+", category))]
                if related:
                    category_node.source_text = "提取质量提示：" + "；".join(related[:5])

        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            raise ValueError(f"保存评分规则失败：{exc}") from exc

        for score_item in score_items:
            db.refresh(score_item)
        # DOCX/PDF 等非 Excel 规则也统一归一化到 structured_score_rules，便于后续 AI 评分统一读取。
        try:
            structured_score_rule_service.sync_from_score_items(
                db,
                project_id,
                tender_file_id,
                score_items,
                source_file_type="doc",
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
            )
        except Exception:
            logger.exception(
                "同步非Excel评分规则到 structured_score_rules 失败：project_id=%s file_id=%s",
                project_id,
                tender_file_id,
            )
        logger.info(
            "提取评分规则结束：project_id=%s tender_file_id=%s saved_count=%s cleanup=%s",
            project_id,
            tender_file_id,
            len(score_items),
            cleanup,
        )
        return score_items, cleanup

    def _extract_from_structured_excel(
        self,
        db: Session,
        project_id: int,
        tender_file_id: int,
        uploaded_file: UploadedFile,
        cleanup: dict,
        *,
        start_index: int,
        selection_hash: str | None,
        evaluation_task_id: int | None,
    ) -> tuple[list[ScoreItem], dict]:
        structured_rules = structured_score_rule_service.extract_file_rules(
            db,
            project_id,
            tender_file_id,
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
        )
        if not structured_rules:
            raise ValueError("Excel结构化解析未识别到评分规则")

        # One tender Excel => one top-level aspect; identity is tender_file_id, name is filename stem.
        aspect_name = aspect_name_from_filename(
            uploaded_file.original_filename,
            tender_file_id=tender_file_id,
        )
        aspect_node = ScoreRuleNode(
            project_id=project_id,
            evaluation_task_id=evaluation_task_id,
            selection_hash=selection_hash,
            file_id=tender_file_id,
            parent_id=None,
            level=1,
            node_type="category",
            category=aspect_name,
            title=aspect_name,
            max_score=Decimal("0"),
            score_rule=None,
            evidence_required=None,
            source_text=f"tender_file_id={tender_file_id}",
            source_page_start=None,
            source_page_end=None,
        )
        db.add(aspect_node)
        db.flush()

        score_items = []
        item_hierarchies: list[list[str]] = []
        group_nodes: dict[tuple[str, ...], ScoreRuleNode] = {}
        group_annotations: dict[tuple[str, ...], str] = {}
        aspect_max = Decimal("0")
        for index, rule in enumerate(structured_rules, start=start_index):
            payload = self._structured_payload(rule)
            if payload.get("is_leaf") is False:
                hierarchy = self._excel_internal_hierarchy(rule, aspect_name=aspect_name)
                self._ensure_excel_groups(
                    db, group_nodes, group_annotations, hierarchy, payload,
                    project_id=project_id, tender_file_id=tender_file_id,
                    selection_hash=selection_hash, evaluation_task_id=evaluation_task_id,
                    aspect_name=aspect_name, aspect_node=aspect_node,
                )
                continue
            hierarchy = self._excel_internal_hierarchy(rule, aspect_name=aspect_name)
            item_hierarchies.append(hierarchy)
            parent_id = self._ensure_excel_groups(
                db, group_nodes, group_annotations, hierarchy, payload,
                project_id=project_id, tender_file_id=tender_file_id,
                selection_hash=selection_hash, evaluation_task_id=evaluation_task_id,
                aspect_name=aspect_name, aspect_node=aspect_node,
            )

            # Stamp aspect onto structured rule while preserving Excel-internal path as sub_category.
            original_sub = (rule.sub_category or "").strip() or None
            rule.category = aspect_name
            rule.sub_category = " / ".join(hierarchy) if hierarchy else original_sub

            structured_summary = self._build_structured_summary(rule)
            source_text = (
                f"score_min={payload.get('min_score')};score_max={payload.get('max_score')};"
                f"[{rule.source_sheet}:{rule.source_cell_range}] {rule.rule_text or ''}"
            ).strip()
            item_level = len(hierarchy) + 2
            node = ScoreRuleNode(
                project_id=project_id,
                evaluation_task_id=evaluation_task_id,
                selection_hash=selection_hash,
                file_id=tender_file_id,
                parent_id=parent_id,
                level=item_level,
                node_type="item",
                category=aspect_name,
                title=(rule.item_name or "")[:500],
                max_score=rule.max_score,
                score_rule=rule.rule_text,
                evidence_required=rule.evidence_required,
                source_text=source_text,
                source_page_start=None,
                source_page_end=None,
            )
            db.add(node)

            score_item = ScoreItem(
                project_id=project_id,
                evaluation_task_id=evaluation_task_id,
                selection_hash=selection_hash,
                file_id=tender_file_id,
                item_index=index,
                category=aspect_name,
                item_name=(rule.item_name or "")[:255],
                max_score=rule.max_score,
                score_rule=rule.rule_text,
                evidence_required=rule.evidence_required,
                source_chunk_id=None,
                source_page_start=None,
                source_page_end=None,
                source_text=source_text,
                ai_reason=structured_summary,
            )
            db.add(score_item)
            score_items.append(score_item)
            aspect_max += Decimal(str(rule.max_score or 0))

        if not score_items:
            db.rollback()
            raise ValueError("Excel结构化评分规则为空")

        aspect_min = Decimal("0")
        for item in score_items:
            matched_min = re.search(r"score_min=(-?\d+(?:\.\d+)?)", item.ai_reason or "")
            aspect_min += Decimal(matched_min.group(1)) if matched_min else Decimal(str(item.max_score or 0))
        aspect_node.max_score = aspect_max
        aspect_node.source_text = (
            f"tender_file_id={tender_file_id};score_min={aspect_min};score_max={aspect_max}"
        )
        for key, group_node in group_nodes.items():
            group_total = Decimal("0")
            child_count = 0
            for hierarchy, item in zip(item_hierarchies, score_items):
                if tuple(hierarchy[: len(key)]) == key:
                    group_total += Decimal(str(item.max_score or 0))
                    child_count += 1
            group_min = Decimal("0")
            for hierarchy, item in zip(item_hierarchies, score_items):
                if tuple(hierarchy[: len(key)]) == key:
                    matched_min = re.search(r"score_min=(-?\d+(?:\.\d+)?)", item.ai_reason or "")
                    group_min += Decimal(matched_min.group(1)) if matched_min else Decimal(str(item.max_score or 0))
            group_node.max_score = group_total
            note = group_annotations.get(key)
            if child_count == 0:
                group_node.source_text = "score_min=0;score_max=0;未提取到下属独立评分细则，分类标注分未计入总分"
                group_node.max_score = Decimal("0")
            else:
                reference = f"原表标注分值参考：{note}；标注分不参与累加。" if note else ""
                group_node.source_text = (
                    f"score_min={group_min};score_max={group_total};{reference}"
                    f"叶子汇总最低分={group_min}；叶子汇总最高分={group_total}"
                )

        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            raise ValueError(f"保存Excel结构化评分规则失败：{exc}") from exc

        for score_item in score_items:
            db.refresh(score_item)
        logger.info(
            "Excel结构化评分规则提取结束：project_id=%s file_id=%s aspect=%s filename=%s saved=%s max_score=%s",
            project_id,
            tender_file_id,
            aspect_name,
            uploaded_file.original_filename,
            len(score_items),
            aspect_max,
        )
        return score_items, cleanup

    def _structured_payload(self, rule: StructuredScoreRule) -> dict:
        try:
            payload = json.loads(rule.structured_json or "{}")
        except json.JSONDecodeError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _ensure_excel_groups(
        self,
        db: Session,
        group_nodes: dict[tuple[str, ...], ScoreRuleNode],
        group_annotations: dict[tuple[str, ...], str],
        hierarchy: list[str],
        payload: dict,
        *,
        project_id: int,
        tender_file_id: int,
        selection_hash: str | None,
        evaluation_task_id: int | None,
        aspect_name: str,
        aspect_node: ScoreRuleNode,
    ) -> int:
        parent_id = aspect_node.id
        nodes = payload.get("hierarchy_nodes") if isinstance(payload.get("hierarchy_nodes"), list) else []
        for depth, title in enumerate(hierarchy, start=1):
            key = tuple(hierarchy[:depth])
            annotation = ""
            if depth - 1 < len(nodes) and isinstance(nodes[depth - 1], dict):
                annotated_max = nodes[depth - 1].get("annotated_max")
                annotated_min = nodes[depth - 1].get("annotated_min")
                if annotated_max is not None:
                    annotation = f"{annotated_min}-{annotated_max}" if annotated_min is not None else str(annotated_max)
            if annotation and key not in group_annotations:
                group_annotations[key] = annotation
            group_node = group_nodes.get(key)
            if group_node is None:
                group_node = ScoreRuleNode(
                    project_id=project_id,
                    evaluation_task_id=evaluation_task_id,
                    selection_hash=selection_hash,
                    file_id=tender_file_id,
                    parent_id=parent_id,
                    level=depth + 1,
                    node_type="group",
                    category=aspect_name,
                    title=title,
                    max_score=Decimal("0"),
                    score_rule=None,
                    evidence_required=None,
                    source_text=None,
                    source_page_start=None,
                    source_page_end=None,
                )
                db.add(group_node)
                db.flush()
                group_nodes[key] = group_node
            parent_id = group_node.id
        return parent_id

    def _excel_internal_hierarchy(self, rule: StructuredScoreRule, *, aspect_name: str) -> list[str]:
        """Keep Excel-internal categories as sub-levels under the file aspect."""
        try:
            payload = json.loads(rule.structured_json or "{}")
        except json.JSONDecodeError:
            payload = {}
        parent_path = payload.get("parent_path") if isinstance(payload, dict) else None
        if isinstance(parent_path, list):
            parts = []
            for value in parent_path:
                text = self._clean_text(value)
                if text and text not in {aspect_name, "未分类", "其他"}:
                    parts.append(text)
            if parts:
                return parts
        parts: list[str] = []
        # Prefer categories captured before aspect stamping; fall back to sub_category path.
        candidates = [
            (rule.category or "").strip(),
            (rule.sub_category or "").strip(),
        ]
        # After stamping, category becomes aspect_name and hierarchy lives in sub_category.
        if candidates[0] == aspect_name:
            candidates = [part.strip() for part in (candidates[1] or "").split("/") if part.strip()]
        else:
            flattened: list[str] = []
            for value in candidates:
                if not value:
                    continue
                if " / " in value:
                    flattened.extend(part.strip() for part in value.split("/") if part.strip())
                else:
                    flattened.append(value)
            candidates = flattened
        for text in candidates:
            if not text or text in {aspect_name, "未分类", "其他"}:
                continue
            if text not in parts:
                parts.append(text)
        return parts

    def _is_excel_file(self, uploaded_file: UploadedFile) -> bool:
        # Upload whitelist is xlsx/xls; parser still accepts the broader Excel family.
        if is_allowed_tender_excel(uploaded_file.original_filename, file_ext=uploaded_file.file_ext):
            return True
        ext = (uploaded_file.file_ext or "").lower()
        return ext in EXCEL_EXTENSIONS

    def _build_structured_summary(self, rule: StructuredScoreRule) -> str:
        if not rule.structured_json:
            return f"结构化来源：{rule.source_sheet} 第{rule.source_row_index}行"
        try:
            payload = json.loads(rule.structured_json)
        except json.JSONDecodeError:
            return f"结构化来源：{rule.source_sheet} 第{rule.source_row_index}行"
        mode = payload.get("score_mode") or "unknown"
        levels = payload.get("levels") or []
        min_score = payload.get("min_score")
        max_score = payload.get("max_score")
        allowed = payload.get("allowed_scores") or []
        step = payload.get("score_step")
        allowed_text = ",".join(str(item) for item in allowed) if allowed else ""
        parent_path = " / ".join(str(part) for part in (payload.get("parent_path") or []) if part)
        return (
            f"parent_path={parent_path};"
            f"score_min={min_score};score_max={max_score};"
            f"allowed_scores={allowed_text};score_step={step};"
            f"结构化规则模式={mode}; levels={levels}; "
            f"来源={rule.source_sheet}:{rule.source_cell_range}"
        )

    def _select_candidate_chunks(self, chunks: list[DocumentChunk]) -> list[DocumentChunk]:
        candidates = []
        scoring_started = False
        for index, chunk in enumerate(chunks):
            haystack = f"{chunk.title_path}\n{chunk.content}"
            has_section_keyword = any(keyword in haystack for keyword in self.SECTION_KEYWORDS)
            has_score_signal = self._has_score_signal(haystack)
            has_structure = bool(self.STRUCTURE_PATTERN.search(haystack))
            is_excluded = any(keyword in haystack for keyword in self.EXCLUDE_KEYWORDS) and not has_section_keyword

            if has_section_keyword:
                scoring_started = True

            if is_excluded:
                continue

            if has_section_keyword or (scoring_started and has_score_signal) or (has_score_signal and has_structure):
                candidates.append(chunk)
                # Keep adjacent chunks to merge cross-page scoring rules split by page/chunk boundaries.
                for next_chunk in chunks[index + 1 : index + 3]:
                    if next_chunk not in candidates:
                        candidates.append(next_chunk)
        return candidates

    def _has_score_signal(self, text: str) -> bool:
        score_words = ["评分项", "评分因素", "评分标准", "评分细则", "得分办法", "分值", "满分", "最高分", "得分"]
        score_value = re.search(r"\d+(?:\.\d+)?\s*分", text)
        return any(word in text for word in score_words) or bool(score_value)

    def _build_user_prompt(self, chunks: list[DocumentChunk]) -> str:
        chunk_texts = []
        total_length = 0
        for chunk in chunks:
            text = (
                f"【chunk_id={chunk.id}｜页码={chunk.page_start}-{chunk.page_end}｜标题={chunk.title_path}】\n"
                f"{chunk.content}"
            )
            if total_length + len(text) > 24000:
                break
            chunk_texts.append(text)
            total_length += len(text)

        return (
            "以下是招标文件中可能包含评分标准的文本。文本可能来自Word表格、PDF表格、段落、多级标题或跨页内容。"
            "请优先提取最小评分单元，不要只提取“商务评分/技术评分/价格评分”这类一级分类，除非原文没有更细规则。\n\n"
            "要求：\n"
            "1. 只提取评标办法、评审办法、评分标准、评标细则、综合评分法、商务评分、技术评分、价格评分等章节中的评分规则。\n"
            "2. 避免把投标函、合同模板、资格声明、格式文件误识别为评分项。\n"
            "3. 识别表格中的评分项/分值/评分标准/得分办法/评分细则，每行尽量生成一个最小评分单元。\n"
            "4. 识别一、二、三、1.、（1）、①、A. 等多级结构，并合并跨页断裂的评分规则。\n"
            "5. 每个最小评分单元必须包含评分分类、评分项名称、最高分、评分规则、证明材料。\n"
            "6. 如果原文只有一级分类和总分，没有细则，则保留该一级分类作为评分项。\n"
            "7. 如果找不到明确分值，max_score 填 0。\n"
            "8. 不要编造招标文件没有的内容。\n"
            "9. 必须输出合法 JSON，不要输出 Markdown。\n\n"
            "输出格式：\n"
            "{\n"
            '  "score_items": [\n'
            "    {\n"
            '      "category": "商务评分",\n'
            '      "item_name": "类似项目业绩",\n'
            '      "max_score": 10,\n'
            '      "score_rule": "近三年具有3个及以上类似项目业绩得10分，2个得7分，1个得3分。",\n'
            '      "evidence_required": "合同、中标通知书、验收证明等",\n'
            '      "parent_title": "商务评分",\n'
            '      "source_text": "原文片段",\n'
            '      "source_page_start": 12,\n'
            '      "source_page_end": 13,\n'
            '      "ai_reason": "该条款明确规定业绩数量与分值对应关系。"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "招标文件文本：\n"
            + "\n\n---\n\n".join(chunk_texts)
        )

    def _extract_raw_items(self, payload):
        if isinstance(payload, list):
            return payload
        if not isinstance(payload, dict):
            return None
        for key in ("score_items", "items", "score_rule_nodes", "rules"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return None

    def _parse_json_response(self, raw_response: str) -> dict:
        content = raw_response.strip()
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)

        try:
            return json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", content, flags=re.S)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    pass
        raise ValueError(f"内网大模型返回内容不是合法 JSON：{self._summarize(raw_response)}")

    def _find_source_chunk(self, item: dict, chunks: list[DocumentChunk]) -> DocumentChunk | None:
        source_text = self._clean_text(item.get("source_text"))
        if not source_text:
            return None
        source_text = source_text[:120]
        for chunk in chunks:
            if source_text and source_text in chunk.content:
                return chunk
        return None

    def _parse_decimal(self, value) -> Decimal:
        if value is None or value == "":
            return Decimal("0")
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return Decimal("0")

    def _as_int(self, value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _clean_text(self, value) -> str:
        if value is None:
            return ""
        return str(value).strip()

    def _summarize(self, text: str, max_length: int = 1000) -> str:
        text = text.strip()
        return text if len(text) <= max_length else f"{text[:max_length]}..."


score_item_extract_service = ScoreItemExtractService()
