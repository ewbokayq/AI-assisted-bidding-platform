"""Exercise the real scoring workflow against local records and scripted model answers."""
import json
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openpyxl import Workbook
from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import AIScoreResult, EvaluationTask, EvidenceCandidate, ScoreItem
from app.schemas.ai_score_result import AIScoreResultOut
from app.services.ai_scoring_service import ai_scoring_service as scorer
from app.services.evaluation_history_service import evaluation_history_service as history
from app.services.evaluation_workflow_service import WorkflowContext, evaluation_workflow_service as workflow
from app.services.excel_score_hierarchy import score_column_bounds
from app.services.excel_structure_parser import ExcelStructureParser
from app.services.llm_client import llm_client
from app.services.model_runtime import use_model_selection
from app.services.score_policy import classify
from app.services.score_response import parse_decision

REASON = "合同列明了两项类似业绩，未附第三项的验收证明。"


def answer(score, reason=REASON, **extras):
    return json.dumps(dict(suggested_score=score, score_reason=reason, **extras), ensure_ascii=False)


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


class DecisionTests(unittest.TestCase):
    def test_extract_explicit_decisions_only(self):
        for text in [
            '```json\n' + answer(4.5) + '\n```',
            '好的。' + answer('４．５分') + '。以上供核对。',
            json.dumps({"result": {"建议分": 4.5, "评分理由": REASON}}),
            json.dumps([{"score": 4.5, "reason": REASON}]),
            '根据两项供货合同，综合判断该评分项建议得4.5分。',
            '建议给出4.5分。评分说明：' + REASON,
            '{“建议分数”： “4.5分”，“得分理由”： “合同载明两项业绩”}',
            '**建议得分**：4.5分\n**评分理由**：' + REASON,
            '<think>建议给3分</think>建议评分为4.5分，依据：' + REASON,
            '{"suggested_score":4.5,"score_reason":"合同载明两项业绩",}',
        ]:
            with self.subTest(text=text):
                self.assertEqual(parse_decision(text, 3, 5, {1})["suggested_score"], Decimal("4.5"))
        for text in [
            answer(2.9), answer(5.1), answer(4.15), answer(4.0001), answer(True), answer(None),
            answer("NaN"), answer("inf"), answer("4/5"), answer("4分左右"), answer(4, ""),
            answer(4, "符合要求"), answer(4, evidence_ids=[99]), answer(4, "证据ID：88 显示有业绩"),
            answer(4, score_reason2="说明", suggestedScore=3),
            '{"score":4,"score":3,"reason":"合同已提供两项业绩"}',
            '{"score":4,"reason":"合同已提供"}{"score":3,"reason":"合同未提供"}',
            '看第4页，有两份证明，满分5分。', '建议给3分，或者建议给4分，因合同份数不足',
            '建议得分：4.5分', '合同第4页列明资料，无明确建议分', '建议得分：4.5~5分，依据合同。',
            '建议得分为4分，或者5分，合同份数待核实。', '建议得分4分，本项满分5分。',
            '{"score":1e-99999999999999999999999,"reason":"合同已提供两项业绩"}',
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_decision(text, 3, 5, {1})
        self.assertEqual(parse_decision(answer(-1.5), -3, 0, {1})['suggested_score'], Decimal('-1.5'))

    def test_excel_max_column_is_not_a_fixed_score(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rules.xlsx"
            book = Workbook()
            book.active.append(["评分类别", "评分因素", "评分标准", "分值"])
            book.active.append(["技术", "业绩", "优秀5分，良好3分，没有0分", "5分"])
            book.active.append(["技术", "服务", "最低3分，最高5分", 5])
            book.active.append(["技术", "售后", "承诺响应时间", "3～5分"])
            book.save(path)
            rows = ExcelStructureParser().parse(path)
        self.assertEqual([(r["min_score"], r["max_score"]) for r in rows], [(0, 5), (3, 5), (3, 5)])
        self.assertEqual(rows[0]["structured_json"]["allowed_scores"], [0, 3, 5])

    def test_only_score_limits_determine_the_range(self):
        self.assertEqual(score_column_bounds("3分至5分", "服务方案"), (3, 5))
        self.assertEqual(score_column_bounds("5分", "最低3家供应商提供资质"), (0, 5))
        self.assertEqual(scorer._bounds_from_text("2022-2025年，每份合同得1分，最低分3分", Decimal(5)), (3, 5))
        self.assertEqual(scorer._bounds_from_text("优秀5分，良好3分，未提供0分", Decimal(5)), (0, 5))

    def test_snapshot_rule_id_is_not_a_score_item_id(self):
        leaf = {"id": 12, "score_item_id": 8, "title": "质保承诺"}
        nodes = [{"id": "tender-file-1", "children": [
            {"id": 8, "score_item_id": 9, "title": "其他业绩"}, leaf,
            {"id": 8, "title": "旧版记录"},
        ]}]
        self.assertEqual(history._find_tree_node(nodes, 8), leaf)


class ScoringWorkflowTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = self.enterContext(Session(engine))
        self.chat = self.enterContext(patch.object(llm_client, "chat"))
        self.progress = self.enterContext(patch.object(workflow, "_update_ai_score_progress"))
        self.model = {"selected": {"llm": "qwen3.5-27b"}, "sources": {"llm": "manual"}}
        self.enterContext(use_model_selection(self.model))
        self.context = WorkflowContext(1, [1], [2], "test", 1, self.model)
        self.db.add(EvaluationTask(id=1, project_id=1, selection_hash="test",
                                   steps_json=json.dumps([{"key": "reranker_search", "status": "success"}])))

    def seed(self, count=1, valid=1):
        for i in range(1, count + 1):
            self.db.add(ScoreItem(id=i, project_id=1, selection_hash="test", file_id=1, category="技术",
                                  item_index=i, item_name=f"业绩{i}", score_rule="提供同类业绩合同",
                                  max_score=5, ai_reason="score_min=3;score_max=5;allowed_scores=3,5;"))
            if i <= valid or (valid and i == valid + 1):
                self.db.add(EvidenceCandidate(id=i, project_id=1, selection_hash="test",
                                              score_item_id=i, bid_file_id=2, chunk_id=i,
                                              evidence_text="合同载明两项类似业绩。", is_valid_evidence=i <= valid))
        self.db.commit()

    def test_correct_instead_of_rounding_or_snapping(self):
        self.seed()
        self.chat.side_effect = [answer(6), answer(4.29), answer(4.1, evidence_ids=[1])]
        item = scorer.score_item(self.db, 1)
        self.assertEqual((item.score_status, item.suggested_score), ("success", Decimal("4.1")))
        self.assertIn("档位", item.risk_warning)
        self.assertEqual(item.score_reason, REASON)
        calls = self.chat.call_args_list
        self.assertIn("超出范围", calls[1].kwargs["user_prompt"])
        self.assertIn("一位小数", calls[2].kwargs["user_prompt"])
        self.assertTrue(all(not call.kwargs["allow_fallback"] for call in calls))

    def test_incorrect_format_missing_reason_and_timeout_recover(self):
        self.seed()
        for bad in ['不是评分结果', answer(4, None), answer('NaN'), answer(2), TimeoutError("timeout")]:
            self.chat.side_effect = [bad, "提供了两份有效合同，建议得4分。"]
            item = scorer.score_item(self.db, 1)
            self.assertEqual((item.score_status, item.suggested_score), ("success", 4))
        self.assertEqual(self.db.query(AIScoreResult).count(), 1)

    def test_27_items_including_missing_invalid_and_low_evidence(self):
        self.seed(27, 3)
        self.chat.side_effect = [answer(4), answer(4.5)] + [answer(4.55)] * 3
        result = workflow._step_ai_score(self.db, self.context)["result"]
        progress = result["ai_score_progress"]
        self.assertEqual(self.progress.call_args.args[1], progress)
        self.assertEqual([progress[k] for k in ("completed", "total", "success_count",
                          "no_evidence_count", "pending_count", "failed_count")], [27, 27, 26, 24, 1, 0])
        self.assertFalse(result.get("partial_failure"))
        rows = self.db.query(AIScoreResult).order_by(AIScoreResult.score_item_id).all()
        self.assertEqual(len(rows), 27)
        self.assertEqual(self.chat.call_count, 5)
        self.assertEqual(rows[2].score_status, "need_review")
        self.assertIsNone(AIScoreResultOut.model_validate(rows[2]).suggested_score)
        for row in rows[3:]:
            self.assertEqual((row.score_status, row.suggested_score), ("no_evidence_zero", 0))
            self.assertIn('未检索到', row.score_reason)
            self.assertEqual(AIScoreResultOut.model_validate(row).suggested_score, 0)
        self.assertEqual(classify({"score_status": "success_no_evidence", "suggested_score": 0}), ("pending", None))

    def test_all_empty_requires_completed_search(self):
        self.seed(27, 0)
        task = self.db.get(EvaluationTask, 1)
        task.steps_json = "[]"
        with self.assertRaisesRegex(ValueError, "检索尚未完成"):
            scorer.score_project(self.db, 1, selection_hash="test")
        with self.assertRaisesRegex(ValueError, "检索尚未完成"):
            scorer.score_item(self.db, 1)
        task.steps_json = json.dumps([{"key": "reranker_search", "status": "success"}])
        self.assertEqual(scorer.score_item(self.db, 1).score_status, "no_evidence_zero")
        result = workflow._step_ai_score(self.db, self.context)["result"]
        self.assertEqual(result["ai_score_progress"]["no_evidence_count"], 27)
        self.chat.assert_not_called()

    def test_failed_search_does_not_reuse_old_candidates_or_create_zeros(self):
        self.seed(2)
        self.db.get(EvaluationTask, 1).steps_json = json.dumps([{"key": "reranker_search", "status": "failed"}])
        with self.assertRaisesRegex(ValueError, "检索尚未完成"):
            workflow._step_ai_score(self.db, self.context)
        self.assertEqual(self.db.query(AIScoreResult).count(), 0)
        self.chat.assert_not_called()

    def test_unavailable_model_never_turns_into_zero(self):
        self.seed()
        self.chat.side_effect = TimeoutError("sensitive-url")
        row = scorer.score_item(self.db, 1)
        self.assertEqual(row.score_status, "need_review")
        self.assertIn("超时", row.score_reason)
        self.assertNotIn("sensitive-url", row.error_detail_json)
        self.assertIsNone(AIScoreResultOut.model_validate(row).suggested_score)
