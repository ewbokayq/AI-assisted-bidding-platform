import json
import logging
from decimal import Decimal

from sqlalchemy.orm import Session

from app.services.score_rule_query_service import score_rule_query_service
from app.services.score_rule_tree_builder import build_rule_tree, build_tree_from_score_items
from app.models.ai_score_result import AIScoreResult
from app.models.document_chunk import DocumentChunk
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.models.uploaded_file import UploadedFile
from app.schemas.ai_score_result import AIScoreResultOut
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.services.file_preview_service import file_preview_service
from app.services.excel_score_hierarchy import rollup_score_tree
from app.services.tender_aspect_policy import aspect_id_from_tender_file_id


logger = logging.getLogger(__name__)

CONFIDENCE_ORDER = {"strong": 0, "medium": 1, "low": 3}

NO_SELECTION_MESSAGE = "请选择招标文件和投标文件以查看对应评标结果。"
NOT_STARTED_MESSAGE = "当前文件组合尚未执行AI评标，请先到一键AI评标页执行。"
RUNNING_MESSAGE = "当前文件组合正在评标中，请稍后刷新。"


class ReviewWorkbenchService:
    def get_project_workbench(
        self,
        db: Session,
        project_id: int,
        *,
        bid_file_ids: list[int] | None = None,
        tender_file_ids: list[int] | None = None,
        light: bool = False,
        allow_incomplete_task: bool = False,
    ) -> dict:
        tender_ids = list(tender_file_ids or [])
        bid_ids = list(bid_file_ids or [])

        base_payload = {
            "tender_file_ids": tender_ids,
            "bid_file_ids": bid_ids,
            "selected_bid_files": [],
            "score_tree": [],
            "score_results": [],
            "evidence_map": {},
            "summary": {
                "ai_total_score": 0,
                "final_total_score": 0,
                "risk_count": 0,
                "item_count": 0,
            },
            "reports": None,
        }

        if not tender_ids or not bid_ids:
            return {
                **base_payload,
                "status": "no_selection",
                "message": NO_SELECTION_MESSAGE,
            }

        selection_hash = evaluation_workflow_service.compute_selection_hash(
            project_id,
            tender_ids,
            bid_ids,
        )
        task = evaluation_workflow_service.get_latest_task_for_selection_hash(
            db,
            project_id,
            selection_hash,
        )

        if not task:
            return {
                **base_payload,
                "status": "not_started",
                "selection_hash": selection_hash,
                "message": NOT_STARTED_MESSAGE,
            }

        base_payload["selection_hash"] = selection_hash
        base_payload["evaluation_task_id"] = task.id
        base_payload["evaluation_status"] = task.status

        # Normal UI path: block incomplete tasks. History-snapshot path may continue
        # when AI scores already exist (e.g. post-report improvement step still running).
        if not allow_incomplete_task:
            if task.status == "running":
                return {
                    **base_payload,
                    "status": "running",
                    "message": RUNNING_MESSAGE,
                }

            if task.status == "failed":
                return {
                    **base_payload,
                    "status": "failed",
                    "message": task.error_message or "当前文件组合评标失败，请前往一键AI评标页重新执行。",
                    "error_message": task.error_message,
                }

            if task.status != "completed":
                return {
                    **base_payload,
                    "status": "not_started",
                    "message": NOT_STARTED_MESSAGE,
                }

        resolved_bid_ids = self._resolve_bid_file_ids(db, project_id, bid_ids)
        score_items = (
            db.query(ScoreItem)
            .filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
                ScoreItem.file_id.in_(tender_ids),
                ScoreItem.live_clause(),
            )
            .order_by(ScoreItem.file_id.asc(), ScoreItem.item_index.asc())
            .all()
        )
        score_results = (
            db.query(AIScoreResult)
            .filter(
                AIScoreResult.project_id == project_id,
                AIScoreResult.selection_hash == selection_hash,
            )
            .order_by(AIScoreResult.id.asc())
            .all()
        )

        if not score_items and not score_results:
            return {
                **base_payload,
                "status": "not_started",
                "message": NOT_STARTED_MESSAGE,
            }

        result_by_item_id = {item.score_item_id: item for item in score_results}
        item_lookup = self._build_score_item_lookup(score_items)
        score_item_by_id = {item.id: item for item in score_items}
        score_tree = self._build_score_tree(db, project_id, selection_hash, tender_ids)
        self._enrich_score_tree(score_tree, item_lookup, result_by_item_id)
        rollup_score_tree(score_tree)

        payload = {
            **base_payload,
            "status": "completed",
            "message": "加载成功",
            "summary": self._build_summary(score_results),
            "selected_bid_files": [
                self._serialize_bid_file(db, file_id, light=light) for file_id in resolved_bid_ids
            ],
            "score_tree": score_tree,
            "reports": self._load_reports(task),
        }
        # Always include score_results (needed for aspect cards / summary); skip heavy evidence in light mode.
        payload["score_results"] = [
            self._serialize_score_result(item, score_item_by_id) for item in score_results
        ]
        if light:
            payload["evidence_map"] = {}
        else:
            evidences = self._load_evidences(
                db,
                project_id,
                resolved_bid_ids,
                selection_hash=selection_hash,
            )
            evidence_map: dict[str, list[dict]] = {}
            for evidence in evidences:
                key = str(evidence["score_item_id"])
                evidence_map.setdefault(key, []).append(evidence)
            for key, items in evidence_map.items():
                evidence_map[key] = self._sort_evidences(items)
            payload["evidence_map"] = evidence_map
        return payload

    def get_score_item_detail(
        self,
        db: Session,
        score_item_id: int,
        *,
        bid_file_ids: list[int] | None = None,
        selection_hash: str | None = None,
    ) -> dict:
        score_item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
        if not score_item:
            raise ValueError("评分项不存在")
        if selection_hash and score_item.selection_hash and score_item.selection_hash != selection_hash:
            raise ValueError("评分项不属于当前文件组合")

        bid_ids = self._resolve_bid_file_ids(db, score_item.project_id, bid_file_ids)
        ai_query = db.query(AIScoreResult).filter(AIScoreResult.score_item_id == score_item_id)
        if selection_hash:
            ai_query = ai_query.filter(AIScoreResult.selection_hash == selection_hash)
        ai_score_result = ai_query.order_by(AIScoreResult.id.desc()).first()

        evidences = self._load_evidences(
            db,
            score_item.project_id,
            bid_ids,
            score_item_id=score_item_id,
            selection_hash=selection_hash or score_item.selection_hash,
        )
        return {
            "score_item": {
                "id": score_item.id,
                "project_id": score_item.project_id,
                "file_id": score_item.file_id,
                "item_index": score_item.item_index,
                "category": score_item.category,
                "item_name": score_item.item_name,
                "max_score": str(score_item.max_score),
                "score_rule": score_item.score_rule,
                "evidence_required": score_item.evidence_required,
            },
            "ai_score_result": (
                AIScoreResultOut.model_validate(ai_score_result).model_dump(mode="json")
                if ai_score_result
                else None
            ),
            "evidences": self._sort_evidences(evidences),
        }

    def _load_reports(self, task) -> dict | None:
        if not task or not task.context_json:
            return None
        try:
            context = json.loads(task.context_json)
        except Exception:
            return None
        if not context.get("excel_name") and not context.get("word_name"):
            return None
        return {
            "excel_name": context.get("excel_name"),
            "word_name": context.get("word_name"),
            "excel_path": context.get("excel_path"),
            "word_path": context.get("word_path"),
        }

    def _resolve_bid_file_ids(
        self,
        db: Session,
        project_id: int,
        bid_file_ids: list[int] | None,
    ) -> list[int]:
        if bid_file_ids:
            files = (
                db.query(UploadedFile)
                .filter(
                    UploadedFile.project_id == project_id,
                    UploadedFile.file_type == "bid",
                    UploadedFile.id.in_(bid_file_ids),
                )
                .order_by(UploadedFile.id.asc())
                .all()
            )
            return [item.id for item in files]
        return []

    def _build_score_tree(
        self,
        db: Session,
        project_id: int,
        selection_hash: str,
        tender_file_ids: list[int],
    ) -> list[dict]:
        nodes = (
            db.query(ScoreRuleNode)
            .filter(
                ScoreRuleNode.project_id == project_id,
                ScoreRuleNode.selection_hash == selection_hash,
                ScoreRuleNode.file_id.in_(tender_file_ids),
            )
            .order_by(ScoreRuleNode.file_id.asc(), ScoreRuleNode.level.asc(), ScoreRuleNode.id.asc())
            .all()
        )
        if nodes:
            nodes = score_rule_query_service._dedupe_rule_nodes(nodes)
            return build_rule_tree(nodes)

        items = (
            db.query(ScoreItem)
            .filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
                ScoreItem.file_id.in_(tender_file_ids),
                ScoreItem.live_clause(),
            )
            .order_by(ScoreItem.file_id.asc(), ScoreItem.item_index.asc())
            .all()
        )
        items = score_rule_query_service._dedupe_score_items(items)
        return build_tree_from_score_items(items)

    def _build_score_item_lookup(self, score_items: list[ScoreItem]) -> dict[tuple, list[ScoreItem]]:
        lookup: dict[tuple, list[ScoreItem]] = {}
        for item in score_items:
            key = (item.file_id, (item.category or "").strip(), (item.item_name or "").strip())
            lookup.setdefault(key, []).append(item)
        return lookup

    def _serialize_score_result(
        self,
        result: AIScoreResult,
        score_item_by_id: dict[int, ScoreItem],
    ) -> dict:
        data = AIScoreResultOut.model_validate(result).model_dump(mode="json")
        score_item = score_item_by_id.get(result.score_item_id)
        tender_file_id = score_item.file_id if score_item else None
        data["tender_file_id"] = tender_file_id
        data["aspect_id"] = aspect_id_from_tender_file_id(tender_file_id) if tender_file_id else None
        data["aspect_name"] = result.category
        return data

    def _match_score_item(self, lookup: dict[tuple, list[ScoreItem]], node: dict) -> ScoreItem | None:
        if node.get("node_type") != "item":
            return None
        file_id = node.get("file_id")
        title = (node.get("title") or node.get("item_name") or "").strip()
        category = (node.get("category") or "").strip()
        if file_id and title:
            matches = lookup.get((file_id, category, title)) or []
            source_text = (node.get("source_text") or "").strip()
            if source_text:
                exact = [item for item in matches if (item.source_text or "").strip() == source_text]
                if len(exact) == 1:
                    return exact[0]
            if len(matches) == 1:
                return matches[0]
        return None

    def _enrich_score_tree(
        self,
        nodes: list[dict],
        item_lookup: dict[tuple, ScoreItem],
        result_by_item_id: dict[int, AIScoreResult],
    ) -> None:
        for node in nodes:
            children = node.get("children") or []
            if children:
                self._enrich_score_tree(children, item_lookup, result_by_item_id)
                continue
            if node.get("node_type") == "category":
                continue
            matched = self._match_score_item(item_lookup, node)
            score_item_id = matched.id if matched else None
            if not score_item_id and isinstance(node.get("id"), int) and node.get("item_name"):
                score_item_id = node["id"]
            if not score_item_id:
                node["review_status"] = "none"
                continue
            node["score_item_id"] = score_item_id
            result = result_by_item_id.get(score_item_id)
            if result:
                node["ai_score_result"] = AIScoreResultOut.model_validate(result).model_dump(mode="json")
                node["review_status"] = self._review_status(result)
            else:
                node["review_status"] = "pending"

    def _review_status(self, result: AIScoreResult) -> str:
        if result.risk_warning and str(result.risk_warning).strip():
            return "risk"
        status = (result.review_status or "pending").lower()
        if status == "confirmed":
            return "confirmed"
        if status == "adjusted":
            return "adjusted"
        return "pending"

    def _build_summary(self, score_results: list[AIScoreResult]) -> dict:
        ai_total = Decimal("0")
        final_total = Decimal("0")
        risk_count = 0
        from app.services.score_policy import classify
        for item in score_results:
            _, score = classify({"score_status": item.score_status, "suggested_score": item.suggested_score})
            ai_total += score or Decimal("0")
            if item.final_score is not None:
                final_total += Decimal(str(item.final_score))
            else:
                final_total += score or Decimal("0")
            if item.risk_warning and str(item.risk_warning).strip():
                risk_count += 1
        return {
            "ai_total_score": float(ai_total),
            "final_total_score": float(final_total),
            "risk_count": risk_count,
            "item_count": len(score_results),
        }

    def _load_evidences(
        self,
        db: Session,
        project_id: int,
        bid_file_ids: list[int],
        *,
        score_item_id: int | None = None,
        selection_hash: str | None = None,
    ) -> list[dict]:
        query = db.query(EvidenceCandidate).filter(EvidenceCandidate.project_id == project_id)
        if selection_hash:
            query = query.filter(EvidenceCandidate.selection_hash == selection_hash)
        if score_item_id is not None:
            query = query.filter(EvidenceCandidate.score_item_id == score_item_id)
        if bid_file_ids:
            query = query.filter(EvidenceCandidate.bid_file_id.in_(bid_file_ids))
        candidates = query.all()
        return self.serialize_evidences(db, candidates)

    def serialize_evidences(self, db: Session, candidates: list[EvidenceCandidate]) -> list[dict]:
        if not candidates:
            return []
        ids = {item.bid_file_id for item in candidates}
        files = {f.id: f for f in db.query(UploadedFile).filter(UploadedFile.id.in_(ids))}
        results = []
        for start in range(0, len(candidates), 500):
            batch = candidates[start:start + 500]
            chunk_ids = {item.chunk_id for item in batch}
            chunks = {c.id: c for c in db.query(DocumentChunk).filter(DocumentChunk.id.in_(chunk_ids))}
            results.extend(self._serialize_evidence(item, files.get(item.bid_file_id), chunks.get(item.chunk_id))
                           for item in batch)
        return results

    def _serialize_evidence(self, candidate, bid_file, chunk) -> dict:
        evidence_text = (candidate.evidence_text or "").strip()
        if not evidence_text and chunk:
            evidence_text = (chunk.content or chunk.title_path or "").strip()

        chunk_meta = self._parse_chunk_metadata(chunk)
        highlight_blocks = self._build_highlight_blocks(candidate, chunk, chunk_meta)

        return {
            "id": candidate.id,
            "project_id": candidate.project_id,
            "score_item_id": candidate.score_item_id,
            "bid_file_id": candidate.bid_file_id,
            "bid_filename": bid_file.original_filename if bid_file else None,
            "bid_file_name": bid_file.original_filename if bid_file else None,
            "chunk_id": candidate.chunk_id,
            "chunk_title_path": candidate.chunk_title_path or (chunk.title_path if chunk else None),
            "title_path": candidate.chunk_title_path or (chunk.title_path if chunk else None),
            "page_start": candidate.page_start or (chunk.page_start if chunk else None),
            "page_end": candidate.page_end or (chunk.page_end if chunk else None),
            "evidence_text": evidence_text,
            "content": evidence_text,
            "content_preview": evidence_text[:400],
            "match_score": float(candidate.match_score or 0),
            "vector_score": float(candidate.vector_score) if candidate.vector_score is not None else None,
            "rerank_score": float(candidate.rerank_score) if candidate.rerank_score is not None else None,
            "confidence_level": candidate.confidence_level,
            "confidence_label": self._confidence_label(candidate.confidence_level),
            "is_valid_evidence": bool(candidate.is_valid_evidence),
            "search_method": candidate.search_method,
            "match_reason": candidate.match_reason,
            "block_ids": chunk_meta.get("block_ids") or [],
            "position_order": chunk_meta.get("position_order"),
            "source": chunk_meta.get("source"),
            "metadata_json": chunk_meta,
            "highlight_blocks": highlight_blocks,
            "raw_url": f"/api/files/{candidate.bid_file_id}/raw" if bid_file else None,
            "download_url": f"/api/files/{candidate.bid_file_id}/download" if bid_file else None,
        }

    def _serialize_bid_file(self, db: Session, file_id: int, *, light: bool = False) -> dict:
        preview = file_preview_service.build_preview_info(db, file_id)
        data = {
            "file_id": preview["file_id"],
            "filename": preview["original_filename"],
            "file_ext": preview["file_ext"],
            "raw_url": preview["raw_url"],
            "download_url": preview["download_url"],
            "preview_type": preview["preview_type"],
            "html_preview_url": preview.get("html_preview_url"),
            "docx_notice": preview.get("docx_notice"),
        }
        if not light:
            data["parsed_preview"] = preview.get("parsed_preview") or ""
        return data

    def _parse_chunk_metadata(self, chunk: DocumentChunk | None) -> dict:
        if not chunk or not chunk.metadata_json:
            return {}
        try:
            payload = json.loads(chunk.metadata_json)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    def _build_highlight_blocks(
        self,
        candidate: EvidenceCandidate,
        chunk: DocumentChunk | None,
        chunk_meta: dict,
    ) -> list[dict]:
        page_start = candidate.page_start or (chunk.page_start if chunk else None)
        page_end = candidate.page_end or (chunk.page_end if chunk else page_start)
        block_ids = list(chunk_meta.get("block_ids") or [])
        highlight_blocks = []
        for block_id in block_ids:
            highlight_blocks.append(
                {
                    "page_no": page_start,
                    "block_id": block_id,
                    "bbox": None,
                    "type": "text",
                }
            )
        if highlight_blocks:
            return highlight_blocks

        if not page_start:
            return []
        end_page = page_end or page_start
        output = []
        for page_no in range(int(page_start), int(end_page) + 1):
            output.append(
                {
                    "page_no": page_no,
                    "block_id": None,
                    "bbox": None,
                    "type": "page",
                }
            )
        return output

    def _confidence_label(self, level: str | None) -> str:
        mapping = {"strong": "强相关", "medium": "疑似相关", "low": "低相关"}
        return mapping.get(level or "", level or "-")

    def _sort_evidences(self, evidences: list[dict]) -> list[dict]:
        return sorted(
            evidences,
            key=lambda item: (
                CONFIDENCE_ORDER.get(item.get("confidence_level") or "", 99),
                -(item.get("rerank_score") or 0),
                -(item.get("vector_score") or 0),
                -(item.get("match_score") or 0),
            ),
        )


review_workbench_service = ReviewWorkbenchService()
