"""Offline comparison, from real DOCX files to workbook, without calling the intranet."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.api import comparisons as api
from app.core.config import settings
from app.core.database import Base
from app.models import Project, UploadedFile
from app.services.project_scope import encode_remark
from app.services import comparison_service as service, evaluation_worker_pool as pool
from app.services import evaluation_workflow_service as wf
from app.services.comparison_review import _verified, Citation, summarize
from app.services.evidence_rerank_service import embedding_service, reranker_service, vector_store_service


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "ARTIFACT_ROOT", str(root)))
        self.enterContext(patch.object(wf.document_parse_service, "result_root", root / "parsed"))
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine, autoflush=False)
        self.db = db = self.enterContext(session())
        for module in (wf, pool):
            self.enterContext(patch.object(module, "SessionLocal", session))
        self.enterContext(patch.object(wf.model_health_service, "get_all",
                                       return_value={"qwen3.5-27b": {"status": "healthy"}}))
        db.add_all([Project(id=i, project_name="demo", tender_unit="demo", remark=encode_remark("comparison")) for i in (1, 2)])
        db.flush()
        for fid, text in enumerate(["", "我方承诺两小时响应", "中标方承诺一小时响应", "另一项目"], 1):
            role = ["tender", "ours", "winner", "winner"][fid - 1]
            path = root / f"{role}-file{fid}.docx"
            doc = Document()
            if fid == 1:
                table = doc.add_table(rows=0, cols=4)
                for row in [["评分类别", "评分因素", "评分标准", "分值"],
                            ["服务", "响应速度", "一小时内响应得5分", "5"], ["服务", "培训", "提供培训得2分", "2"]]:
                    for cell, value in zip(table.add_row().cells, row):
                        cell.text = value
            else:
                doc.add_paragraph(text)
            doc.save(path)
            db.add(UploadedFile(id=fid, project_id=2 if fid == 4 else 1, file_type="tender" if fid == 1 else "bid",
                                original_filename=path.name, saved_filename=path.name, file_ext=".docx", file_path=str(path)))
        db.commit()

    def submit(self, ours=2, winner=3):
        body = api.ComparisonRequest(tender=[1], ours=[ours], winner=[winner])
        return api.start(1, body, self.db)["data"]["id"]

    def test_roles_and_history_scope(self):
        for invalid in (1, 2, 4, 99):
            with self.assertRaises(HTTPException):
                self.submit(winner=invalid)
        rid = self.submit()
        self.assertEqual(self.submit(), rid)
        with self.assertRaises(HTTPException):
            self.submit(3, 2)
        self.assertFalse(service.history.list_project_history(self.db, 1))
        self.assertFalse(service.history.match_file_combo(self.db, 1, [1], [2, 3])["matched"])
        self.assertIsNone(service.history.get_run(self.db, 1, rid))
        with self.assertRaises(HTTPException):
            api.detail(2, rid, self.db)

    def test_no_fabricated_or_cross_side_quote(self):
        hits = [{"chunk_id": 1, "content": "售后\n承诺"}]
        for cid, text in [(2, "售后承诺"), (1, "售后服务")]:
            self.assertIsNone(_verified(hits, Citation(chunk_id=cid, quote=text, assessment="描述")))
        self.assertEqual(_verified(hits, Citation(chunk_id=1, quote="售后承诺", assessment="描述"))["quote"], "售后\n承诺")

    def test_weak_evidence_and_long_summary(self):
        weak = [{"chunk_id": 1, "content": "服务到场", "is_valid_evidence": False}]
        self.assertIsNone(_verified(weak, Citation(chunk_id=1, quote="服务", assessment="描述")))
        rows = [dict(name=str(n), gap="差异", action="改进", verdict="基本相当") for n in range(63)]
        rows.append({"verdict": "待核实"})
        with patch("app.services.comparison_review._ask", return_value={"summary": "综合分析"}) as chat:
            self.assertEqual(summarize(rows), ("综合分析", False))
            self.assertEqual([len(c.args[1]) for c in chat.call_args_list], [30, 30, 3, 3])

    def test_workflow_and_export(self):
        flow = wf.evaluation_workflow_service
        rid = self.submit()
        worker = pool.EvaluationWorkerPool()
        run = worker._claim_next(self.db)
        self.assertEqual(run.id, rid)
        collection = self.enterContext(patch.object(vector_store_service, "get_collection")).return_value
        collection.count.return_value = 2
        def search(where, **kwargs):
            fid, = where["file_id"]["$in"]
            meta = [m for m in collection.upsert.call_args.kwargs["metadatas"] if m["file_id"] == fid]
            return {"ids": [[str(m["chunk_id"]) for m in meta]], "documents": [[""]], "metadatas": [meta], "distances": [[0.1]]}
        collection.query.side_effect = search
        self.enterContext(patch.object(embedding_service, "encode_texts", side_effect=lambda docs: [[1]] * len(docs)))
        self.enterContext(patch.object(embedding_service, "encode_text", return_value=[1]))
        self.enterContext(patch.object(reranker_service, "rerank", side_effect=lambda q, hits, **kw: [dict(h, rerank_score=.9) for h in hits]))
        def chat(user_prompt, **kw):
            data = json.loads(user_prompt)
            if isinstance(data, list):
                return '{"summary":"改进响应速度"}'
            if data["name"] == "培训":
                return "bad json"
            answer = dict(gap="响应较慢", action="=1+1", verdict="我方有差距")
            for side, quote in [("ours", "两小时响应"), ("winner", "一小时响应")]:
                answer[side] = dict(chunk_id=data[side][0]["chunk_id"], quote=quote, assessment=quote)
            return json.dumps(answer)
        self.enterContext(patch("app.services.comparison_review.llm_client.chat", side_effect=chat))
        self.enterContext(patch.object(flow, "_run_step_with_timeout", side_effect=flow.execute_step))
        self.enterContext(patch.object(service, "execute", side_effect=lambda key, ctx, timeout: flow.execute_step(key, ctx)))
        self.enterContext(patch.object(settings, "EMBEDDING_INDEX_ACTIVE", True))
        worker._execute_claimed(rid, run.worker_id)
        self.db.expire_all()
        data = api.detail(1, rid, self.db)["data"]
        self.assertEqual(data["status"], "partial_failed", data)
        self.assertEqual(data["summary"], "改进响应速度")
        first, second = data["rows"]
        self.assertEqual(first["ours"]["file_id"], 2)
        self.assertEqual(first["winner"]["file_id"], 3)
        self.assertEqual(second["verdict"], "待核实")
        self.assertTrue(second["error"])
        self.assertEqual(collection.query.call_count, 4)
        result = load_workbook(io.BytesIO(api.export(1, rid, self.db).body))
        self.assertEqual(result["逐项对标"]["N2"].data_type, "s")
        self.assertNotEqual(self.submit(), rid)
        self.assertEqual(api.detail(1, rid, self.db)["data"], data)
