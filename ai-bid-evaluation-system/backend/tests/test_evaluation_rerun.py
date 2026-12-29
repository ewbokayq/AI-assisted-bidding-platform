"""Rerun the same file pair through the run API and queue, without external services."""
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.api.evaluation import evaluation_preflight, evaluation_preflight_service, run_evaluation
from app.core.config import settings
from app.core.database import Base
from app.models import EvaluationHistoryRun as Run, EvaluationTask, HistoryManualScore, Project, ScoreItem, UploadedFile
from app.schemas.evaluation import EvaluationRunRequest
from app.services import evaluation_worker_pool as workers, evaluation_workflow_service as workflow


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


class RerunTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(settings, "ARTIFACT_ROOT", root))
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine, autoflush=False)
        self.db = db = self.enterContext(session())
        self.pool = workers.EvaluationWorkerPool()
        self.flow = workflow.evaluation_workflow_service
        for module in (workflow, workers):
            self.enterContext(patch.object(module, "SessionLocal", session))
        self.enterContext(patch.object(workflow.model_health_service, "get_all",
                                       return_value={"qwen3.5-27b": {"status": "healthy"}}))
        db.add(Project(id=1, project_name="demo", tender_unit="demo"))
        db.flush()
        for fid, kind in [(1, "tender"), (2, "bid")]:
            path = Path(root) / (kind + ".pdf")
            path.touch()
            db.add(UploadedFile(id=fid, project_id=1, file_type=kind, original_filename=path.name,
                                saved_filename=path.name, file_path=str(path)))
        db.commit()
        payload = self.submit(False)
        self.key = payload["selection_hash"]
        task = db.get(EvaluationTask, payload["task_id"])
        run = db.get(Run, payload["history_run_id"])
        task.status = run.status = "completed"
        run.results_snapshot_json = '{"score":7}'
        self.old_instance = run.run_instance_id
        steps = self.flow._default_steps()
        for step in steps:
            step["status"] = "success"
        task.steps_json = run.steps_json = json.dumps(steps)
        context = json.loads(task.context_json)
        context.update(chunk_modes={"2": "chapter"}, chunk_versions={"2": "old"},
                       excel_path="old.xlsx", ai_score_progress={"completed": 1})
        task.context_json = json.dumps(context)
        db.add(ScoreItem(id=1, project_id=1, file_id=1, selection_hash=self.key,
                         item_index=1, category="test", item_name="test", max_score=10))
        db.flush()
        db.add(HistoryManualScore(project_id=1, history_run_id=run.id, score_item_id=1, final_score=8))
        db.commit()

    def submit(self, force):
        request = EvaluationRunRequest(tender_file_ids=[1], bid_file_ids=[2], rerun_all=force,
                                       model_selection={"selected": {"llm": "qwen3.5-27b"}})
        result = run_evaluation(1, request, self.db)
        self.db.rollback()
        self.assertIsInstance(result, dict, getattr(result, "body", b"").decode())
        return result["data"]

    def check_rerun(self, force):
        data = self.submit(force)
        rid = data["history_run_id"]
        self.assertNotEqual(rid, 1)
        self.assertNotEqual(self.old_instance, data["run_instance_id"])
        self.assertEqual(data["progress_percent"], 0)
        self.assertTrue(all(step["status"] == "pending" for step in data["steps"]))
        self.assertFalse({"chunk_modes", "chunk_versions", "excel_path", "ai_score_progress"} & data["context"].keys())
        self.assertEqual(self.db.get(Run, rid).status, "queued")
        history = workflow.evaluation_history_service
        visible = history.list_project_history_grouped(self.db, 1)["items"]
        self.assertIn(rid, [item["history_run_id"] for item in visible])
        self.assertNotIn(1, [item["history_run_id"] for item in visible])
        all_runs = history.list_project_history_grouped(self.db, 1, latest_per_model_config=False)["items"]
        older = next(item for item in all_runs if item["history_run_id"] == 1)
        self.assertFalse(older["is_latest_for_model_config"])
        self.assertEqual(older["same_config_execution_count"], 2)
        with self.assertRaisesRegex(ValueError, "正在执行"):
            self.flow.start_async(1, tender_file_ids=[1], bid_file_ids=[2], force=True)
        claimed = self.pool._claim_next(self.db)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.id, rid)
        pause = workflow.WorkflowPauseSignal("choose", result={"needs_chunk_mode": True})
        with patch.object(self.flow, "_run_step_with_timeout", side_effect=["parsed", pause]) as step:
            self.pool._execute_claimed(rid, claimed.worker_id)
        self.assertEqual([call.args[0] for call in step.call_args_list], ["parse_files", "recognize_outline"])
        self.db.expire_all()
        self.assertEqual(self.db.get(Run, rid).status, "awaiting_confirmation")
        self.assertEqual(self.db.get(Run, 1).results_snapshot_json, '{"score":7}')
        self.assertEqual(self.db.query(HistoryManualScore).one().final_score, 8)

    def test_one_click_after_completion(self):
        self.check_rerun(False)

    def test_force_after_completion_with_superseded_confirmation(self):
        self.db.add(Run(project_id=1, source_evaluation_task_id=1, selection_hash=self.key, display_no=2,
                        status="awaiting_confirmation", run_instance_id="stale"))
        self.db.commit()
        self.check_rerun(True)

    def test_valid_lease_cannot_be_superseded(self):
        self.db.add(Run(project_id=1, source_evaluation_task_id=1, selection_hash=self.key,
                        display_no=2, status="running", run_instance_id="active", worker_id="owner",
                        lease_expires_at=datetime.now() + timedelta(seconds=60)))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "正在执行"):
            self.flow.start_async(1, tender_file_ids=[1], bid_file_ids=[2], force=True)
        self.assertEqual(self.db.get(Run, 2).status, "running")
        self.assertEqual(self.db.query(Run).count(), 2)

    def test_preflight_validates_selected_model(self):
        with patch.object(workflow.llm_client, "_validate_config") as validate, \
             patch.object(evaluation_preflight_service, "_check_embedding", return_value={"passed": True}), \
             patch.object(evaluation_preflight_service, "_check_chroma_writable", return_value={"passed": True}):
            result = evaluation_preflight(1, "1", "2", llm_model_id="qwen3.5-27b", db=self.db)
        self.assertTrue(result["data"]["ready"])
        validate.assert_called_once_with("qwen3.5-27b")
