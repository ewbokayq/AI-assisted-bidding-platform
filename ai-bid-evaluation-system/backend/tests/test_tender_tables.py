"""Exercise real DOCX/PDF files through the shared extraction path, offline."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fitz
from docx import Document
from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import DocumentChunk, Project, ScoreRuleNode, StructuredScoreRule, UploadedFile
from app.services.document_parse_service import DocumentParseService
from app.services.score_item_extract_service import score_item_extract_service
from app.services.tender_aspect_policy import validate_tender_upload_filename


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*_args, **_kwargs):
    return "TEXT"


HEADER = ["评分类别", "评分因素", "评分标准", "分值"]


def pdf_page(doc, rows, merged=()):
    page = doc.new_page()
    for i in range(5):
        page.draw_line((40 + 125*i, 90), (40 + 125*i, 90 + len(rows)*40))
    for i in range(len(rows) + 1):
        for j in range(4):
            x, y = 40 + 125*j, 90 + 40*i
            if (i, j) not in merged:
                page.draw_line((x, y), (x + 125, y))
            if i < len(rows):
                page.insert_text((x+5, y+20), rows[i][j], fontname="china-s", fontsize=9)


class TenderTables(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine, autoflush=False)
        self.addCleanup(self.db.close)
        self.db.add(Project(id=1, project_name="demo", tender_unit="demo"))

    def extract(self, source):
        service = DocumentParseService(result_root=str(self.root / "parsed"))
        with patch.object(service, "_should_try_mineru", return_value=False), \
                patch("app.services.document_parse_service.settings.ENABLE_COMPANY_MINERU_PARSE", False):
            parsed = service.parse_file(1, 1, str(source))
        self.assertEqual(parsed.parse_status, "success", parsed.error_message)
        self.db.add_all([
            UploadedFile(id=1, project_id=1, original_filename=source.name, file_type="tender",
                         saved_filename=source.name, file_path=str(source), file_ext=source.suffix),
            parsed,
            DocumentChunk(project_id=1, file_id=1, chunk_index=1, title="评分",
                          title_path="评分", content=parsed.content_preview),
        ])
        self.db.commit()
        with patch("app.services.score_table_extract_service.llm_client.chat") as chat:
            items, meta = score_item_extract_service.extract_multiple_tender_files(
                self.db, 1, [1], selection_hash="test")
            chat.assert_not_called()
        self.assertFalse(meta["cleanup"]["1"].get("quality_warnings"))
        root = self.db.query(ScoreRuleNode).filter(ScoreRuleNode.parent_id.is_(None)).one()
        self.assertEqual(root.max_score, sum(i.max_score for i in items))
        return items

    def test_tender_policy(self):
        for ext in (".xlsx", ".xls", ".pdf", ".docx", ".doc"):
            self.assertEqual(validate_tender_upload_filename("规则" + ext.upper()), ext)
        with self.assertRaises(ValueError):
            validate_tender_upload_filename("非法.pdf.exe")

    def test_docx_merged_title_category_and_score(self):
        source = self.root / "test.docx"
        word = Document()
        table = word.add_table(rows=0, cols=4)
        for values in [
            ["技术评分表", "", "", ""], HEADER, ["技术", "设备", "优得8分", "8"],
            ["", "", "良得5分", ""], HEADER, ["商务", "合同", "每项得2分", "0～6分"],
            ["合计", "", "", "14"]
        ]:
            for cell, value in zip(table.add_row().cells, values):
                cell.text = value
        table.cell(0, 0).merge(table.cell(0, 3))
        for j in (0, 1, 3):
            table.cell(2, j).merge(table.cell(3, j))
        word.save(source)
        items = self.extract(source)
        self.assertEqual([(i.category, i.item_name, i.max_score) for i in items],
                         [("技术", "设备", 8), ("商务", "合同", 6)])
        self.assertIn("良得5分", items[0].score_rule)
        self.assertIn("[docx-table-001 第3行]至[docx-table-001 第4行]", items[0].source_text)
        self.assertIsNone(items[0].source_page_start)

    def test_pdf_cross_page_row_repeated_and_omitted_headers(self):
        source = self.root / "test.pdf"
        with fitz.open() as doc:
            pdf_page(doc, [HEADER, ["技术", "质量", "优得8分", "8"],
                           ["", "交付", "按时交付", "3"]], merged={(2, 0)})
            pdf_page(doc, [HEADER, ["", "", "提供证明材料", ""],
                           ["", "售后", "提供服务站证明", "2"]])
            pdf_page(doc, [["商务", "业绩", "一项得1分", "4"], ["合计", "", "", "17"]])
            doc.save(source)
        items = self.extract(source)
        self.assertEqual([(i.category, i.item_name, i.max_score) for i in items],
                         [("技术", "质量", 8), ("技术", "交付", 3), ("技术", "售后", 2), ("商务", "业绩", 4)])
        self.assertIn("提供证明材料", items[1].score_rule)
        self.assertEqual((items[1].source_page_start, items[1].source_page_end), (1, 2))
        self.assertEqual(items[3].source_page_start, 3)
        structured = self.db.query(StructuredScoreRule).order_by(StructuredScoreRule.id).all()
        self.assertEqual((structured[-1].source_file_type, structured[-1].source_sheet,
                          structured[-1].source_row_index), ("pdf", "pdf-table-003", 1))

    def test_docx_split_table_with_headerless_continuation_and_non_score_table(self):
        source = self.root / "split.docx"
        word = Document()
        for rows in [
            [HEADER, ["商务", "交期", "在合同签订后", ""]],
            [["", "", "三十日交货", "3"], ["", "资质", "提供资质证明", "5"]],
            [["序号", "名称", "规格", "数量"], ["1", "设备", "一套", "8"]],
        ]:
            table = word.add_table(rows=0, cols=4)
            for values in rows:
                for cell, value in zip(table.add_row().cells, values):
                    cell.text = value
            word.add_page_break()
        word.save(source)
        items = self.extract(source)
        self.assertEqual([(i.category, i.item_name, i.max_score) for i in items],
                         [("商务", "交期", 3), ("商务", "资质", 5)])
        self.assertIn("三十日交货", items[0].score_rule)
        self.assertIn("[docx-table-002 第1行]", items[0].source_text)

    def test_pdf_merged_score_has_one_budget(self):
        source = self.root / "tiers.pdf"
        with fitz.open() as doc:
            pdf_page(doc, [HEADER, ["技术", "交付", "一周内交货得5分", "5"],
                           ["", "", "两周内交货得3分", ""]], merged={(2, 0), (2, 1), (2, 3)})
            doc.save(source)
        items = self.extract(source)
        self.assertEqual([i.max_score for i in items], [5])
        self.assertIn("两周内交货得3分", items[0].score_rule)
