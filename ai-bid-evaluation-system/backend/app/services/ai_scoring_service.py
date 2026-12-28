import json
import re
import traceback
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.services.score_policy import FAILED, PENDING, validate_prediction
from app.models.ai_score_result import AIScoreResult
from app.models.evidence_candidate import EvidenceCandidate
from app.models.score_item import ScoreItem
from app.services.llm_client import llm_client
from app.services.evidence_rerank_service import CONFIDENCE_LABELS, MEDIUM_THRESHOLD
from app.services.model_runtime import (
    get_current_llm_model_id,
    get_current_model_selection,
)

RAW_RESPONSE_PREVIEW_LEN = 1000
RAW_RESPONSE_ERROR_SAVE_LEN = 2000

ProgressCallback = Callable[[dict[str, Any]], None]



class AIScoringService:
    STATUS_SUCCESS = "success"
    STATUS_SUCCESS_NO_EVIDENCE = "success_no_evidence"
    STATUS_PARSE_FAILED = "parse_failed"
    STATUS_MODEL_FAILED = "model_failed"
    STATUS_NEED_REVIEW = "need_review"

    SUCCESS_STATUSES = {STATUS_SUCCESS}
    FAILURE_STATUSES = FAILED

    SYSTEM_PROMPT = (
        "你是招投标评审专家，负责根据招标文件评分标准和投标文件证据生成“AI辅助评分建议”。"
        "你必须严格依据评分规则和证据内容判断，不能编造，不能替代专家最终结论。"
        "系统提供的证据已经过向量召回与Reranker精排，并标注置信等级（强相关/疑似相关）。"
        "你的职责是判断这些证据是否真正满足评分条件，而不是只要出现相似文字就给高分。"
        "若未找到明确有效证据，应标记人工复核，不能编造缺失的得分档，也不能擅自套用最低分或自行增加0分。"
        "你必须只输出一个 JSON 对象，不要输出任何解释文字，不要输出 Markdown 代码块。"
    )

    def score_project(
        self,
        db: Session,
        project_id: int,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
        tender_file_ids: list[int] | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> dict:
        score_item_query = db.query(ScoreItem).filter(
            ScoreItem.project_id == project_id,
            ScoreItem.live_clause(),
        )
        if selection_hash:
            score_item_query = score_item_query.filter(ScoreItem.selection_hash == selection_hash)
        elif tender_file_ids:
            score_item_query = score_item_query.filter(ScoreItem.file_id.in_(tender_file_ids))
        score_items = score_item_query.order_by(ScoreItem.item_index.asc()).all()
        if not score_items:
            raise ValueError("请先提取评分项")

        if not self._has_project_evidence(db, project_id, selection_hash=selection_hash):
            raise ValueError("请先检索投标证据")

        if selection_hash:
            db.query(AIScoreResult).filter(AIScoreResult.selection_hash == selection_hash).delete(
                synchronize_session=False
            )
        else:
            db.query(AIScoreResult).filter(AIScoreResult.project_id == project_id).delete(
                synchronize_session=False
            )
        db.commit()

        total = len(score_items)
        saved_results = []
        failed_items: list[dict] = []
        pending_count = 0
        completed_ids: set[int] = set()

        def _current_model_meta() -> tuple[str | None, str]:
            model_id = get_current_llm_model_id() or llm_client.resolve_model_id()
            return model_id, llm_client.get_display_name(model_id)

        current_llm_model_id, current_llm = _current_model_meta()

        def _emit(payload: dict[str, Any]) -> None:
            payload.setdefault("pending_count", pending_count)
            payload.setdefault("current_llm_model_id", current_llm_model_id)
            payload.setdefault("current_llm", current_llm)
            if progress_callback:
                progress_callback(payload)

        _emit(
            {
                "status": "running",
                "phase": "ai_score",
                "total": total,
                "completed": 0,
                "success_count": 0,
                "failed_count": 0,
                "percent": 0,
                "current_index": 1 if total else 0,
                "current_score_item_id": score_items[0].id if score_items else None,
                "current_item_name": score_items[0].item_name if score_items else "",
                "waiting_model": False,
                "current_llm": current_llm,
                "current_llm_model_id": current_llm_model_id,
                "message": f"AI评分进行中：0 / {total}",
            }
        )

        for index, score_item in enumerate(score_items, start=1):
            # Retries of the same leaf must not inflate the denominator/completed counts.
            if score_item.id in completed_ids:
                continue
            current_llm_model_id, current_llm = _current_model_meta()
            _emit(
                {
                    "status": "running",
                    "phase": "ai_score",
                    "total": total,
                    "completed": len(completed_ids),
                    "success_count": len(saved_results) - len(failed_items) - pending_count,
                    "failed_count": len(failed_items),
                    "percent": int(len(completed_ids) / total * 100) if total else 0,
                    "current_index": index,
                    "current_score_item_id": score_item.id,
                    "current_item_name": score_item.item_name or f"评分项#{score_item.id}",
                    "waiting_model": True,
                    "current_llm": current_llm,
                    "current_llm_model_id": current_llm_model_id,
                    "message": (
                        f"AI评分进行中：已完成 {len(completed_ids)} / {total} 条；"
                        f"正在执行第 {index} 条评分规则；等待模型响应中"
                    ),
                }
            )
            result, _ = self._score_item_internal(
                db,
                score_item,
                replace_existing=False,
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
            )
            completed_ids.add(score_item.id)
            saved_results.append(result)
            current_llm_model_id, current_llm = _current_model_meta()
            if result.score_status in PENDING:
                pending_count += 1
            is_failed = (result.score_status or "") in self.FAILURE_STATUSES
            if is_failed:
                failed_items.append(
                    {
                        "score_item_id": score_item.id,
                        "item_name": score_item.item_name,
                        "score_status": result.score_status,
                    }
                )
            success_count = len(saved_results) - len(failed_items) - pending_count
            percent = int(len(completed_ids) / total * 100) if total else 100
            _emit(
                {
                    "status": "running",
                    "phase": "ai_score",
                    "total": total,
                    "completed": len(completed_ids),
                    "success_count": success_count,
                    "failed_count": len(failed_items),
                    "percent": percent,
                    "current_index": index,
                    "current_score_item_id": score_item.id,
                    "current_item_name": score_item.item_name or f"评分项#{score_item.id}",
                    "waiting_model": False,
                    "current_llm": current_llm,
                    "current_llm_model_id": current_llm_model_id,
                    "message": f"AI评分进行中：已完成 {len(completed_ids)} / {total} 条",
                }
            )

        success_count = len(saved_results) - len(failed_items) - pending_count
        failed_count = len(failed_items)
        partial_failure = failed_count > 0
        # Only report 100% when every leaf task has truly finished (success or failed).
        final_percent = 100 if len(completed_ids) >= total and total > 0 else (
            int(len(completed_ids) / total * 100) if total else 0
        )
        current_llm_model_id, current_llm = _current_model_meta()
        _emit(
            {
                "status": "completed" if not partial_failure else "completed_with_failures",
                "phase": "ai_score",
                "total": total,
                "completed": len(completed_ids),
                "success_count": success_count,
                "failed_count": failed_count,
                "percent": final_percent,
                "current_index": total,
                "current_score_item_id": None,
                "current_item_name": "",
                "waiting_model": False,
                "current_llm": current_llm,
                "current_llm_model_id": current_llm_model_id,
                "message": (
                    f"AI评分完成：成功 {success_count} / {total} 条"
                    + (f"；失败 {failed_count} 条" if failed_count else "")
                    + (f"；待复核 {pending_count} 条" if pending_count else "")
                ),
            }
        )
        return {
            "items": saved_results,
            "pending_count": pending_count,
            "failed_items": failed_items,
            "success_count": success_count,
            "failed_count": failed_count,
            "partial_failure": partial_failure,
            "total": total,
            "current_llm": current_llm,
            "current_llm_model_id": current_llm_model_id,
        }

    def score_item(
        self,
        db: Session,
        score_item_id: int,
        replace_existing: bool = True,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> AIScoreResult:
        score_item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
        if not score_item:
            raise ValueError("评分项不存在")

        result, _ = self._score_item_internal(
            db,
            score_item,
            replace_existing=replace_existing,
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
        )
        return result

    def _score_item_internal(
        self,
        db: Session,
        score_item: ScoreItem,
        *,
        replace_existing: bool,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> tuple[AIScoreResult, dict | None]:
        diagnostics: dict = {
            "score_item_id": score_item.id,
            "item_name": score_item.item_name,
            "max_score": self._format_max_score_raw(score_item.max_score),
            "score_rule": (score_item.score_rule or "")[:500],
            "evidence_count": 0,
            "valid_evidence_count": 0,
            "llm_request_sent": False,
            "llm_response": None,
            "json_parse_error": None,
            "error": "",
            "traceback_summary": None,
        }

        try:
            max_score, max_score_issue = self._inspect_max_score(score_item)
            if max_score is None:
                diagnostics["error"] = max_score_issue or "max_score 无效"
                return self._save_fallback_result(
                    db,
                    score_item,
                    [],
                    "",
                    diagnostics,
                    fallback_status=self.STATUS_NEED_REVIEW,
                    score_reason="评分项最高分异常，系统无法可靠计算建议分，请人工复核。",
                    evidence_summary="评分项配置异常，未能执行自动评分。",
                    risk_warning="评分项 max_score 异常，需人工复核。",
                    selection_hash=selection_hash,
                    evaluation_task_id=evaluation_task_id,
                    replace_existing=replace_existing,
                )

            all_evidences = self._get_all_evidences(db, score_item.id)
            valid_evidences = [item for item in all_evidences if item.is_valid_evidence]
            diagnostics["evidence_count"] = len(all_evidences)
            diagnostics["valid_evidence_count"] = len(valid_evidences)

            if replace_existing:
                delete_query = db.query(AIScoreResult).filter(AIScoreResult.score_item_id == score_item.id)
                if selection_hash:
                    delete_query = delete_query.filter(AIScoreResult.selection_hash == selection_hash)
                delete_query.delete(synchronize_session=False)
                db.commit()

            if not all_evidences:
                return self._save_no_evidence_result(
                    db,
                    score_item,
                    max_score,
                    max_score_issue,
                    selection_hash=selection_hash,
                    evaluation_task_id=evaluation_task_id,
                )

            has_valid = len(valid_evidences) > 0
            if not has_valid:
                return self._save_no_valid_evidence_result(
                    db,
                    score_item,
                    max_score,
                    all_evidences,
                    max_score_issue,
                    selection_hash=selection_hash,
                    evaluation_task_id=evaluation_task_id,
                )

            selection = get_current_model_selection() or {}
            llm_source = (selection.get("sources") or {}).get("llm")
            allow_fallback = llm_source in {None, "auto", "none"}
            raw_response = llm_client.chat(
                system_prompt=self.SYSTEM_PROMPT,
                user_prompt=self._build_user_prompt(score_item, valid_evidences, has_valid=has_valid),
                temperature=0.1,
                json_mode=True,
                allow_fallback=allow_fallback,
            )
            diagnostics["llm_request_sent"] = True
            diagnostics["llm_raw_response_full"] = raw_response
            diagnostics["llm_response"] = self._preview_raw_response(raw_response)

            parsed, json_parse_error = self._parse_ai_response(raw_response)
            if parsed is not None:
                lower, upper = self._resolve_score_bounds(score_item, max_score)
                try:
                    suggested_score = validate_prediction(parsed, lower, upper, self._allowed_scores(score_item))
                except ValueError as error:
                    parsed, json_parse_error = None, str(error)
            if parsed is None:
                diagnostics["json_parse_error"] = json_parse_error
                diagnostics["error"] = json_parse_error or "内网大模型返回非JSON，无法解析AI建议分"
                return self._save_fallback_result(
                    db,
                    score_item,
                    all_evidences,
                    raw_response,
                    diagnostics,
                    fallback_status=self.STATUS_PARSE_FAILED,
                    score_reason="AI模型返回格式异常，系统未能解析建议分。请人工复核。",
                    evidence_summary="已检索到相关证据，但AI评分结果解析失败。",
                    risk_warning="AI评分格式异常，需人工复核。",
                    selection_hash=selection_hash,
                    evaluation_task_id=evaluation_task_id,
                    replace_existing=False,
                )

            risk_warning = str(parsed.get("risk_warning") or "")
            if max_score_issue:
                risk_warning = f"{max_score_issue} {risk_warning}".strip()

            result = AIScoreResult(
                project_id=score_item.project_id,
                evaluation_task_id=evaluation_task_id or score_item.evaluation_task_id,
                selection_hash=selection_hash or score_item.selection_hash,
                score_item_id=score_item.id,
                category=score_item.category,
                item_name=score_item.item_name,
                max_score=max_score,
                suggested_score=suggested_score,
                score_reason=str(parsed.get("score_reason") or ""),
                evidence_summary=str(parsed.get("evidence_summary") or ""),
                risk_warning=risk_warning,
                evidence_ids=json.dumps([item.id for item in all_evidences], ensure_ascii=False),
                raw_ai_response=raw_response,
                review_status="pending",
                score_status=self.STATUS_SUCCESS,
                need_manual_review=bool(parsed.get("need_manual_review")) or bool(max_score_issue),
            )
            db.add(result)
            db.commit()
            db.refresh(result)
            return result, None
        except Exception as exc:
            diagnostics["error"] = str(exc)
            diagnostics["traceback_summary"] = traceback.format_exc()[-2000:]
            all_evidences = self._get_all_evidences(db, score_item.id)
            raw_response = diagnostics.get("llm_raw_response_full") or ""
            return self._save_fallback_result(
                db,
                score_item,
                all_evidences,
                raw_response,
                diagnostics,
                fallback_status=self.STATUS_MODEL_FAILED,
                score_reason="AI模型调用异常，系统未能生成建议分。请人工复核。",
                evidence_summary="已检索到候选证据，但模型调用失败。",
                risk_warning="AI模型调用异常，需人工复核。",
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
                replace_existing=False,
            )

    def _save_no_evidence_result(
        self,
        db: Session,
        score_item: ScoreItem,
        max_score: Decimal,
        max_score_issue: str | None,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> tuple[AIScoreResult, None]:
        risk_warning = "未检索到任何投标证据候选，未找到明确证据，请人工复核。"
        if max_score_issue:
            risk_warning = f"{max_score_issue} {risk_warning}".strip()
        result = AIScoreResult(
            project_id=score_item.project_id,
            evaluation_task_id=evaluation_task_id or score_item.evaluation_task_id,
            selection_hash=selection_hash or score_item.selection_hash,
            score_item_id=score_item.id,
            category=score_item.category,
            item_name=score_item.item_name,
            max_score=max_score,
            suggested_score=Decimal("0"),
            score_reason="未检索到任何投标证据候选，无法确认投标文件满足该评分项要求。",
            evidence_summary="无证据。",
            risk_warning=risk_warning,
            evidence_ids="[]",
            raw_ai_response=None,
            score_status=self.STATUS_SUCCESS_NO_EVIDENCE,
            need_manual_review=True,
            review_status="pending",
        )
        db.add(result)
        db.commit()
        db.refresh(result)
        return result, None

    def _save_no_valid_evidence_result(
        self,
        db: Session,
        score_item: ScoreItem,
        max_score: Decimal,
        evidences: list[EvidenceCandidate],
        max_score_issue: str | None,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> tuple[AIScoreResult, None]:
        risk_warning = "未找到明确证明材料，请人工复核。"
        if max_score_issue:
            risk_warning = f"{max_score_issue} {risk_warning}".strip()
        result = AIScoreResult(
            project_id=score_item.project_id,
            evaluation_task_id=evaluation_task_id or score_item.evaluation_task_id,
            selection_hash=selection_hash or score_item.selection_hash,
            score_item_id=score_item.id,
            category=score_item.category,
            item_name=score_item.item_name,
            max_score=max_score,
            suggested_score=Decimal("0"),
            score_reason="未检索到明确有效证据，系统无法确认投标文件满足该评分项要求，建议不得分或需人工复核。",
            evidence_summary="系统检索到若干低相关候选证据，但无 strong/medium 有效证据。",
            risk_warning=risk_warning,
            evidence_ids=json.dumps([item.id for item in evidences], ensure_ascii=False),
            raw_ai_response=None,
            review_status="pending",
            score_status=self.STATUS_SUCCESS_NO_EVIDENCE,
            need_manual_review=True,
        )
        db.add(result)
        db.commit()
        db.refresh(result)
        return result, None

    def _save_fallback_result(
        self,
        db: Session,
        score_item: ScoreItem,
        evidences: list[EvidenceCandidate],
        raw_response: str,
        diagnostics: dict,
        *,
        fallback_status: str,
        score_reason: str,
        evidence_summary: str,
        risk_warning: str,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
        replace_existing: bool = False,
    ) -> tuple[AIScoreResult, None]:
        if replace_existing:
            delete_query = db.query(AIScoreResult).filter(AIScoreResult.score_item_id == score_item.id)
            if selection_hash:
                delete_query = delete_query.filter(AIScoreResult.selection_hash == selection_hash)
            delete_query.delete(synchronize_session=False)
            db.commit()

        max_score_raw = diagnostics.get("max_score")
        try:
            max_score = Decimal(str(max_score_raw)) if max_score_raw not in (None, "") else Decimal("0")
        except (InvalidOperation, ValueError, TypeError):
            max_score = Decimal("0")

        error_message = diagnostics.get("error") or "AI评分失败"
        detail_payload = {
            "score_item_id": diagnostics.get("score_item_id", score_item.id),
            "item_name": diagnostics.get("item_name", score_item.item_name),
            "max_score": max_score_raw,
            "score_rule": diagnostics.get("score_rule", (score_item.score_rule or "")[:500]),
            "evidence_count": diagnostics.get("evidence_count", len(evidences)),
            "valid_evidence_count": diagnostics.get("valid_evidence_count", 0),
            "llm_request_sent": bool(diagnostics.get("llm_request_sent")),
            "llm_response": diagnostics.get("llm_response"),
            "json_parse_error": diagnostics.get("json_parse_error"),
            "error": error_message,
            "traceback_summary": diagnostics.get("traceback_summary"),
            "llm_raw_response_preview": self._preview_error_raw_response(raw_response),
            "score_status": fallback_status,
        }

        result = AIScoreResult(
            project_id=score_item.project_id,
            evaluation_task_id=evaluation_task_id or score_item.evaluation_task_id,
            selection_hash=selection_hash or score_item.selection_hash,
            score_item_id=score_item.id,
            category=score_item.category,
            item_name=score_item.item_name,
            max_score=max_score,
            suggested_score=Decimal("0"),
            score_reason=score_reason,
            evidence_summary=evidence_summary,
            risk_warning=risk_warning,
            evidence_ids=json.dumps([item.id for item in evidences], ensure_ascii=False),
            raw_ai_response=self._preview_error_raw_response(raw_response) or None,
            error_detail_json=json.dumps(detail_payload, ensure_ascii=False),
            review_status="pending",
            score_status=fallback_status,
            need_manual_review=True,
        )
        db.add(result)
        db.commit()
        db.refresh(result)
        return result, None

    def confirm_result(
        self,
        db: Session,
        result_id: int,
        final_score: Decimal | None,
        review_status: str,
        reviewer_comment: str | None,
    ) -> AIScoreResult:
        result = db.query(AIScoreResult).filter(AIScoreResult.id == result_id).first()
        if not result:
            raise ValueError("AI评分结果不存在")
        if review_status not in {"pending", "confirmed", "adjusted"}:
            raise ValueError("review_status 只能是 pending / confirmed / adjusted")

        if final_score is None and review_status in {"adjusted", "confirmed"}:
            raise ValueError("请提供有效的人工确认分")
        if final_score is not None:
            upper = self._to_decimal(result.max_score)
            lower, upper = self._bounds_from_text(result.score_reason, upper)
            item = db.query(ScoreItem).filter(ScoreItem.id == result.score_item_id).first()
            if item is not None:
                lower, upper = self._resolve_score_bounds(item, upper)
            result.final_score = self._normalize_score(
                final_score, upper, lower, self._allowed_scores(item) if item is not None else None
            )
        else:
            result.final_score = None
        result.review_status = review_status
        result.reviewer_comment = reviewer_comment
        db.commit()
        db.refresh(result)
        return result

    def _inspect_max_score(self, score_item: ScoreItem) -> tuple[Decimal | None, str | None]:
        raw = score_item.max_score
        if raw is None:
            return None, "max_score 为空（None），无法计算建议分，请检查评分项提取结果"
        if isinstance(raw, str) and not raw.strip():
            return None, "max_score 为空字符串，无法计算建议分，请检查评分项提取结果"
        try:
            dec = Decimal(str(raw))
        except (InvalidOperation, ValueError, TypeError):
            return None, f"max_score 类型错误（{type(raw).__name__}={raw!r}），无法转换为数值"
        if dec < 0:
            return None, f"max_score 为负数（{dec}），最高分应为区间上界"
        lower, _ = self._resolve_score_bounds(score_item, dec)
        if dec == 0 and lower < 0:
            return dec, None
        if dec == 0:
            return dec, "max_score 为 0，该评分项满分疑似未正确提取，评分结果仅供参考"
        return dec, None

    def _resolve_score_bounds(self, score_item: ScoreItem, max_score: Decimal) -> tuple[Decimal, Decimal]:
        haystack = "\n".join(
            part for part in (score_item.ai_reason, score_item.score_rule, score_item.item_name, score_item.source_text) if part
        )
        return self._bounds_from_text(haystack, max_score)

    def _bounds_from_text(self, text: str | None, max_score: Decimal) -> tuple[Decimal, Decimal]:
        marked = re.search(r"score_min=(-?\d+(?:\.\d+)?);score_max=(-?\d+(?:\.\d+)?)", text or "")
        if marked:
            return self._to_decimal(marked.group(1)), self._to_decimal(marked.group(2))
        from app.services.excel_score_hierarchy import parse_score_bounds

        bounds = parse_score_bounds(text)
        if bounds is None:
            return Decimal("0"), max_score
        return bounds[0], bounds[1]

    def _format_max_score_raw(self, value) -> str | None:
        if value is None:
            return None
        return str(value)

    def _preview_raw_response(self, raw_response: str | None) -> str:
        text = raw_response or ""
        return text[:RAW_RESPONSE_PREVIEW_LEN]

    def _preview_error_raw_response(self, raw_response: str | None) -> str:
        text = raw_response or ""
        return text[:RAW_RESPONSE_ERROR_SAVE_LEN]

    def _has_project_evidence(
        self,
        db: Session,
        project_id: int,
        *,
        selection_hash: str | None = None,
    ) -> bool:
        query = db.query(EvidenceCandidate).filter(EvidenceCandidate.project_id == project_id)
        if selection_hash:
            query = query.filter(EvidenceCandidate.selection_hash == selection_hash)
        return query.first() is not None

    def _get_all_evidences(self, db: Session, score_item_id: int) -> list[EvidenceCandidate]:
        candidates = db.query(EvidenceCandidate).filter(EvidenceCandidate.score_item_id == score_item_id).all()
        candidates.sort(key=self._candidate_score, reverse=True)
        return candidates

    def _candidate_score(self, candidate: EvidenceCandidate) -> Decimal:
        if candidate.rerank_score is not None:
            return self._to_decimal(candidate.rerank_score)
        return self._to_decimal(candidate.match_score)

    def _build_user_prompt(
        self,
        score_item: ScoreItem,
        evidences: list[EvidenceCandidate],
        *,
        has_valid: bool,
    ) -> str:
        if not has_valid:
            return f"""请根据以下评分项给出AI建议分。

【评分项】
所属文件方面：{score_item.category}
上级分类：{self._parent_path_text(score_item)}
评审内容：{score_item.score_rule or score_item.item_name}
最低分：{self._resolve_score_bounds(score_item, score_item.max_score)[0]}
最高分：{score_item.max_score}
允许分值：{self._allowed_score_text(score_item)}
证明材料要求：{score_item.evidence_required or ""}

【投标文件证据】
未找到明确相关证据（系统精排后 top1 分数低于 {MEDIUM_THRESHOLD}，或仅有低相关片段）。

【要求】
1. 未找到明确相关证据，请谨慎评分，并标记人工复核。
2. suggested_score 必须是允许分值之一；没有明确档位时也必须落在最低分和最高分之间，允许负分。
3. 证据不足时不要擅自套用最低分或自行增加0分档，应标记人工复核。
4. 必须在 score_reason 和 risk_warning 中说明“未检索到明确相关证据，请人工复核”。
5. 不要仅凭相似关键词臆测给高分。
6. 只输出合法 JSON，不要输出解释，不要输出 markdown 代码块。

输出 JSON：
{{
  "suggested_score": 0,
  "score_reason": "未检索到明确相关证据，无法确认投标文件满足该评分项要求。",
  "evidence_summary": "无有效证据。",
  "risk_warning": "未检索到明确相关证据，请人工复核。",
  "need_manual_review": true
}}"""

        evidence_blocks = []
        for index, evidence in enumerate(evidences, start=1):
            page_text = self._format_pages(evidence.page_start, evidence.page_end)
            content = (evidence.evidence_text or "").strip()
            level = evidence.confidence_level or "medium"
            level_label = CONFIDENCE_LABELS.get(level, level)
            rerank_score = str(evidence.rerank_score) if evidence.rerank_score is not None else "-"
            vector_score = str(evidence.vector_score) if evidence.vector_score is not None else "-"
            evidence_blocks.append(
                "\n".join(
                    [
                        f"证据{index}（{level_label}，rerank_score={rerank_score}，vector_score={vector_score}）：",
                        f"证据ID：{evidence.id}",
                        f"标题路径：{evidence.chunk_title_path or '-'}",
                        f"页码：{page_text}",
                        f"内容：{content[:3000] if content else '未返回证据正文'}",
                    ]
                )
            )

        return f"""请根据以下评分项和投标文件证据，给出AI建议分。

【评分项】
所属文件方面：{score_item.category}
上级分类：{self._parent_path_text(score_item)}
评审内容：{score_item.score_rule or score_item.item_name}
最低分：{self._resolve_score_bounds(score_item, score_item.max_score)[0]}
最高分：{score_item.max_score}
允许分值：{self._allowed_score_text(score_item)}
证明材料要求：{score_item.evidence_required or ""}

【投标文件候选证据】
以下为系统检索到的相关证据（含置信等级与精排分数），请判断是否真正满足得分条件：
{chr(10).join(evidence_blocks)}

【要求】
1. 必须依据上面的完整评审内容评分，不能只依据分类名称或最高分。
2. suggested_score 必须取允许分值中的一档；未给出档位时必须落在最低分和最高分之间。最高分可以为 0，建议分可以为负数。
3. 原文列出的业绩数量、级差或扣分步长必须遵守，不能给出区间内但不被允许的中间分。
4. 证据不能核实关键条件时，标记人工复核，不要编造业绩、证书或指标，也不要擅自选定一个档位。
5. 强相关证据可作为主要依据；疑似相关证据需谨慎采信。
6. 必须说明给分理由并引用证据ID和内容摘要；仅当证据提供可靠页码时引用页码，未提供时不得编造。
7. 必须给出风险提示。
8. 只输出合法 JSON，不要输出解释文字，不要输出 Markdown。

输出 JSON：
{{
  "suggested_score": 8,
  "score_reason": "投标文件提供了2个类似项目业绩，满足部分评分要求。",
  "evidence_summary": "证据ID所对应的材料提供XX项目合同及验收内容；如无可靠页码则不标注页码。",
  "risk_warning": "需人工核验合同真实性及时间是否满足近三年要求。",
  "need_manual_review": false
}}"""

    def _parse_ai_response(self, raw_response: str) -> tuple[dict | None, str | None]:
        text = (raw_response or "").strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        try:
            return json.loads(text), None
        except json.JSONDecodeError as first_error:
            first_brace = text.find("{")
            last_brace = text.rfind("}")
            snippet = text[first_brace:last_brace + 1] if first_brace >= 0 and last_brace > first_brace else ""
            if snippet:
                try:
                    return json.loads(snippet), None
                except json.JSONDecodeError as second_error:
                    preview = self._preview_raw_response(text)
                    return None, (
                        f"内网大模型返回非JSON，JSON解析失败：{second_error}。"
                        f"原始返回前{RAW_RESPONSE_PREVIEW_LEN}字：{preview}"
                    )
            preview = self._preview_raw_response(text)
            return None, (
                f"内网大模型返回非JSON，JSON解析失败：{first_error}。"
                f"原始返回前{RAW_RESPONSE_PREVIEW_LEN}字：{preview}"
            )

    def _parent_path_text(self, score_item: ScoreItem) -> str:
        matched = re.search(r"parent_path=([^;]*)", score_item.ai_reason or "")
        return matched.group(1) if matched and matched.group(1) else score_item.category

    def _allowed_scores(self, score_item: ScoreItem) -> list[Decimal] | None:
        text = "\n".join(part for part in (score_item.ai_reason, score_item.score_rule) if part)
        marked = re.search(r"allowed_scores=([0-9.,\-]+)", text)
        if marked and marked.group(1) not in {"", "None"}:
            return [self._to_decimal(part) for part in marked.group(1).split(",") if part]
        step_match = re.search(r"score_step=(-?\d+(?:\.\d+)?)", text)
        lower, upper = self._resolve_score_bounds(score_item, self._to_decimal(score_item.max_score))
        if step_match and step_match.group(1) not in {"", "None"}:
            step = self._to_decimal(step_match.group(1))
            if step > 0:
                values = []
                current = lower
                while current <= upper + step / Decimal("100"):
                    values.append(current)
                    current += step
                return values
        return None

    def _allowed_score_text(self, score_item: ScoreItem) -> str:
        allowed = self._allowed_scores(score_item)
        if not allowed:
            lower, upper = self._resolve_score_bounds(score_item, self._to_decimal(score_item.max_score))
            return f"{lower}到{upper}之间"
        return "、".join(format(item.normalize(), "f") for item in allowed)

    def _normalize_score(
        self,
        value,
        max_score: Decimal,
        min_score: Decimal | None = None,
        allowed: list[Decimal] | None = None,
    ) -> Decimal:
        from app.services.excel_score_hierarchy import snap_score

        lower = Decimal("0") if min_score is None else self._to_decimal(min_score)
        return snap_score(self._to_decimal(value), lower=lower, upper=max_score, allowed=allowed)

    def _to_decimal(self, value) -> Decimal:
        try:
            return Decimal(str(value or 0))
        except (InvalidOperation, ValueError):
            return Decimal("0")

    def _format_pages(self, page_start: int | None, page_end: int | None) -> str:
        if not page_start and not page_end:
            return "未提供可靠页码"
        return f"{page_start or '-'}-{page_end or '-'}"


ai_scoring_service = AIScoringService()
