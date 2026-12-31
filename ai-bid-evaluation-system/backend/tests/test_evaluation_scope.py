"""Exercise the deployed routers without starting workers, MySQL or model services."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models import EvaluationHistoryRun, EvaluationTask, Project, ScoreItem, UploadedFile
from app.services import evaluation_workflow_service as workflow
from app.services.project_scope import encode_remark


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


class EvaluationScopeTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)
        self.session = session
        self.enterContext(patch.object(workflow, "SessionLocal", session))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "ARTIFACT_ROOT", str(root)))
        with session.begin() as db:
            for i, kind in [(1, "evaluation"), (2, "comparison")]:
                db.add(Project(id=i, project_name="同名项目", tender_unit="单位", remark=encode_remark(kind)))
                for fid, kind in ((i, "tender"), (i + 2, "bid")):
                    path = root / f"{fid}.docx"
                    path.touch()
                    db.add(UploadedFile(id=fid, project_id=i, file_type=kind, original_filename="同名.docx",
                                        saved_filename=path.name, file_path=str(path)))
            for i, pid, key in [(1, 1, "a"), (2, 2, "cmp-b"), (3, 1, "cmp-c")]:
                db.add(EvaluationTask(id=i, project_id=pid, selection_hash=key, steps_json="[]"))
                db.add(ScoreItem(id=i, project_id=pid, file_id=pid, selection_hash=key,
                                 item_name="评分项", category="服务", item_index=i))
                db.add(EvaluationHistoryRun(id=i, project_id=pid, display_no=i, selection_hash=key,
                                            source_evaluation_task_id=i, summary_json='{"files":{}}'))

        def database():
            with session() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_comparison_project_cannot_start_evaluation(self):
        reply = self.client.post("/api/evaluation/project/2/run", json={"tender_file_ids": [2], "bid_file_ids": [4]})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("对标", reply.json()["message"])
        with self.assertRaisesRegex(ValueError, "对标"):
            workflow.evaluation_workflow_service.start_async(2, tender_file_ids=[2], bid_file_ids=[4])

    def test_evaluation_accepts_own_files_only(self):
        with patch.object(workflow.model_health_service, "get_all", return_value={"qwen3.5-27b": {"status": "healthy"}}), \
             patch.object(workflow.evaluation_preflight_service, "validate_for_start"):
            for bid, code in [(4, 400), (3, 200)]:
                reply = self.client.post("/api/evaluation/project/1/run", json={
                    "tender_file_ids": [1], "bid_file_ids": [bid],
                    "model_selection": {"selected": {"llm": "qwen3.5-27b"}},
                })
                self.assertEqual(reply.status_code, code, reply.text)
        self.assertGreater(reply.json()["data"]["history_run_id"], 3)

    def test_lookup_specific_request(self):
        url = "/api/evaluation/project/1"
        key = str(uuid4())
        query = {"tender_file_ids": "1", "bid_file_ids": "3", "client_request_id": key}
        body = {"tender_file_ids": [1], "bid_file_ids": [3], "client_request_id": key}
        self.assertEqual(self.client.get(url, params=query).json()["data"]["status"], "not_started")
        with patch.object(workflow.model_health_service, "get_all", return_value={"qwen3.5-27b": {"status": "healthy"}}), \
             patch.object(workflow.evaluation_preflight_service, "validate_for_start"):
            reply = self.client.post(url + "/run", json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        state = self.client.get(url, params=query).json()["data"]
        self.assertEqual(state["history_run_id"], reply.json()["data"]["history_run_id"])
        self.assertEqual(state["queue_status"], "queued")
        self.assertEqual(state["context"]["client_request_id"], key)
        body["client_request_id"] = "../invalid"
        self.assertEqual(self.client.post(url + "/run", json=body).status_code, 400)

    def test_project_and_indirect_tool_routes(self):
        for method, url in [
            ("GET", "/evaluation/project/2/history"),
            ("GET", "/review-workbench/project/2"),
            ("GET", "/score-items/project/2"),
            ("POST", "/chunks/generate/2"),
            ("DELETE", "/score-items/file/2"),
            ("POST", "/ai-scoring/score/item/2"),
            ("GET", "/outline/task/2"),
            ("GET", "/outline/task/1/file/2"),
            ("GET", "/score-rule-nodes/project/1?evaluation_task_id=2"),
            ("GET", "/reports/project/1/excel?history_run_id=2"),
            ("GET", "/models/project/2/selection"),
        ]:
            with self.subTest(url=url):
                self.assertIn(self.client.request(method, "/api" + url).status_code, (400, 404))

    def test_legacy_project_keeps_two_histories_separate(self):
        for url in ("/score-items/project/1", "/score-items/file/1"):
            reply = self.client.get("/api" + url)
            self.assertEqual([r["id"] for r in reply.json()["data"]], [1])
        for url in ("/score-rule-nodes/task/3", "/evidence/score-item/3", "/evaluation/project/1/history/3"):
            self.assertEqual(self.client.get("/api" + url).status_code, 404)
        self.assertEqual(self.client.get("/api/score-items/tree/project/1?selection_hash=cmp-c").status_code, 400)
        reply = self.client.get("/api/projects/1/comparisons")
        self.assertEqual([r["id"] for r in reply.json()["data"]], [3])
        self.assertEqual(self.client.delete("/api/score-items/file/1").status_code, 200)
        with self.session() as db:
            self.assertFalse(db.get(ScoreItem, 3).is_archived)

    def test_project_categories_search_and_read_only_archive(self):
        def listings(**params):
            r = self.client.get("/api/projects", params=params)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["data"]

        projects = "/api/projects"
        for kind, note in (("evaluation", encode_remark("comparison", "test")),
                           ("comparison", "跨页表格复盘")):
            value = {"project_name": "同名项目", "tender_unit": "采购部", "project_type": kind, "remark": note}
            added = self.client.post(projects, json=value).json()["data"]
            self.assertEqual(self.client.get(f"{projects}/{added['id']}").json()["data"], added)
            self.assertEqual(added["project_type"], kind)
            self.assertEqual(added["remark"], note)
        self.assertEqual([p["id"] for p in listings(limit=2)], [4, 3])
        self.assertEqual([p["id"] for p in listings(project_type="evaluation")], [3, 1])
        self.assertEqual([p["id"] for p in listings(keyword="跨页", project_type="comparison")], [4])
        self.assertEqual([p["id"] for p in listings(keyword="ai-bid")], [3])
        results = listings(project_type="comparison")
        self.assertEqual([p["id"] for p in results], [4, 2, 1])
        self.assertTrue(results[-1]["legacy_comparison"])
        self.assertFalse(results[1]["legacy_comparison"])
        stats = self.client.get(projects + "/stats").json()["data"]
        self.assertEqual((stats["evaluation_projects"], stats["comparison_projects"]), (2, 2))
        self.assertEqual(self.client.post(projects + "/1/comparisons", json={
            "tender": [1], "ours": [3], "winner": [4],
        }).status_code, 400)

    def test_recent_projects_file_counts_and_type_limits(self):
        def recent(kind):
            response = self.client.get("/api/projects", params={
                "project_type": kind, "limit": 5, "include_legacy": False, "include_file_counts": True,
            })
            self.assertEqual(response.status_code, 200, response.text)
            return [(p["id"], p["tender_file_count"], p["bid_file_count"]) for p in response.json()["data"]]

        with self.session.begin() as db:
            for role in ("ours", "winner"):
                db.add(UploadedFile(project_id=2, file_type="bid", original_filename="同名.docx",
                                    saved_filename=f"{role}-1.docx", file_path=f"{role}-1.docx"))
        self.assertEqual(recent("evaluation"), [(1, 1, 1)])
        # The legacy archive for project 1 must not reappear as a comparison.
        self.assertEqual(recent("comparison"), [(2, 1, 3)])
        self.assertNotIn("bid_file_count", self.client.get("/api/projects").json()["data"][0])

        with self.session.begin() as db:
            for pid in range(3, 15):
                kind = "evaluation" if pid % 2 else "comparison"
                db.add(Project(id=pid, project_name="同名项目", tender_unit="单位", remark=encode_remark(kind)))
            engine = db.get_bind()

        queries = []
        def track(_conn, _cursor, statement, *_args):
            queries.append(statement)

        event.listen(engine, "before_cursor_execute", track)
        self.addCleanup(event.remove, engine, "before_cursor_execute", track)
        self.assertEqual(recent("evaluation"), [(pid, 0, 0) for pid in (13, 11, 9, 7, 5)])
        self.assertEqual(recent("comparison"), [(pid, 0, 0) for pid in (14, 12, 10, 8, 6)])
        self.assertEqual(len(queries), 4)  # One list query and one grouped count per section.

    def test_upload_and_comparison_file_boundary(self):
        from app.services.file_service import file_service

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(file_service, "upload_root", folder))

        def upload(pid, kind, role, file_type="bid"):
            form = dict(project_id=pid, file_type=file_type, project_type=kind)
            if role:
                form["comparison_role"] = role
            return self.client.post("/api/files/upload", data=form, files={"file": ("同名.docx", b"test")})

        for params in [(2, "evaluation", None), (1, "comparison", "ours"), (1, "evaluation", "winner"),
                       (2, "comparison", "tender"), (2, "comparison", None), (2, "comparison", "ours", "tender")]:
            self.assertEqual(upload(*params).status_code, 400)
        self.assertFalse(list(folder.iterdir()))
        for path in ("/2", "/1?project_type=comparison"):
            self.assertEqual(self.client.get("/api/files/project" + path).status_code, 400)
        groups = {}
        for role in ("tender", "ours", "winner"):
            item = upload(2, "comparison", role, "tender" if role == "tender" else "bid").json()["data"]
            self.assertEqual(item["comparison_role"], role)
            groups[role] = [item["id"]]
        files = self.client.get("/api/files/project/2?project_type=comparison").json()["data"]
        self.assertEqual({f["comparison_role"] for f in files if f["comparison_role"]}, set(groups))
        ours = groups["ours"][0]
        for suffix in ("", "?project_type=comparison&project_id=1"):
            self.assertEqual(self.client.delete(f"/api/files/{ours}{suffix}").status_code, 404)
        url = "/api/projects/2/comparisons"
        for body in [dict(groups, ours=[3]), dict(groups, ours=groups["winner"], winner=[ours]),
                     dict(groups, tender=[1]), dict(groups, winner=[4])]:
            self.assertEqual(self.client.post(url, json=body).status_code, 400)
        health = {"qwen3.5-27b": {"status": "healthy"}, "deepseek-4": {"status": "healthy"}}
        with patch.object(workflow.model_health_service, "get_all", return_value=health):
            options = {"manual_overrides": {"llm": "qwen3.5-27b"}}
            reply = self.client.post(url, json={**groups, "model_selection": options})
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(reply.json()["data"]["models"]["llm"], "qwen3.5-27b")
            self.assertEqual(self.client.delete(
                f"/api/files/{ours}?project_type=comparison&project_id=2").status_code, 409)
