"""Reranker evidence recall + short, retryable DB persistence."""

from __future__ import annotations

import logging
import threading
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.document_chunk import DocumentChunk
from app.services.chunk_versions import chunk_filter, index_scope
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.services.embedding_service import embedding_service
from app.services.reranker_service import reranker_service
from app.services.vector_store_service import vector_store_service
from app.utils.db_retry import run_with_db_retry


logger = logging.getLogger(__name__)

VECTOR_RECALL_TOP_K = 30
RERANK_TOP_N = 10
MAX_EVIDENCE_PER_ITEM = 10
TARGET_STRONG_MEDIUM_COUNT = 5
STRONG_THRESHOLD = 0.65
MEDIUM_THRESHOLD = 0.45
CONFIDENCE_LABELS = {
    "strong": "强相关",
    "medium": "疑似相关",
    "low": "低相关",
}

# Serialize only the short DELETE+INSERT replace on evidence_candidates.
# Model compute (embedding/rerank) remains concurrent across tasks.
_evidence_write_semaphore = threading.Semaphore(
    max(1, int(getattr(settings, "EVALUATION_EVIDENCE_WRITE_CONCURRENCY", 1) or 1))
)


class EvidenceRerankService:
    def classify_confidence(self, rerank_score: float | None, match_score: float | None = None) -> tuple[str, bool]:
        score = rerank_score
        if score is None:
            score = match_score
        if score is None:
            return "low", False
        if score >= STRONG_THRESHOLD:
            return "strong", True
        if score >= MEDIUM_THRESHOLD:
            return "medium", True
        return "low", False

    def has_valid_evidence(self, reranked_results: list[dict]) -> bool:
        if not reranked_results:
            return False
        top_score = self._primary_score(reranked_results[0])
        if top_score is None:
            return False
        return top_score >= MEDIUM_THRESHOLD

    def select_evidence_records(self, reranked_results: list[dict]) -> list[dict]:
        enriched: list[dict] = []
        seen_chunk_ids: set[int] = set()
        for item in reranked_results:
            chunk_id = int(item.get("chunk_id") or 0)
            if chunk_id in seen_chunk_ids:
                continue
            rerank_score = item.get("rerank_score")
            match_score = item.get("match_score")
            level, is_valid = self.classify_confidence(rerank_score, match_score)
            enriched.append(
                {
                    **item,
                    "confidence_level": level,
                    "is_valid_evidence": is_valid,
                }
            )
            seen_chunk_ids.add(chunk_id)

        enriched.sort(
            key=lambda row: (
                0 if row["confidence_level"] == "strong" else 1 if row["confidence_level"] == "medium" else 2,
                -(self._primary_score(row) or 0),
            ),
        )

        strong_medium = [row for row in enriched if row["confidence_level"] in {"strong", "medium"}]
        low_items = [row for row in enriched if row["confidence_level"] == "low"]

        selected: list[dict] = []
        selected_ids: set[int] = set()

        def append_rows(rows: list[dict], limit: int | None = None) -> None:
            for row in rows:
                if limit is not None and len(selected) >= limit:
                    return
                if len(selected) >= MAX_EVIDENCE_PER_ITEM:
                    return
                chunk_id = int(row["chunk_id"])
                if chunk_id in selected_ids:
                    continue
                selected.append(row)
                selected_ids.add(chunk_id)

        append_rows(strong_medium[:TARGET_STRONG_MEDIUM_COUNT])
        if len(selected) < TARGET_STRONG_MEDIUM_COUNT:
            append_rows(low_items, TARGET_STRONG_MEDIUM_COUNT)
        append_rows(strong_medium)
        append_rows(low_items)
        return selected[:MAX_EVIDENCE_PER_ITEM]

    def build_score_item_query(self, score_item: ScoreItem, include_category: bool = True) -> str:
        return self._build_score_item_query(score_item, include_category=include_category)

    def recall_score_item_candidates(
        self,
        db: Session,
        score_item: ScoreItem,
        bid_file_ids: list[int],
        top_k: int = VECTOR_RECALL_TOP_K,
    ) -> list[dict]:
        return self._vector_recall(db, score_item, set(bid_file_ids), top_k=top_k)

    def search_score_item_evidence(
        self,
        db: Session,
        score_item: ScoreItem,
        bid_file_ids: list[int],
    ) -> list[dict]:
        bid_file_id_set = set(bid_file_ids)
        vector_results = self._vector_recall(db, score_item, bid_file_id_set, top_k=VECTOR_RECALL_TOP_K)
        if not vector_results:
            logger.info(
                "证据向量召回为空：score_item_id=%s item_name=%s bid_file_ids=%s",
                score_item.id,
                score_item.item_name,
                bid_file_ids,
            )
            return []

        query = self._build_score_item_query(score_item, include_category=False)
        logger.info(
            "证据精排评分项输入 score_item_id=%s item_name_chars=%s score_rule_chars=%s "
            "evidence_required_chars=%s",
            score_item.id,
            len(score_item.item_name or ""),
            len(score_item.score_rule or ""),
            len(score_item.evidence_required or ""),
        )
        try:
            reranked = reranker_service.rerank(
                query,
                vector_results,
                top_k=RERANK_TOP_N,
                score_item_id=score_item.id,
            )
        except Exception as exc:
            if settings.RERANKER_PROVIDER == "company_api":
                logger.warning(
                    "Reranker 精排失败 score_item_id=%s error_type=%s",
                    score_item.id,
                    type(exc).__name__,
                )
                raise RuntimeError(
                    f"Reranker 调用失败，证据精排未完成：score_item_id={score_item.id}"
                ) from exc
            logger.warning(
                "Reranker 降级为向量分：score_item_id=%s error=%s",
                score_item.id,
                exc,
            )
            reranked = [
                self._with_vector_only_fields(item, reason=f"向量检索命中；Reranker 不可用：{exc}")
                for item in vector_results[:RERANK_TOP_N]
            ]
        else:
            reranked = [self._with_reranker_fields(item) for item in reranked]

        selected = self.select_evidence_records(reranked)
        logger.info(
            "证据精排完成：score_item_id=%s item_name=%s recall=%s rerank=%s selected=%s valid=%s top1=%s",
            score_item.id,
            score_item.item_name,
            len(vector_results),
            len(reranked),
            len(selected),
            sum(1 for row in selected if row["is_valid_evidence"]),
            self._primary_score(selected[0]) if selected else None,
        )
        return selected

    def build_evidence_candidate(
        self,
        project_id: int,
        score_item_id: int,
        result: dict,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> EvidenceCandidate:
        level = result["confidence_level"]
        is_valid = result["is_valid_evidence"]
        rerank_score = result.get("rerank_score")
        match_reason = result.get("match_reason") or ""
        if not is_valid:
            match_reason = (
                f"{match_reason}；置信度较低（{CONFIDENCE_LABELS.get(level, level)}），仅供人工复核。"
            ).strip("；")

        return EvidenceCandidate(
            project_id=project_id,
            evaluation_task_id=evaluation_task_id,
            selection_hash=selection_hash,
            score_item_id=score_item_id,
            bid_file_id=result["file_id"],
            chunk_id=result["chunk_id"],
            chunk_title_path=result.get("title_path"),
            page_start=result.get("page_start"),
            page_end=result.get("page_end"),
            evidence_text=self._build_evidence_text(result),
            match_score=Decimal(str(round(float(result["match_score"]), 4))),
            vector_score=Decimal(str(round(float(result["similarity_score"]), 4))),
            rerank_score=self._decimal_or_none(rerank_score),
            confidence_level=level,
            is_valid_evidence=is_valid,
            search_method=result.get("search_method"),
            match_reason=match_reason,
        )

    def run_project_rerank(
        self,
        db: Session,
        project_id: int,
        score_items: list[ScoreItem],
        bid_file_ids: list[int],
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> tuple[list[EvidenceCandidate], dict]:
        """Compute rerank results first, then persist with a short retryable transaction.

        Critical fix: never hold DELETE/INSERT locks while calling Embedding/Reranker.
        """
        # ---- Phase 1: model compute (read-only DB usage; no evidence write locks) ----
        prepared_rows: list[dict] = []
        stats = {
            "total": 0,
            "valid": 0,
            "no_valid_items": 0,
            "strong": 0,
            "medium": 0,
            "low": 0,
        }

        for score_item in score_items:
            selected = self.search_score_item_evidence(db, score_item, bid_file_ids)
            if not selected:
                continue
            if not any(row["is_valid_evidence"] for row in selected):
                stats["no_valid_items"] += 1
            for row in selected:
                prepared_rows.append(
                    {
                        "score_item_id": int(score_item.id),
                        "result": row,
                    }
                )
                stats["total"] += 1
                if row["is_valid_evidence"]:
                    stats["valid"] += 1
                level_key = row["confidence_level"]
                if level_key in stats:
                    stats[level_key] += 1

        # Detach from parent session before write retries open their own sessions.
        try:
            db.expire_all()
        except Exception:
            pass

        # ---- Phase 2: short replace transaction (retryable) ----
        saved = self.replace_evidence_candidates(
            project_id=project_id,
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
            prepared_rows=prepared_rows,
            context_label=f"task={evaluation_task_id} hash={selection_hash}",
        )
        return saved, stats

    def replace_evidence_candidates(
        self,
        *,
        project_id: int,
        selection_hash: str | None,
        evaluation_task_id: int | None,
        prepared_rows: list[dict],
        context_label: str = "",
    ) -> list[EvidenceCandidate]:
        """Atomically replace LIVE evidence for one file combination.

        ``evidence_candidates`` is the current working set for a selection_hash
        (same evaluation_tasks row is reused across Qwen/GLM re-runs). Historical
        rerank outputs must NOT be read from this table — they are frozen per
        ``run_instance_id`` into ``rerank_evidence`` artifacts and
        ``results_snapshot_json.evidence_map``.

        DELETE scope is therefore selection_hash (not evaluation_task_id alone):
        task_id is shared across re-runs of the same combo and cannot isolate
        history. Whole-unit DELETE+INSERT stays idempotent under 1213 retry.
        """

        max_attempts = max(1, int(getattr(settings, "EVALUATION_DB_DEADLOCK_MAX_RETRIES", 3) or 3))
        base_delay = float(getattr(settings, "EVALUATION_DB_DEADLOCK_BASE_DELAY_SECONDS", 0.05) or 0.05)

        def _write_once() -> list[EvidenceCandidate]:
            write_db = SessionLocal()
            acquired = False
            try:
                acquired = _evidence_write_semaphore.acquire(timeout=120)
                if not acquired:
                    raise TimeoutError("获取证据写入限流信号量超时")

                # Live working-set replace for this file combination only.
                if selection_hash:
                    write_db.query(EvidenceCandidate).filter(
                        EvidenceCandidate.selection_hash == selection_hash
                    ).delete(synchronize_session=False)
                else:
                    write_db.query(EvidenceCandidate).filter(
                        EvidenceCandidate.project_id == project_id
                    ).delete(synchronize_session=False)

                saved: list[EvidenceCandidate] = []
                for item in prepared_rows:
                    candidate = self.build_evidence_candidate(
                        project_id,
                        int(item["score_item_id"]),
                        item["result"],
                        selection_hash=selection_hash,
                        evaluation_task_id=evaluation_task_id,
                    )
                    write_db.add(candidate)
                    saved.append(candidate)

                write_db.commit()
                for candidate in saved:
                    write_db.refresh(candidate)
                # Expunge so objects remain usable after session close.
                for candidate in saved:
                    write_db.expunge(candidate)
                return saved
            except Exception:
                try:
                    write_db.rollback()
                except Exception:
                    pass
                raise
            finally:
                if acquired:
                    _evidence_write_semaphore.release()
                write_db.close()

        return run_with_db_retry(
            _write_once,
            max_attempts=max_attempts,
            base_delay_seconds=base_delay,
            operation_name=f"replace_evidence_candidates:{context_label}",
        )

    def _vector_recall(
        self,
        db: Session,
        score_item: ScoreItem,
        bid_file_id_set: set[int],
        top_k: int,
    ) -> list[dict]:
        query = self._build_score_item_query(score_item)
        query_embedding = embedding_service.encode_text(query)
        matches = vector_store_service.search(
            score_item.project_id,
            query_embedding,
            top_k=top_k,
            selection_hash=index_scope(db, getattr(score_item, "selection_hash", None)),
            file_ids=bid_file_id_set,
        )
        if not matches:
            return []
        chunk_ids = {int(match["metadata"].get("chunk_id") or 0) for match in matches}
        chunks = {chunk.id: chunk for chunk in db.query(DocumentChunk).filter(
            DocumentChunk.id.in_(chunk_ids),
            chunk_filter(db, list(bid_file_id_set), getattr(score_item, "selection_hash", None)),
        )}
        results = []
        for match in matches:
            chunk = chunks.get(int(match["metadata"].get("chunk_id") or 0))
            if not chunk:
                continue
            results.append(
                {
                    "chunk_id": chunk.id,
                    "file_id": chunk.file_id,
                    "title_path": chunk.title_path,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "content": chunk.content,
                    "similarity_score": match["similarity_score"],
                }
            )
        return results

    def _build_score_item_query(self, score_item: ScoreItem, include_category: bool = True) -> str:
        parts = [
            score_item.item_name,
            score_item.score_rule or "",
            score_item.evidence_required or "",
        ]
        if include_category:
            parts.append(score_item.category)
        return "\n".join(item for item in parts if item)

    def _with_vector_only_fields(self, result: dict, reason: str = "向量语义检索命中") -> dict:
        item = result.copy()
        item["match_score"] = item["similarity_score"]
        item["rerank_score"] = None
        item["search_method"] = "vector"
        item["match_reason"] = reason
        return item

    def _with_reranker_fields(self, result: dict) -> dict:
        item = result.copy()
        item["match_score"] = item["rerank_score"]
        item["search_method"] = "vector_rerank"
        item["match_reason"] = "向量检索召回，Reranker精排命中。"
        return item

    def _build_evidence_text(self, result: dict) -> str:
        content = (result.get("content") or "").strip()
        if content:
            return content
        return (result.get("title_path") or "").strip()

    def _primary_score(self, row: dict) -> float | None:
        rerank_score = row.get("rerank_score")
        if rerank_score is not None:
            return float(rerank_score)
        match_score = row.get("match_score")
        if match_score is not None:
            return float(match_score)
        return None

    def _decimal_or_none(self, value) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(round(float(value), 4)))


evidence_rerank_service = EvidenceRerankService()
