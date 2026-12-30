"""Exercise all-rule improvement batches without live models or production data."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models import EvaluationHistoryRun, EvaluationTask, Project, ScoreItem, UploadedFile
from app.models.history_improvement_suggestion import HistoryImprovementSuggestion
from app.services import improvement_suggestion_service as module
from app.services.evaluation_workflow_service import WorkflowContext, evaluation_workflow_service as workflow


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


MODEL = "qwen3.5-27b"


class ImprovementCoverageTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        engine = create_engine(f"sqlite:///{root / 'review.sqlite'}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)
        self.enterContext(patch.object(module, "SessionLocal", session))
        self.service = module.ImprovementSuggestionService()
        self.db = self.enterContext(session())
        self.chat = self.enterContext(patch.object(module.llm_client, "chat"))
        self.chat.return_value = json.dumps({
            "improvement_status": "insufficient_evidence",
            "action_items": ["核对响应承诺书，未提供的请按实际情况补充并标注页码。"],
        })

    def seed(self, count=1):
        states = {1: ("no_evidence_zero", 0), 2: ("success", 5),
                  3: ("parse_failed", 0), 4: ("success_no_evidence", 0)}
        results, nodes = [], []
        for sid in range(1, count + 1):
            status, score = states.get(sid, ("need_review", None))
            title = f"售后服务{sid}"
            rule = f"核查第{sid}项的响应承诺书"
            nodes.append({"node_type": "item", "score_item_id": sid, "title": title, "score_rule": rule})
            if sid != 27:  # tree-only item must also be covered
                results.append({"score_item_id": sid, "score_status": status, "suggested_score": score,
                                "item_name": title, "max_score": 5})
            self.db.add(ScoreItem(id=sid, project_id=1, file_id=1, item_index=sid,
                                  item_name=title, score_rule=rule, category="技术", max_score=5))
        snapshot = {
            "score_results": results,
            "score_tree": [{"node_type": "category", "id": "tender-file-1", "children": nodes}],
            "evidence_map": {
                "1": [{"is_valid_evidence": False, "confidence_level": "low", "content": "无关材料"}],
                "2": [{"is_valid_evidence": True, "confidence_level": "strong", "content": "响应承诺原文"}],
            },
        }
        self.snapshot = json.dumps(snapshot)
        self.db.add(EvaluationHistoryRun(id=1, project_id=1, display_no=1, selection_hash="eval",
                                         status="completed", results_snapshot_json=self.snapshot))
        self.db.commit()

    def batch(self, **kwargs):
        with patch.object(self.service, "validate_model_id", return_value=MODEL):
            return self.service.run_batch_for_history_run(
                self.db, project_id=1, history_run_id=1, model_id=MODEL, **kwargs
            )

    def detail(self, sid=1):
        return self.service.get_for_score_item(
            self.db, project_id=1, history_run_id=1, score_item_id=sid
        )["suggestion"]

    def test_scoring_snapshot_and_suggestions_share_all_27_items(self):
        selection = workflow.compute_selection_hash(1, [1], [2])
        models = {"selected": {"llm": MODEL}, "sources": {"llm": "manual"}}
        ctx = WorkflowContext(1, [1], [2], selection, 1, models)
        self.db.add(Project(id=1, project_name="测试项目", tender_unit="测试单位"))
        for fid, kind in [(1, "tender"), (2, "bid")]:
            self.db.add(UploadedFile(id=fid, project_id=1, file_type=kind, original_filename=kind + ".pdf",
                                     saved_filename=kind + ".pdf", file_path=kind + ".pdf"))
        self.db.add(EvaluationTask(id=1, project_id=1, selection_hash=selection, status="running",
                                   selected_tender_file_ids="[1]", selected_bid_file_ids="[2]",
                                   context_json=json.dumps({"model_selection": models}),
                                   steps_json=json.dumps([{"key": "reranker_search", "status": "success"}])))
        for sid in range(1, 28):
            self.db.add(ScoreItem(id=sid, project_id=1, file_id=1, item_index=sid, selection_hash=selection,
                                  item_name=f"响应承诺{sid}", score_rule=f"第{sid}项承诺书，最低3分，最高5分",
                                  category="技术", max_score=5))
        self.db.commit()
        with patch.object(workflow, "_update_ai_score_progress"), patch.object(workflow, "_update_improvement_progress"):
            scored = workflow._step_ai_score(self.db, ctx)["result"]["ai_score_progress"]
            self.assertEqual(scored["no_evidence_count"], 27)
            self.chat.assert_not_called()
            self.chat.side_effect = TimeoutError()
            result = workflow._step_improvement_suggestions(self.db, ctx)["result"]
        progress = result["improvement_progress"]
        self.assertEqual((progress["covered_count"], progress["fallback_count"]), (27, 27))
        run = self.db.get(EvaluationHistoryRun, result["history_run_id"])
        snapshot = json.loads(run.results_snapshot_json)
        self.assertEqual(len(snapshot["score_results"]), 27)
        for item in snapshot["score_results"]:
            self.assertEqual(item["score_status"], "no_evidence_zero")
            self.assertEqual(float(item["suggested_score"]), 0)
            sid = item["score_item_id"]
            self.assertIn(f"响应承诺{sid}", "".join(self.detail(sid)["suggestion"]["action_items"]))

    def test_all_27_including_full_marks_no_evidence_unscored_legacy_and_tree_only(self):
        self.seed(27)
        self.assertEqual(self.service.progress_for_history_run(self.db, history_run_id=1)["status"], "incomplete")
        result = self.batch(max_workers=2)
        self.assertEqual(result["score_item_ids"], list(range(1, 28)))
        self.assertEqual(result["progress"]["covered_count"], 27)
        self.assertEqual(result["success_count"], 27)
        self.assertEqual(self.chat.call_count, 27)
        prompts = [call.kwargs["user_prompt"] for call in self.chat.call_args_list]
        self.assertTrue(any("未检索到有效证明" in p and "AI建议分：0" in p for p in prompts))
        self.assertTrue(any("响应承诺原文" in p and "AI建议分：5" in p for p in prompts))
        self.assertTrue(any("售后服务3\n" in p and "AI建议分：待复核" in p for p in prompts))
        self.assertFalse(any("无关材料" in p for p in prompts))
        self.assertEqual(self.batch()["processed"], 0)
        self.assertEqual(self.chat.call_count, 27)
        self.assertEqual(self.db.get(EvaluationHistoryRun, 1).results_snapshot_json, self.snapshot)

    def test_model_down_has_labelled_rules_and_retry_replaces_them(self):
        self.seed()
        self.chat.side_effect = TimeoutError("timeout")
        updates = []
        batch = self.batch(progress_callback=updates.append)
        self.assertEqual((batch["success_count"], batch["failed_count"]), (0, 1))
        self.assertEqual(updates[-1]["fallback_count"], 1)
        self.assertNotIn("failure_diagnosis", json.dumps(updates))
        item = self.detail()
        self.assertEqual(item["status"], "failed")
        self.assertEqual(item["generation_source"], "rule_fallback")
        self.assertIn("响应承诺书", "".join(item["suggestion"]["action_items"]))
        self.assertEqual(item["failure_diagnosis"]["attempt_count"], 2)
        progress = self.service.progress_for_history_run(self.db, history_run_id=1)
        self.assertEqual(progress["covered_count"], 1)
        self.assertEqual(progress["failed_items"][0]["generation_source"], "rule_fallback")
        self.assertTrue(progress["status_by_score_item_id"]["1"]["has_completed_content"])
        self.chat.side_effect = None
        updated = self.batch()["progress"]
        self.assertEqual((updated["success_count"], updated["failed_count"], updated["fallback_count"]), (1, 0, 0))
        self.assertEqual(self.detail()["generation_source"], "llm")
        self.chat.side_effect = TimeoutError("timeout")
        self.batch(skip_completed=False, only_failed_or_missing=False)
        self.assertEqual(self.detail()["generation_source"], "llm")
        self.assertEqual(self.detail()["status"], "failed")

    def test_offline_batch_keeps_full_diagnosis_out_of_workflow_progress(self):
        self.seed(27)
        self.chat.side_effect = TimeoutError("timeout")
        updates = []
        with self.assertLogs(module.logger, level="WARNING"):
            progress = self.batch(progress_callback=updates.append, max_workers=2)["progress"]
        self.assertEqual((progress["success_count"], progress["fallback_count"], progress["covered_count"]), (0, 27, 27))
        self.assertLess(max(len(json.dumps(p, ensure_ascii=False).encode()) for p in updates), 10000)
        self.assertEqual(self.detail(27)["failure_diagnosis"]["final_stage"], "llm_timeout")
        self.assertIn("第27项", "".join(self.detail(27)["suggestion"]["action_items"]))

    def test_missing_model_is_not_a_success_or_a_skipped_item(self):
        self.seed(3)
        result = self.service.run_batch_for_history_run(
            self.db, project_id=1, history_run_id=1, model_id="", max_workers=1
        )
        self.chat.assert_not_called()
        self.assertEqual(result["progress"]["fallback_count"], 3)
        self.assertEqual(result["success_count"], 0)
        self.assertIsNone(self.detail(2)["actual_model_id"])
        self.assertIn("售后服务2", self.detail(2)["suggestion"]["action_items"][0])

    def test_missing_actions_and_unfounded_evidence_are_rejected(self):
        self.seed()
        self.chat.side_effect = [
            '{"improvement_status":"insufficient_evidence","action_items":["无"]}',
            '{"improvement_status":"no_clear_gap","action_items":["保留材料"],"evidence_references":["E3"]}',
        ]
        self.assertEqual(self.batch()["progress"]["fallback_count"], 1)
        self.assertEqual(self.chat.call_count, 2)
        self.assertEqual(self.db.query(HistoryImprovementSuggestion).count(), 1)
        self.assertEqual(self.detail()["suggestion"]["evidence_references"], [])
        self.assertIsNotNone(self.service.assess_suggestion_quality({"improvement_status": "no_clear_gap"}))
        parsed, error = self.service.parse_suggestion_response(
            '{"improvement_status":"no_clear_gap","actions":[{"action":"核实并保留原件编号。"}]}',
            valid_evidence_refs=["E1"],
        )
        self.assertIsNone(error)
        self.assertEqual(parsed["action_items"], ["核实并保留原件编号。"])
