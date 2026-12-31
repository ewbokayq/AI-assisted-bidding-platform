"""Rerun the same file pair through the run API and queue, without external services."""
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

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
        self.enterContext(patch.object(workflow.llm_client, "_validate_config"))
        self.enterContext(patch.object(settings, "EMBEDDING_PROVIDER", "company_api"))
        self.enterContext(patch.object(settings, "EMBEDDING_API_URL", "http://example.invalid/embed"))
        self.enterContext(patch.object(settings, "EMBEDDING_API_KEY", "test"))
        self.enterContext(patch.object(settings, "EMBEDDING_RESPONSE_FORMAT", "openai_data_indexed"))
        self.enterContext(patch.object(workflow.vector_store_service, "persist_dir", Path(root) / "index"))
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

    def submit(self, force, request_id=None):
        request = EvaluationRunRequest(tender_file_ids=[1], bid_file_ids=[2], rerun_all=force,
                                       client_request_id=request_id,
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
        self.assertEqual((data["status"], data["queue_status"]), ("running", "queued"))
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
        state = self.flow.get_task_state(self.db, 1, [1], [2])
        self.assertEqual(state["queue_status"], "running")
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

    def test_commit_wakes_idle_worker_without_waiting_for_poll(self):
        tick = threading.Event()
        with patch.object(settings, "EVALUATION_EMBEDDED_WORKER", True), \
             patch.object(settings, "EVALUATION_WORKER_POLL_SECONDS", 60), \
             patch.object(workers, "evaluation_worker_pool", self.pool), \
             patch.object(self.pool, "_tick", side_effect=tick.set):
            self.pool._thread = threading.Thread(target=self.pool._loop, daemon=True)
            self.pool._thread.start()
            try:
                accepted = self.submit(False)
                self.assertTrue(tick.wait(1))
                self.assertEqual(self.db.get(Run, accepted["history_run_id"]).status, "queued")
            finally:
                self.pool.stop()
            self.assertFalse(self.pool._thread.is_alive())

    def test_submit_checks_once_and_never_rebuilds_suggestions_before_scoring(self):
        svc = evaluation_preflight_service
        with patch.object(self.flow, "validate_workflow_files", wraps=self.flow.validate_workflow_files) as files, \
             patch.object(svc, "_collect_demo_stats") as stats, \
             patch.object(svc, "_check_chroma_writable", wraps=svc._check_chroma_writable) as storage, \
             patch.object(workflow.llm_client, "_validate_config") as llm, \
             patch("app.services.evaluation_preflight_service.find_spec") as dependency, \
             patch.object(workflow.improvement_suggestion_service, "progress_for_history_run") as rebuild:
            self.submit(False, uuid4())
            self.flow.get_task_state(self.db, 1, [1], [2])
        files.assert_called_once()
        llm.assert_called_once_with("qwen3.5-27b")
        storage.assert_called_once()
        dependency.assert_not_called()
        stats.assert_not_called()
        rebuild.assert_not_called()

    def test_queued_request_replays_on_network_retry_even_after_newer_run(self):
        key = uuid4()
        first = self.submit(False, key)
        self.assertEqual(first["context"]["client_request_id"], str(key))
        rid = first["history_run_id"]
        with patch.object(evaluation_preflight_service, "validate_for_start") as checks:
            repeated = self.submit(False, key)
            checks.assert_not_called()
        self.assertEqual(repeated["history_run_id"], rid)
        state = self.flow.get_task_state(self.db, 1, [1], [2], client_request_id=uuid4())
        self.assertEqual((state["status"], state["context"]), ("not_started", {}))
        self.db.get(EvaluationTask, first["task_id"]).status = "completed"
        self.db.get(Run, rid).status = "completed"
        self.db.commit()
        resolved = self.flow.get_task_state(self.db, 1, [1], [2], client_request_id=key,
                                            requested_model_selection={"selected": {"llm": "changed"}})
        self.assertEqual(resolved["status"], "completed")
        self.assertEqual(resolved["context"]["client_request_id"], str(key))
        self.assertEqual(self.submit(False, key)["status"], "completed")
        newer = self.submit(True)
        self.assertNotIn("client_request_id", newer["context"])
        old = self.submit(False, key)
        self.assertEqual((old["history_run_id"], old["status"]), (rid, "completed"))
        self.assertEqual(self.db.query(Run).count(), 3)
        self.assertEqual(self.flow.get_task_state(self.db, 1, [1], [2])["history_run_id"], newer["history_run_id"])

    def test_failed_environment_check_does_not_replace_previous_run(self):
        with patch.object(settings, "EMBEDDING_PROVIDER", "local"), \
             patch("app.services.evaluation_preflight_service.find_spec", return_value=None):
            result = run_evaluation(1, EvaluationRunRequest(tender_file_ids=[1], bid_file_ids=[2]), self.db)
        self.assertEqual(result.status_code, 400)
        self.assertTrue(json.loads(result.body)["data"]["preflight_failed"])
        self.assertEqual(self.db.query(Run).count(), 1)
        self.assertEqual(self.db.get(EvaluationTask, 1).status, "completed")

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
