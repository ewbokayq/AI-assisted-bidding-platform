"""Structured AI evaluation report: deterministic stats + LLM narrative, frozen per history run."""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.services.score_policy import NO_EVIDENCE_ZERO, classify
from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.history_improvement_suggestion import HistoryImprovementSuggestion
from app.models.project import Project
from app.services.evaluation_history_service import evaluation_history_service
from app.services.llm_client import llm_client
from app.services.model_runtime import resolve_llm_model_id_from_selection, use_llm_model

logger = logging.getLogger(__name__)

REPORT_SCHEMA_VERSION = "ai-report-v2"
MAJOR_ISSUE_LIMIT = 12
_GENERATION_LOCKS: dict[int, threading.Lock] = {}
_GENERATION_LOCKS_GUARD = threading.Lock()

SYSTEM_PROMPT = """你是公司内部投标文件完善顾问。根据给定的确定性评分统计与补强建议，生成结构化中文评标分析。
硬性规则：
1. 不得修改输入中的任何分数、满分、失分、得分率。
2. 不得编造不存在的评分项或补强建议。
3. 不得输出中标概率、正式通过、必然中标等无依据结论。
4. 不得输出证据原文、页码、切片ID、Reranker、向量检索等技术字段。
5. 未计分项仅提示复核，不能推算得分或失分。未检索到证据的零分项须提示复查原文，不能断言材料缺失。
6. 只输出一个 JSON 对象，不要 Markdown。
"""


def _dec(value) -> Decimal:
    try:
        if value is None or value == "":
            return Decimal("0")
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _f2(value: Decimal | float | int | None) -> float:
    return float(_dec(value).quantize(Decimal("0.01")))


def _lock_for(history_run_id: int) -> threading.Lock:
    with _GENERATION_LOCKS_GUARD:
        lock = _GENERATION_LOCKS.get(history_run_id)
        if lock is None:
            lock = threading.Lock()
            _GENERATION_LOCKS[history_run_id] = lock
        return lock


class EvaluationReportService:
    def get_report(self, db: Session, project_id: int, history_run_id: int) -> dict[str, Any]:
        run = self._get_run(db, project_id, history_run_id)
        snapshot = evaluation_history_service.serialize_results(run, db)
        if snapshot.get("status") == "missing":
            return {
                "status": "missing_scores",
                "message": snapshot.get("message") or "缺少评分结果快照",
                "history_run_id": history_run_id,
                "report": None,
            }
        report = self._read_saved_report(run, db)
        if report and report.get("schema_version") != REPORT_SCHEMA_VERSION:
            report = None
        if report and report.get("status") == "completed":
            return {"status": "completed", "history_run_id": history_run_id, "report": report}
        if report and report.get("status") == "generating":
            return {"status": "generating", "history_run_id": history_run_id, "report": report}
        if report and report.get("status") == "failed":
            return {"status": "failed", "history_run_id": history_run_id, "report": report}

        # Always expose deterministic layer even before narrative is ready.
        deterministic = self.build_deterministic_report(db, run, snapshot)
        pending = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "status": "pending",
            "message": "报告分析尚未生成，可点击生成",
            "deterministic": deterministic,
            "narrative": None,
            "generated_at": None,
            "model_id": None,
        }
        return {"status": "pending", "history_run_id": history_run_id, "report": pending}

    def ensure_report(
        self,
        db: Session,
        project_id: int,
        history_run_id: int,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        run = self._get_run(db, project_id, history_run_id)
        existing = self._read_saved_report(run, db)
        if (
            not force
            and existing
            and existing.get("status") == "completed"
            and existing.get("schema_version") == REPORT_SCHEMA_VERSION
        ):
            return {"status": "completed", "history_run_id": history_run_id, "report": existing}

        lock = _lock_for(history_run_id)
        if not lock.acquire(blocking=False):
            current = self._read_saved_report(run, db) or existing
            return {
                "status": "generating",
                "history_run_id": history_run_id,
                "report": current,
                "message": "报告正在生成中",
            }
        try:
            # Re-check after acquiring lock.
            db.refresh(run)
            existing = self._read_saved_report(run, db)
            if (
                not force
                and existing
                and existing.get("status") == "completed"
                and existing.get("schema_version") == REPORT_SCHEMA_VERSION
            ):
                return {"status": "completed", "history_run_id": history_run_id, "report": existing}

            snapshot = evaluation_history_service.serialize_results(run, db)
            if snapshot.get("status") == "missing":
                raise ValueError(snapshot.get("message") or "缺少评分结果快照")

            deterministic = self.build_deterministic_report(db, run, snapshot)
            model_id = self._resolve_model_id(run)
            generating = {
                "schema_version": REPORT_SCHEMA_VERSION,
                "status": "generating",
                "message": "正在生成报告分析…",
                "deterministic": deterministic,
                "narrative": None,
                "generated_at": None,
                "model_id": model_id,
                "started_at": datetime.utcnow().isoformat() + "Z",
            }
            self._save_report(db, run, generating)

            try:
                narrative = self._generate_narrative(model_id, deterministic)
                completed = {
                    "schema_version": REPORT_SCHEMA_VERSION,
                    "status": "completed",
                    "message": "报告已生成",
                    "deterministic": deterministic,
                    "narrative": narrative,
                    "generated_at": datetime.utcnow().isoformat() + "Z",
                    "model_id": model_id,
                    "source_fingerprint": {
                        "score_result_count": deterministic["score_summary"]["scored_item_count"],
                        "improvement_count": len(deterministic.get("improvement_priorities") or []),
                    },
                }
                self._save_report(db, run, completed)
                return {"status": "completed", "history_run_id": history_run_id, "report": completed}
            except Exception as exc:
                logger.exception("报告生成失败 history_run_id=%s", history_run_id)
                failed = {
                    "schema_version": REPORT_SCHEMA_VERSION,
                    "status": "failed",
                    "message": f"报告生成失败：{exc}",
                    "deterministic": deterministic,
                    "narrative": None,
                    "generated_at": None,
                    "model_id": model_id,
                    "error": str(exc),
                }
                self._save_report(db, run, failed)
                return {"status": "failed", "history_run_id": history_run_id, "report": failed}
        finally:
            lock.release()

    def build_deterministic_report(
        self,
        db: Session,
        run: EvaluationHistoryRun,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        snapshot = snapshot or evaluation_history_service.serialize_results(run, db)
        project = db.query(Project).filter(Project.id == run.project_id).first()
        score_results = list(snapshot.get("score_results") or [])
        score_tree = list(snapshot.get("score_tree") or [])
        models = snapshot.get("models") or evaluation_history_service._model_labels(
            evaluation_history_service._load_json(run.model_selection_json, {})
        )

        leaves = self._collect_leaf_rows(score_tree, score_results)
        scored = [row for row in leaves if row["score_status"] == "scored"]
        failed = [row for row in leaves if row["score_status"] == "failed"]
        pending = [row for row in leaves if row["score_status"] == "pending"]

        ai_total = sum((row["ai_score"] for row in scored), Decimal("0"))
        max_total = sum((row["max_score"] for row in scored), Decimal("0"))
        # Full possible from all leaf max when available; prefer scored+pending max for integrity note.
        all_max = sum((row["max_score"] for row in leaves if row["max_score"] > 0), Decimal("0"))
        score_rate = float((ai_total / max_total * Decimal("100")).quantize(Decimal("0.01"))) if max_total > 0 else None

        dimensions = self._build_dimensions(score_tree, leaves)
        dim_ai = sum((d["ai_score"] for d in dimensions), Decimal("0"))
        totals_consistent = abs(dim_ai - ai_total) <= Decimal("0.05") if dimensions else True

        major_issues = self._build_major_issues(scored)
        improvements = self._build_improvements(db, run.id, leaves)
        no_evidence_count = sum(row["no_evidence_zero"] for row in scored)

        integrity = {
            "leaf_item_count": len(leaves),
            "scored_item_count": len(scored),
            "failed_item_count": len(failed),
            "pending_item_count": len(pending),
            "is_complete": len(failed) == 0 and len(pending) == 0 and len(scored) > 0,
            "dimension_total_matches_ai_total": totals_consistent,
            "notes": [],
        }
        if not integrity["is_complete"]:
            integrity["notes"].append("部分评分项尚未完成或失败，总分仅统计已成功评分项。")
        if no_evidence_count:
            integrity["notes"].append(f"有 {no_evidence_count} 项未检索到有效证据，已按约定计 0 分，请复查投标原文。")
        if dimensions and not totals_consistent:
            integrity["notes"].append("各维度得分加总与总分存在差异，请核对评分树结构。")

        return {
            "report_metadata": {
                "project_id": run.project_id,
                "project_name": project.project_name if project else f"项目{run.project_id}",
                "history_run_id": run.id,
                "display_no": run.display_no,
                "run_instance_id": run.run_instance_id,
                "tender_filenames": evaluation_history_service._load_json(run.tender_filenames_json, [])
                or snapshot.get("tender_filenames")
                or [],
                "bid_filenames": evaluation_history_service._load_json(run.bid_filenames_json, [])
                or snapshot.get("bid_filenames")
                or [],
                "models": models,
                "evaluation_started_at": run.started_at.isoformat() if run.started_at else None,
                "evaluation_finished_at": run.finished_at.isoformat() if run.finished_at else None,
                "disclaimer": "本报告为公司内部模拟 AI 辅助评审结果，仅供完善投标文件参考，不代表招标方正式评标结论。",
            },
            "score_summary": {
                "ai_total": _f2(ai_total),
                "max_total": _f2(max_total),
                "all_leaf_max_total": _f2(all_max),
                "score_rate": score_rate,
                "scored_item_count": len(scored),
                "no_evidence_count": no_evidence_count,
                "failed_item_count": len(failed),
                "pending_item_count": len(pending),
                "loss_item_count": len([r for r in scored if r["loss"] > Decimal("0.009")]),
                "focus_improvement_count": len([r for r in improvements if r.get("priority") == "高"]),
            },
            "dimensions": [
                {
                    **dim,
                    "ai_score": _f2(dim["ai_score"]),
                    "max_score": _f2(dim["max_score"]),
                    "loss": _f2(dim["loss"]),
                    "score_rate": dim["score_rate"],
                }
                for dim in dimensions
            ],
            "major_issues": major_issues,
            "improvement_priorities": improvements,
            "score_items": [
                {
                    **row,
                    "ai_score": _f2(row["ai_score"]) if row["ai_score"] is not None else None,
                    "max_score": _f2(row["max_score"]),
                    "loss": _f2(row["loss"]) if row["loss"] is not None else None,
                    "manual_score": _f2(row["manual_score"]) if row.get("manual_score") is not None else None,
                }
                for row in leaves
            ],
            "integrity": integrity,
        }

    def _collect_leaf_rows(self, score_tree: list[dict], score_results: list[dict]) -> list[dict]:
        by_id = {
            int(item.get("score_item_id") or 0): item
            for item in score_results
            if int(item.get("score_item_id") or 0)
        }
        rows: list[dict] = []
        seen: set[int] = set()

        def walk(nodes: list[dict], dimension: str):
            for node in nodes or []:
                title = (node.get("title") or node.get("item_name") or node.get("category") or "").strip()
                children = node.get("children") or []
                if children:
                    walk(children, dimension or title or "未分类")
                    continue
                embedded = node.get("ai_score_result") or {}
                score_item_id = int(node.get("score_item_id") or embedded.get("score_item_id") or 0)
                if score_item_id and score_item_id in seen:
                    continue
                if not score_item_id and (not embedded or node.get("node_type") == "category"):
                    continue
                if score_item_id:
                    seen.add(score_item_id)
                result = embedded if "suggested_score" in embedded else by_id.get(score_item_id, embedded)
                max_score = _dec(result.get("max_score", node.get("max_score")))
                score_status, ai_score = classify(result)
                loss = max(Decimal("0"), max_score - ai_score) if ai_score is not None else None
                manual = result.get("final_score")
                reviewed = (result.get("review_status") or "") in {"adjusted", "confirmed"}
                rows.append(
                    {
                        "score_item_id": score_item_id,
                        "dimension": dimension or title or "未分类",
                        "item_name": (result.get("item_name") or title or "未命名评分项").strip(),
                        "category": (result.get("category") or dimension or "").strip(),
                        "rule_brief": self._brief_text(
                            result.get("source_text") or node.get("score_rule") or node.get("source_text")
                            or node.get("rule_text") or ""
                        ),
                        "max_score": max_score,
                        "ai_score": ai_score,
                        "loss": loss,
                        "score_reason": self._sanitize_reason(result.get("score_reason") or ""),
                        "score_status": score_status,
                        "no_evidence_zero": result.get("score_status") == NO_EVIDENCE_ZERO and ai_score == 0,
                        "manual_score": _dec(manual) if manual is not None else None,
                        "is_manual_scored": bool(result.get("is_manual_scored") or (reviewed and manual is not None)),
                        "needs_improvement": bool(loss and loss > Decimal("0.009")),
                    }
                )

        for top in score_tree or []:
            top_title = (top.get("title") or top.get("item_name") or top.get("category") or "未分类").strip()
            children = top.get("children") or []
            if children:
                walk(children, top_title)
            else:
                walk([top], top_title)

        # A partially materialized tree must not hide scores or their suggestions.
        for result in score_results:
            if int(result.get("score_item_id") or 0) not in seen:
                dimension = result.get("category") or result.get("aspect_name") or "未分类"
                walk([{"ai_score_result": result}], dimension.strip())
        return rows

    def _build_dimensions(self, score_tree: list[dict], leaves: list[dict]) -> list[dict]:
        grouped: dict[str, list[dict]] = {}
        for row in leaves:
            if row["score_status"] != "scored":
                continue
            grouped.setdefault(row["dimension"] or "未分类", []).append(row)
        dimensions = []
        for name, items in grouped.items():
            ai_score = sum((i["ai_score"] for i in items), Decimal("0"))
            max_score = sum((i["max_score"] for i in items), Decimal("0"))
            loss = max(Decimal("0"), max_score - ai_score)
            rate = float((ai_score / max_score * Decimal("100")).quantize(Decimal("0.01"))) if max_score > 0 else None
            dimensions.append(
                {
                    "name": name,
                    "ai_score": ai_score,
                    "max_score": max_score,
                    "loss": loss,
                    "score_rate": rate,
                    "item_count": len(items),
                    "analysis": "",
                }
            )
        dimensions.sort(key=lambda d: (-float(d["loss"]), d["name"]))
        return dimensions

    def _build_major_issues(self, scored: list[dict]) -> list[dict]:
        issues = [row for row in scored if row["loss"] and row["loss"] > Decimal("0.009")]
        issues.sort(key=lambda r: (-float(r["loss"]), -float(r["max_score"]), r["item_name"]))
        output = []
        for idx, row in enumerate(issues[:MAJOR_ISSUE_LIMIT], start=1):
            reason = row["score_reason"] or "信息不足，暂无法概括明确失分原因。"
            output.append(
                {
                    "index": idx,
                    "dimension": row["dimension"],
                    "item_name": row["item_name"],
                    "score_item_id": row["score_item_id"],
                    "max_score": _f2(row["max_score"]),
                    "ai_score": _f2(row["ai_score"]),
                    "loss": _f2(row["loss"]),
                    "main_reason": reason,
                    "attention": "建议对照招标评分要求复核投标响应完整性与针对性。" if row["loss"] >= Decimal("1") else "",
                }
            )
        return output

    def _build_improvements(
        self, db: Session, history_run_id: int, items: list[dict]
    ) -> list[dict]:
        """Show one suggestion per scoring item, independently of whether it has a score."""
        rows = (
            db.query(HistoryImprovementSuggestion)
            .filter(HistoryImprovementSuggestion.history_run_id == history_run_id)
            .all()
        )
        by_item = {int(r.score_item_id): r for r in rows}

        def text(values):
            if isinstance(values, list):
                return "；".join(str(v).strip() for v in values if v)
            return str(values or "").strip()

        improvements = []
        for item in items:
            score_item_id = item["score_item_id"]
            loss = _dec(item["loss"]) if item.get("loss") is not None else None
            if loss is None:
                priority = "待复核"
            else:
                priority = "高" if loss >= 3 else ("中" if loss >= 1 else "低")
            row = by_item.get(score_item_id)
            status = row.status if row else "missing"
            payload = evaluation_history_service._load_json(row.suggestion_json, {}) if row else {}
            if not isinstance(payload, dict):
                payload = {}
            source = payload.get("generation_source") or ("llm" if payload else None)
            # V2 uses action_items. Older saved analyses use actions or measures.
            problem = text(
                payload.get("shortcomings") or payload.get("possible_score_loss_reasons")
                or payload.get("problem_summary") or payload.get("current_gap")
                or payload.get("gap") or payload.get("issue") or item.get("score_reason")
            )
            actions = text(
                payload.get("action_items") or payload.get("actions") or payload.get("measures")
                or payload.get("suggestions") or payload.get("suggestion")
                or payload.get("required_materials") or payload.get("verification_notes")
            )
            if item.get("no_evidence_zero"):
                problem = "未检索到有效证据，按约定计 0 分，请复查投标原文。"
            elif loss is None:
                problem = "该项尚未计分，请复核评分依据。" + problem
            elif not problem:
                problem = "请核实失分原因。" if loss else "本项未失分，请保留证明材料。"

            if not actions:
                focus = item.get("rule_brief") or item["item_name"]
                actions = f"请按「{focus}」核对响应内容，标明证明材料位置，缺漏时补充真实材料。"
                source = "rule_fallback"
            if source == "rule_fallback":
                label = {"failed": "规则建议，待重试", "generating": "规则建议，生成中"}.get(status, "规则建议")
            elif status == "completed":
                label = "模型已生成"
            elif status == "failed":
                label = "沿用上次建议，待重试"
            else:
                label = "生成中" if status == "generating" else "待生成"

            improvements.append({
                "priority": priority,
                "dimension": item["dimension"],
                "item_name": item["item_name"],
                "score_item_id": score_item_id,
                "loss": _f2(loss) if loss is not None else None,
                "problem": problem,
                "actions": actions,
                "generation_source": source,
                "suggestion_status": status,
                "suggestion_status_label": label,
            })
        order = {"高": 0, "待复核": 1, "中": 2, "低": 3}
        improvements.sort(key=lambda item: (order[item["priority"]], -(item["loss"] or 0)))
        return improvements

    def _generate_narrative(self, model_id: str, deterministic: dict[str, Any]) -> dict[str, Any]:
        if not model_id:
            raise ValueError("本次评标未绑定大语言模型，无法生成报告分析")
        compact = {
            "score_summary": deterministic["score_summary"],
            "dimensions": [
                {"name": d["name"], "ai_score": d["ai_score"], "max_score": d["max_score"], "loss": d["loss"]}
                for d in deterministic.get("dimensions") or []
            ],
            "major_issues": [
                {
                    "item_name": i["item_name"],
                    "dimension": i["dimension"],
                    "loss": i["loss"],
                    "main_reason": i["main_reason"],
                }
                for i in (deterministic.get("major_issues") or [])[:8]
            ],
            "improvement_priorities": [
                {
                    "priority": i["priority"],
                    "suggestion_source": i["suggestion_status_label"],
                    "item_name": i["item_name"],
                    "problem": i["problem"],
                    "actions": i["actions"],
                }
                for i in (deterministic.get("improvement_priorities") or [])[:8]
            ],
            "integrity": deterministic.get("integrity"),
        }
        user_prompt = (
            "请基于以下确定性统计生成报告文字分析，返回 JSON，字段必须包含：\n"
            "overview_summary(string),\n"
            "strengths(array of string),\n"
            "weaknesses(array of string),\n"
            "dimension_comments(array of {name, comment}),\n"
            "overall_assessment({overall_performance, key_gaps, next_focus}),\n"
            "closing_note(string)。\n"
            "要求：简练、具体、可执行；面向公司内部完善投标文件的同事；不要重复罗列全部评分项；不要编造分数。\n"
            f"输入数据：\n{json.dumps(compact, ensure_ascii=False)}"
        )
        with use_llm_model(model_id):
            raw = llm_client.chat(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=0.2,
                json_mode=True,
                model_id=model_id,
                allow_fallback=False,
            )
        payload = self._loads_json_object(raw)
        return self._normalize_narrative(payload, deterministic)

    def _normalize_narrative(self, payload: dict, deterministic: dict) -> dict:
        strengths = payload.get("strengths") if isinstance(payload.get("strengths"), list) else []
        weaknesses = payload.get("weaknesses") if isinstance(payload.get("weaknesses"), list) else []
        dim_comments = payload.get("dimension_comments") if isinstance(payload.get("dimension_comments"), list) else []
        assessment = payload.get("overall_assessment") if isinstance(payload.get("overall_assessment"), dict) else {}
        # Attach comments onto dimensions without changing scores.
        comment_map = {
            str(item.get("name") or "").strip(): str(item.get("comment") or "").strip()
            for item in dim_comments
            if isinstance(item, dict)
        }
        for dim in deterministic.get("dimensions") or []:
            dim["analysis"] = comment_map.get(dim["name"], dim.get("analysis") or "")
        return {
            "overview_summary": str(payload.get("overview_summary") or "").strip()
            or "本次为公司内部模拟 AI 辅助评审，请结合评分明细完善投标文件。",
            "strengths": [str(x).strip() for x in strengths if str(x).strip()][:6],
            "weaknesses": [str(x).strip() for x in weaknesses if str(x).strip()][:6],
            "dimension_comments": [
                {"name": str(x.get("name") or "").strip(), "comment": str(x.get("comment") or "").strip()}
                for x in dim_comments
                if isinstance(x, dict) and str(x.get("name") or "").strip()
            ],
            "overall_assessment": {
                "overall_performance": str(assessment.get("overall_performance") or "").strip(),
                "key_gaps": str(assessment.get("key_gaps") or "").strip(),
                "next_focus": str(assessment.get("next_focus") or "").strip(),
            },
            "closing_note": str(payload.get("closing_note") or "").strip()
            or deterministic["report_metadata"]["disclaimer"],
        }

    @staticmethod
    def _loads_json_object(raw: str) -> dict:
        text = (raw or "").strip()
        if not text:
            raise ValueError("模型返回为空")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                raise ValueError("模型返回不是合法 JSON")
            data = json.loads(match.group(0))
        if not isinstance(data, dict):
            raise ValueError("模型返回 JSON 根节点必须是对象")
        return data

    @staticmethod
    def _brief_text(text: str, limit: int = 120) -> str:
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        if len(cleaned) <= limit:
            return cleaned
        return cleaned[: limit - 1] + "…"

    @staticmethod
    def _sanitize_reason(text: str) -> str:
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        # Strip common evidence / tech markers if models leaked them into score_reason.
        cleaned = re.sub(r"(证据原文|切片ID|chunk_id|rerank|相似度|页码\s*[:：]?\s*\d+)", "", cleaned, flags=re.I)
        return cleaned.strip()[:300]

    def _resolve_model_id(self, run: EvaluationHistoryRun) -> str:
        selection = evaluation_history_service._load_json(run.frozen_model_selection_json, {}) or {}
        if not selection:
            selection = evaluation_history_service._load_json(run.model_selection_json, {}) or {}
        return resolve_llm_model_id_from_selection(selection) or ""

    def _get_run(self, db: Session, project_id: int, history_run_id: int) -> EvaluationHistoryRun:
        run = (
            db.query(EvaluationHistoryRun)
            .filter(EvaluationHistoryRun.id == history_run_id, EvaluationHistoryRun.project_id == project_id)
            .first()
        )
        if not run:
            raise ValueError("历史评标执行不存在或不属于当前项目")
        return run

    def _read_saved_report(self, run: EvaluationHistoryRun, db: Session) -> dict | None:
        snapshot = evaluation_history_service._load_json(run.results_snapshot_json, {})
        report = snapshot.get("ai_report") if isinstance(snapshot, dict) else None
        if not isinstance(report, dict):
            return None
        # Suggestions may have been retried since the frozen scores and narrative were saved.
        det = report.get("deterministic") or {}
        if report.get("schema_version") == REPORT_SCHEMA_VERSION and det.get("score_items"):
            det["improvement_priorities"] = self._build_improvements(db, run.id, det["score_items"])
        return report

    def _save_report(self, db: Session, run: EvaluationHistoryRun, report: dict) -> None:
        snapshot = evaluation_history_service._load_json(run.results_snapshot_json, {})
        if not isinstance(snapshot, dict):
            snapshot = {}
        snapshot = dict(snapshot)
        previous = snapshot.get("ai_report")
        if previous and previous.get("schema_version") != REPORT_SCHEMA_VERSION:
            snapshot.setdefault("previous_ai_reports", []).append(previous)
        snapshot["ai_report"] = report
        run.results_snapshot_json = json.dumps(snapshot, ensure_ascii=False)
        context = evaluation_history_service._load_json(run.context_snapshot_json, {})
        if not isinstance(context, dict):
            context = {}
        context = dict(context)
        context["ai_report_status"] = report.get("status")
        context["ai_report_generated_at"] = report.get("generated_at")
        context["ai_report_schema_version"] = report.get("schema_version")
        context["ai_report_model_id"] = report.get("model_id")
        run.context_snapshot_json = json.dumps(context, ensure_ascii=False)
        db.add(run)
        db.commit()


evaluation_report_service = EvaluationReportService()
