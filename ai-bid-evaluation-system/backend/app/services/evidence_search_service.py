import re
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.document_chunk import DocumentChunk
from app.services.chunk_versions import chunk_filter
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile


class EvidenceSearchService:
    BUILTIN_KEYWORDS = [
        "业绩",
        "案例",
        "合同",
        "中标通知书",
        "验收",
        "资质",
        "证书",
        "人员",
        "项目经理",
        "一级建造师",
        "职称",
        "技术方案",
        "实施方案",
        "售后",
        "服务承诺",
        "质量保证",
        "进度计划",
        "设备",
        "报价",
        "商务响应",
        "技术响应",
        "偏离表",
    ]

    MIN_SCORE = 0.05
    TOP_K = 5

    def search_project(self, db: Session, project_id: int) -> list[EvidenceCandidate]:
        score_items = (
            db.query(ScoreItem)
            .filter(ScoreItem.project_id == project_id, ScoreItem.live_clause())
            .order_by(ScoreItem.item_index.asc())
            .all()
        )
        if not score_items:
            raise ValueError("请先提取评分项")

        bid_files = db.query(UploadedFile).filter(UploadedFile.project_id == project_id, UploadedFile.file_type == "bid").all()
        if not bid_files:
            raise ValueError("请先上传投标文件")

        grouped = {}
        for item in score_items:
            grouped.setdefault(item.selection_hash, []).append(item)
        candidates = []
        for selection_hash, items in grouped.items():
            chunks = self._get_bid_chunks(db, project_id, bid_files, selection_hash)
            if not chunks:
                raise ValueError("请先为投标文件生成切片")
            candidates.extend(self._build_candidates(items, chunks))

        db.query(EvidenceCandidate).filter(
            EvidenceCandidate.project_id == project_id,
            EvidenceCandidate.score_item_id.in_([item.id for item in score_items]),
        ).delete(synchronize_session=False)
        for candidate in candidates:
            db.add(candidate)
        db.commit()
        for candidate in candidates:
            db.refresh(candidate)
        return candidates

    def search_score_item(self, db: Session, score_item_id: int) -> list[EvidenceCandidate]:
        score_item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
        if not score_item:
            raise ValueError("评分项不存在")

        bid_files = db.query(UploadedFile).filter(UploadedFile.project_id == score_item.project_id, UploadedFile.file_type == "bid").all()
        if not bid_files:
            raise ValueError("请先上传投标文件")

        chunks = self._get_bid_chunks(db, score_item.project_id, bid_files, score_item.selection_hash)
        if not chunks:
            raise ValueError("请先为投标文件生成切片")

        db.query(EvidenceCandidate).filter(EvidenceCandidate.score_item_id == score_item_id).delete()
        candidates = self._build_candidates([score_item], chunks)
        for candidate in candidates:
            db.add(candidate)
        db.commit()
        for candidate in candidates:
            db.refresh(candidate)
        return candidates

    def _get_bid_chunks(self, db: Session, project_id: int, bid_files: list[UploadedFile], selection_hash=None) -> list[DocumentChunk]:
        bid_file_ids = [item.id for item in bid_files]
        return (
            db.query(DocumentChunk)
            .filter(DocumentChunk.project_id == project_id, chunk_filter(db, bid_file_ids, selection_hash))
            .order_by(DocumentChunk.file_id.asc(), DocumentChunk.chunk_index.asc())
            .all()
        )

    def _build_candidates(self, score_items: list[ScoreItem], chunks: list[DocumentChunk]) -> list[EvidenceCandidate]:
        candidates = []
        for score_item in score_items:
            scored = []
            keywords = self._generate_keywords(score_item)
            for chunk in chunks:
                match_score, reason = self._score_chunk(score_item, chunk, keywords)
                if match_score >= self.MIN_SCORE:
                    scored.append((match_score, reason, chunk))

            scored.sort(key=lambda item: item[0], reverse=True)
            for match_score, reason, chunk in scored[: self.TOP_K]:
                candidates.append(
                    EvidenceCandidate(
                        project_id=score_item.project_id,
                        score_item_id=score_item.id,
                        selection_hash=score_item.selection_hash,
                        evaluation_task_id=score_item.evaluation_task_id,
                        bid_file_id=chunk.file_id,
                        chunk_id=chunk.id,
                        chunk_title_path=chunk.title_path,
                        page_start=chunk.page_start,
                        page_end=chunk.page_end,
                        evidence_text=self._build_evidence_text(chunk),
                        match_score=Decimal(str(round(match_score, 4))),
                        search_method="keyword",
                        match_reason=reason,
                    )
                )
        return candidates

    def _build_evidence_text(self, chunk: DocumentChunk) -> str:
        content = (chunk.content or "").strip()
        if content:
            return content
        return (chunk.title_path or "").strip()

    def _generate_keywords(self, score_item: ScoreItem) -> dict[str, set[str]]:
        return {
            "item_name": self._extract_keywords(score_item.item_name),
            "category": self._extract_keywords(score_item.category),
            "score_rule": self._extract_keywords(score_item.score_rule or ""),
            "evidence_required": self._extract_keywords(score_item.evidence_required or ""),
        }

    def _extract_keywords(self, text: str) -> set[str]:
        keywords = set()
        for keyword in self.BUILTIN_KEYWORDS:
            if keyword in text:
                keywords.add(keyword)

        for token in re.findall(r"[\u4e00-\u9fa5]{2,}|\d+(?:\.\d+)?", text):
            if len(token) <= 12:
                keywords.add(token)
            elif len(token) > 12:
                for keyword in self.BUILTIN_KEYWORDS:
                    if keyword in token:
                        keywords.add(keyword)
        return keywords

    def _score_chunk(self, score_item: ScoreItem, chunk: DocumentChunk, keywords: dict[str, set[str]]) -> tuple[float, str]:
        title = chunk.title_path or ""
        content = chunk.content or ""
        hit_keywords = set()
        title_hits = set()
        raw_score = 0.0

        for keyword in keywords["item_name"]:
            if keyword in content:
                count = content.count(keyword)
                raw_score += 3 + count * 0.3
                hit_keywords.add(keyword)
            if keyword in title:
                raw_score += 2
                title_hits.add(keyword)

        for keyword in keywords["evidence_required"]:
            if keyword in content:
                count = content.count(keyword)
                raw_score += 2 + count * 0.25
                hit_keywords.add(keyword)
            if keyword in title:
                raw_score += 2
                title_hits.add(keyword)

        for keyword in keywords["score_rule"] | keywords["category"]:
            if keyword in content:
                count = content.count(keyword)
                raw_score += 1 + count * 0.2
                hit_keywords.add(keyword)
            if keyword in title:
                raw_score += 2
                title_hits.add(keyword)

        normalized_score = min(raw_score / 20, 1.0)
        reason_parts = []
        if hit_keywords:
            reason_parts.append(f"命中关键词：{'、'.join(sorted(hit_keywords))}")
        if title_hits:
            reason_parts.append(f"标题路径包含：{'、'.join(sorted(title_hits))}")
        if not reason_parts:
            reason_parts.append("未命中明显关键词")
        return normalized_score, "；".join(reason_parts)


evidence_search_service = EvidenceSearchService()
