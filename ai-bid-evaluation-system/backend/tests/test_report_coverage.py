"""Exercise the same frozen score snapshot through the report API layer and both exports."""
import json
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from docx import Document
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import EvaluationHistoryRun, Project
from app.models.history_improvement_suggestion import HistoryImprovementSuggestion
from app.services.evaluation_report_service import REPORT_SCHEMA_VERSION, evaluation_report_service
from app.services.excel_score_hierarchy import rollup_score_tree
from app.services.history_manual_score_service import history_manual_score_service
from app.services.report_export_service import ReportExportService


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*args, **kwargs):
    return "TEXT"


class ReportCoverageTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = self.enterContext(Session(engine))
        self.db.add(Project(id=1, project_name="测试项目", tender_unit="测试单位"))
        self.run_record = EvaluationHistoryRun(id=1, project_id=1, display_no=1)
        self.db.add(self.run_record)
        rows = []
        scores = {
            1: ("no_evidence_zero", 0), 2: ("success", 4.2), 3: ("need_review", None),
            4: ("parse_failed", 0), 5: ("success_no_evidence", 0),
        }
        for sid in range(1, 28):
            state, value = scores.get(sid, ("success", 5))
            rows.append(dict(score_item_id=sid, item_name=f"评分项{sid}", category="服务", score_status=state,
                             suggested_score=value, max_score=5, score_reason=f"本轮依据{sid}"))
            fallback = sid == 3
            payload = {"generation_source": "rule_fallback" if fallback else "llm",
                       "action_items": [f"建议核对附件{sid}"]}
            self.db.add(HistoryImprovementSuggestion(
                project_id=1, history_run_id=1, score_item_id=sid, request_id=f"req-{sid}",
                status="failed" if fallback else "completed", selected_model_id="test",
                suggestion_json=json.dumps(payload),
            ))
        # An old tree can be incomplete, or contain a repeated reference.
        nodes = [dict(score_item_id=sid, min_score=3, max_score=5, allowed_scores=[3, 5]) for sid in (1, 2, 2)]
        self.snapshot = {"score_tree": [{"title": "服务", "children": nodes}], "score_results": rows}
        self.run_record.results_snapshot_json = json.dumps(self.snapshot)
        self.db.commit()
        self.report = evaluation_report_service.get_report(self.db, 1, 1)["report"]

    def test_coverage_and_score_policy(self):
        det = self.report["deterministic"]
        summary = det["score_summary"]
        self.assertEqual((summary["ai_total"], summary["max_total"]), (114.2, 120))
        self.assertEqual((summary["scored_item_count"], summary["no_evidence_count"],
                          summary["pending_item_count"], summary["failed_item_count"]), (24, 1, 2, 1))
        self.assertEqual([r["ai_score"] for r in det["score_items"][:5]], [0, 4.2, None, None, None])
        suggestions = {r["score_item_id"]: r for r in det["improvement_priorities"]}
        self.assertEqual(len(det["improvement_priorities"]), 27)
        self.assertEqual(suggestions[27]["actions"], "建议核对附件27")
        self.assertEqual(suggestions[27]["loss"], 0)
        self.assertIn("计 0 分", suggestions[1]["problem"])
        self.assertEqual(suggestions[1]["loss"], 5)
        self.assertIsNone(suggestions[3]["loss"])
        self.assertEqual(suggestions[3]["suggestion_status"], "failed")
        self.assertIn("规则建议", suggestions[3]["suggestion_status_label"])
        with self.assertRaises(ValueError):
            history_manual_score_service._validate_score(
                4.2, lower=Decimal(3), upper=Decimal(5), allowed=[Decimal(3), Decimal(5)]
            )

    def test_rollup_preserves_actual_zero_and_hides_incomplete_totals(self):
        rows = self.snapshot["score_results"]
        group = {"children": [{"ai_score_result": row} for row in rows[:2]]}
        rollup_score_tree([group])
        self.assertEqual(group["suggested_score"], "4.20")
        group["children"].append({"ai_score_result": rows[4]})
        rollup_score_tree([group])
        self.assertIsNone(group["suggested_score"])
        self.assertIsNone(group["children"][-1]["suggested_score"])

    def test_exports_and_retry_readback(self):
        self.snapshot["ai_report"] = dict(self.report, status="completed", schema_version=REPORT_SCHEMA_VERSION)
        self.run_record.results_snapshot_json = json.dumps(self.snapshot)
        self.db.commit()
        exporter = ReportExportService()
        exporter.export_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        book = load_workbook(exporter.export_excel(self.db, 1, history_run_id=1))
        self.addCleanup(book.close)
        sheet = book["评分明细"]
        self.assertEqual(sheet["F2"].value, 0)
        self.assertEqual(sheet["F3"].value, 4.2)
        self.assertIsNone(sheet["F4"].value)
        self.assertIn("规则建议", sheet["J4"].value)
        self.assertEqual(sheet["J28"].value, "建议核对附件27")
        self.assertEqual(book.worksheets[2].max_row, 28)
        doc = Document(exporter.export_word(self.db, 1, history_run_id=1))
        content = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("对应失分：待复核", content)
        self.assertIn("建议核对附件27", content)
        self.assertIn("规则建议", content)

        retry = self.db.query(HistoryImprovementSuggestion).filter_by(history_run_id=1, score_item_id=3).one()
        retry.status = "completed"
        retry.suggestion_json = json.dumps({"action_items": ["重新核实附件3"]})
        self.db.commit()
        updated = evaluation_report_service.get_report(self.db, 1, 1)["report"]["deterministic"]
        item = next(row for row in updated["improvement_priorities"] if row["score_item_id"] == 3)
        self.assertEqual((item["generation_source"], item["actions"]), ("llm", "重新核实附件3"))
        self.assertIsNone(item["loss"])
