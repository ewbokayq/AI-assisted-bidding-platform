"""Persist and merge human review scores for history evaluation runs."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.history_manual_score import HistoryManualScore
from app.models.score_item import ScoreItem
from app.services.ai_scoring_service import ai_scoring_service


logger = logging.getLogger(__name__)

CONFIRMED_STATUSES = {"confirmed", "adjusted"}
EVIDENCE_VERIFY_STATUSES = {"unchecked", "supported", "insufficient"}
RISK_VERIFY_STATUSES = {"unchecked", "ignored", "confirmed"}


from app.services.score_policy import NO_EVIDENCE_ZERO, public_result


class HistoryManualScoreService:
    def list_for_run(self, db: Session, history_run_id: int) -> list[HistoryManualScore]:
        return (
            db.query(HistoryManualScore)
            .filter(HistoryManualScore.history_run_id == history_run_id)
            .order_by(HistoryManualScore.score_item_id.asc())
            .all()
        )

    def map_for_run(self, db: Session, history_run_id: int) -> dict[int, dict[str, Any]]:
        rows = self.list_for_run(db, history_run_id)
        return {int(row.score_item_id): self.serialize(row) for row in rows}

    def serialize(self, row: HistoryManualScore) -> dict[str, Any]:
        scored = self._is_scored(row)
        return {
            "id": row.id,
            "history_run_id": row.history_run_id,
            "score_item_id": row.score_item_id,
            "tender_file_id": row.tender_file_id,
            "final_score": float(row.final_score) if row.final_score is not None else None,
            "review_status": row.review_status,
            "reviewer_comment": row.reviewer_comment,
            "evidence_verify_status": row.evidence_verify_status or "unchecked",
            "risk_verify_status": row.risk_verify_status or "unchecked",
            "version": int(row.version or 1),
            "update_time": row.update_time.isoformat() if row.update_time else None,
            "is_manual_scored": scored,
        }

    def _is_scored(self, row: HistoryManualScore | dict[str, Any] | None) -> bool:
        if not row:
            return False
        if isinstance(row, dict):
            status = row.get("review_status")
            score = row.get("final_score")
        else:
            status = row.review_status
            score = float(row.final_score) if row.final_score is not None else None
        # Confirmed/adjusted with an explicit final_score (including 0) counts as scored.
        return status in CONFIRMED_STATUSES and score is not None

    def scoring_meta(
        self,
        db: Session,
        score_item_id: int,
        *,
        node: dict[str, Any] | None = None,
        score_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return bounds / allowed discrete scores for UI controls."""
        node = node or {}
        score_result = score_result or {}
        item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
        upper_raw = (
            score_result.get("max_score")
            if score_result.get("max_score") is not None
            else node.get("max_score")
        )
        upper = ai_scoring_service._to_decimal(upper_raw if upper_raw is not None else 0)
        if item is not None:
            lower, upper = ai_scoring_service._resolve_score_bounds(item, upper)
            allowed = ai_scoring_service._allowed_scores(item)
            rule_text = item.score_rule or node.get("score_rule") or node.get("source_text")
            parent_path = ai_scoring_service._parent_path_text(item)
            step_text = "\n".join(part for part in (item.ai_reason, item.score_rule) if part)
        else:
            reason = (
                score_result.get("score_reason")
                or node.get("score_rule")
                or node.get("source_text")
                or node.get("ai_reason")
            )
            lower, upper = ai_scoring_service._bounds_from_text(reason, upper)
            allowed = None
            rule_text = node.get("score_rule") or node.get("source_text") or reason
            parent_path = node.get("category") or ""
            step_text = reason or ""

        import re

        step_match = re.search(r"score_step=(-?\d+(?:\.\d+)?)", step_text or "")
        step = None
        if step_match and step_match.group(1) not in {"", "None"}:
            try:
                step = float(Decimal(step_match.group(1)))
            except (InvalidOperation, ValueError):
                step = None

        allowed_floats = None
        if allowed:
            allowed_floats = [float(value) for value in allowed]

        return {
            "min_score": float(lower),
            "max_score": float(upper),
            "allowed_scores": allowed_floats,
            "score_step": step,
            "score_rule": rule_text,
            "parent_path": parent_path,
            "item_name": (
                (item.item_name if item is not None else None)
                or node.get("title")
                or node.get("item_name")
                or score_result.get("item_name")
            ),
        }

    def _validate_score(
        self,
        raw_score: Decimal | float | int | str,
        *,
        lower: Decimal,
        upper: Decimal,
        allowed: list[Decimal] | None,
    ) -> Decimal:
        try:
            value = Decimal(str(raw_score))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("人工评分必须是合法数字") from exc

        if value < lower or value > upper:
            raise ValueError(f"人工评分必须在 {lower}–{upper} 分范围内")

        if allowed:
            quantized = {item.quantize(Decimal("0.01")) for item in allowed}
            if value.quantize(Decimal("0.01")) not in quantized:
                labels = "、".join(
                    format(item, "f").rstrip("0").rstrip(".") or "0" for item in allowed
                )
                raise ValueError(f"人工评分必须是合法档位：{labels}")
            return value.quantize(Decimal("0.01"))

        return value.quantize(Decimal("0.01"))

    def confirm(
        self,
        db: Session,
        *,
        project_id: int,
        history_run_id: int,
        score_item_id: int,
        final_score: Decimal | float | int | str | None = None,
        review_status: str | None = None,
        reviewer_comment: str | None = None,
        evidence_verify_status: str | None = None,
        risk_verify_status: str | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        from app.services.evaluation_history_service import evaluation_history_service

        run = (
            db.query(EvaluationHistoryRun)
            .filter(
                EvaluationHistoryRun.id == history_run_id,
                EvaluationHistoryRun.project_id == project_id,
            )
            .first()
        )
        if not run:
            raise ValueError("历史评标记录不存在")

        detail = evaluation_history_service.get_score_item_detail_from_snapshot(run, score_item_id)
        if not detail or detail.get("status") == "missing":
            raise ValueError("历史评分项不存在")

        score_provided = final_score is not None and final_score != ""
        if review_status is not None and review_status not in {"pending", "confirmed", "adjusted"}:
            raise ValueError("review_status 只能是 pending / confirmed / adjusted")
        if evidence_verify_status is not None and evidence_verify_status not in EVIDENCE_VERIFY_STATUSES:
            raise ValueError("evidence_verify_status 无效")
        if risk_verify_status is not None and risk_verify_status not in RISK_VERIFY_STATUSES:
            raise ValueError("risk_verify_status 无效")

        node = detail.get("node") or {}
        score_result = detail.get("score_result") or {}
        item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()

        normalized_score = None
        if score_provided:
            upper = ai_scoring_service._to_decimal(
                score_result.get("max_score")
                if score_result.get("max_score") is not None
                else node.get("max_score")
            )
            if item is not None:
                lower, upper = ai_scoring_service._resolve_score_bounds(item, upper)
                allowed = ai_scoring_service._allowed_scores(item)
            else:
                reason = score_result.get("score_reason") or node.get("score_rule") or node.get("source_text")
                lower, upper = ai_scoring_service._bounds_from_text(reason, upper)
                allowed = None
            normalized_score = self._validate_score(
                final_score,
                lower=lower,
                upper=upper,
                allowed=allowed,
            )

        existing = (
            db.query(HistoryManualScore)
            .filter(
                HistoryManualScore.history_run_id == history_run_id,
                HistoryManualScore.score_item_id == score_item_id,
            )
            .first()
        )
        if existing and expected_version is not None and int(existing.version or 1) != int(expected_version):
            raise ValueError(
                f"该评分项已被其他人更新（当前版本 {existing.version}），请刷新后重试"
            )

        # Score confirm requires a valid score; risk/comment-only updates do not.
        effective_review_status = review_status
        if score_provided:
            effective_review_status = review_status or "confirmed"
            if effective_review_status in CONFIRMED_STATUSES and normalized_score is None:
                raise ValueError("确认人工评分时必须提供合法分数（含合法的0分）")
        elif effective_review_status in CONFIRMED_STATUSES and (
            not existing or existing.final_score is None
        ):
            raise ValueError("确认人工评分时必须提供合法分数（含合法的0分）")

        tender_file_id = (
            node.get("tender_file_id")
            or node.get("source_file_id")
            or node.get("file_id")
            or score_result.get("tender_file_id")
        )
        if existing:
            if score_provided:
                existing.final_score = normalized_score
                existing.review_status = effective_review_status or "confirmed"
            elif effective_review_status is not None and effective_review_status == "pending":
                # Explicit pending without score keeps / clears scoring state only when no score sent.
                pass
            if reviewer_comment is not None:
                existing.reviewer_comment = reviewer_comment
            if evidence_verify_status is not None:
                existing.evidence_verify_status = evidence_verify_status
            if risk_verify_status is not None:
                existing.risk_verify_status = risk_verify_status
            existing.tender_file_id = int(tender_file_id) if tender_file_id else existing.tender_file_id
            existing.version = int(existing.version or 1) + 1
            row = existing
        else:
            if score_provided:
                create_status = effective_review_status or "confirmed"
            else:
                create_status = "pending"
            row = HistoryManualScore(
                project_id=project_id,
                history_run_id=history_run_id,
                score_item_id=score_item_id,
                tender_file_id=int(tender_file_id) if tender_file_id else None,
                final_score=normalized_score,
                review_status=create_status,
                reviewer_comment=reviewer_comment,
                evidence_verify_status=evidence_verify_status or "unchecked",
                risk_verify_status=risk_verify_status or "unchecked",
                version=1,
            )
            db.add(row)

        db.commit()
        db.refresh(row)
        return self.serialize(row)

    def merge_into_results_payload(
        self,
        db: Session,
        history_run_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not payload or payload.get("status") == "missing":
            return payload
        manual_map = self.map_for_run(db, history_run_id)
        payload = dict(payload)
        payload["manual_scores"] = list(manual_map.values())

        score_results = []
        for item in payload.get("score_results") or []:
            row = dict(item)
            score_item_id = int(row.get("score_item_id") or 0)
            # Preserve AI suggested score; do not let snapshot-time live confirm pollute history manual state.
            row = public_result(row)
            manual = manual_map.get(score_item_id)
            if manual and self._is_scored(manual):
                row["final_score"] = manual.get("final_score")
                row["review_status"] = manual.get("review_status")
                row["reviewer_comment"] = manual.get("reviewer_comment")
                row["evidence_verify_status"] = manual.get("evidence_verify_status")
                row["risk_verify_status"] = manual.get("risk_verify_status") or "unchecked"
                row["manual_score_version"] = manual.get("version")
                row["is_manual_scored"] = True
            else:
                row["final_score"] = None
                row["review_status"] = "pending"
                row["reviewer_comment"] = (manual or {}).get("reviewer_comment")
                row["is_manual_scored"] = False
                row["evidence_verify_status"] = (manual or {}).get("evidence_verify_status") or "unchecked"
                row["risk_verify_status"] = (manual or {}).get("risk_verify_status") or "unchecked"
                row["manual_score_version"] = (manual or {}).get("version")
            score_results.append(row)
        payload["score_results"] = score_results

        def patch_tree(nodes: list[dict]) -> list[dict]:
            patched = []
            for node in nodes or []:
                item = dict(node)
                children = item.get("children") or []
                if children:
                    item["children"] = patch_tree(children)
                score_item_id = int(item.get("score_item_id") or 0)
                manual = manual_map.get(score_item_id) if score_item_id else None
                ai = public_result(dict(item["ai_score_result"])) if item.get("ai_score_result") else {}
                if manual and self._is_scored(manual):
                    ai["final_score"] = manual.get("final_score")
                    ai["review_status"] = manual.get("review_status")
                    ai["reviewer_comment"] = manual.get("reviewer_comment")
                    item["ai_score_result"] = ai
                    item["review_status"] = manual.get("review_status")
                    item["is_manual_scored"] = True
                    item["evidence_verify_status"] = manual.get("evidence_verify_status")
                    item["risk_verify_status"] = manual.get("risk_verify_status") or "unchecked"
                    item["manual_score_version"] = manual.get("version")
                    item["reviewer_comment"] = manual.get("reviewer_comment")
                elif score_item_id:
                    if ai:
                        ai = dict(ai)
                        ai["final_score"] = None
                        ai["review_status"] = "pending"
                        if manual and manual.get("reviewer_comment") is not None:
                            ai["reviewer_comment"] = manual.get("reviewer_comment")
                        item["ai_score_result"] = ai
                    item["is_manual_scored"] = False
                    item["review_status"] = "pending"
                    item["evidence_verify_status"] = (manual or {}).get("evidence_verify_status") or "unchecked"
                    item["risk_verify_status"] = (manual or {}).get("risk_verify_status") or "unchecked"
                    item["manual_score_version"] = (manual or {}).get("version")
                    item["reviewer_comment"] = (manual or {}).get("reviewer_comment")
                patched.append(item)
            return patched

        payload["score_tree"] = patch_tree(payload.get("score_tree") or [])
        payload["manual_score_stats"] = self.build_stats(payload)
        return payload

    def build_stats(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Per-tender-file manual scoring stats from merged payload."""
        trees = payload.get("score_tree") or []
        by_file: dict[int, dict[str, Any]] = {}

        def walk(node: dict, tender_file_id: int | None = None, ancestors: list[str] | None = None):
            file_id = int(
                node.get("tender_file_id")
                or node.get("source_file_id")
                or node.get("file_id")
                or tender_file_id
                or 0
            )
            title = node.get("title") or node.get("item_name") or node.get("category") or ""
            path = list(ancestors or [])
            children = node.get("children") or []
            if children:
                next_path = path + ([title] if title else [])
                for child in children:
                    walk(child, file_id or tender_file_id, next_path)
                return
            if not (node.get("node_type") == "item" or node.get("score_item_id") or node.get("ai_score_result")):
                return
            if not file_id:
                return
            bucket = by_file.setdefault(
                file_id,
                {
                    "tender_file_id": file_id,
                    "total_items": 0,
                    "manual_scored": 0,
                    "manual_pending": 0,
                    "need_review": 0,
                    "ai_sum": 0.0,
                    "ai_sum_ready": True,
                    "manual_sum": 0.0,
                    "max_sum": 0.0,
                },
            )
            bucket["total_items"] += 1
            ai = node.get("ai_score_result") or {}
            suggested = ai.get("suggested_score")
            if suggested is None or suggested == "":
                bucket["ai_sum_ready"] = False
            else:
                bucket["ai_sum"] += float(suggested)
            max_score = node.get("max_score")
            if max_score is not None and max_score != "":
                bucket["max_sum"] += float(max_score)
            if node.get("is_manual_scored") and ai.get("final_score") is not None:
                bucket["manual_scored"] += 1
                bucket["manual_sum"] += float(ai.get("final_score"))
            else:
                bucket["manual_pending"] += 1
            if self._leaf_needs_review(node, ai):
                bucket["need_review"] += 1

        for root in trees:
            walk(root)

        aspects = []
        for file_id, bucket in by_file.items():
            total = int(bucket["total_items"])
            scored = int(bucket["manual_scored"])
            pending = int(bucket["manual_pending"])
            complete = total > 0 and pending == 0
            aspects.append(
                {
                    "tender_file_id": file_id,
                    "total_items": total,
                    "manual_scored": scored,
                    "manual_pending": pending,
                    "need_review": int(bucket["need_review"]),
                    "completion_rate": round((scored / total) * 100, 1) if total else 0.0,
                    "ai_suggested_score": round(bucket["ai_sum"], 2) if bucket["ai_sum_ready"] else None,
                    "max_score": round(bucket["max_sum"], 2) if bucket["max_sum"] else None,
                    "manual_scored_subtotal": round(bucket["manual_sum"], 2),
                    "manual_final_score": round(bucket["manual_sum"], 2) if complete else None,
                    "manual_status": "completed" if complete else ("in_progress" if scored else "not_started"),
                }
            )
        return {"aspects": aspects}

    def _leaf_needs_review(self, node: dict[str, Any], ai: dict[str, Any]) -> bool:
        if node.get("need_manual_review") or ai.get("need_manual_review") or ai.get("risk_warning"):
            return True
        if ai.get("score_status") in {
            "success_no_evidence",
            NO_EVIDENCE_ZERO,
            "parse_failed",
            "need_review",
            "model_failed",
        }:
            return True
        if node.get("review_status") == "risk":
            return True
        # AI score outside declared leaf bounds is anomalous and needs review.
        suggested = ai.get("suggested_score")
        if suggested is None or suggested == "":
            return False
        try:
            value = float(suggested)
        except (TypeError, ValueError):
            return True
        min_score = node.get("min_score")
        max_score = node.get("max_score")
        try:
            if min_score is not None and min_score != "" and value < float(min_score):
                return True
            if max_score is not None and max_score != "" and value > float(max_score):
                return True
        except (TypeError, ValueError):
            return False
        return False


history_manual_score_service = HistoryManualScoreService()
