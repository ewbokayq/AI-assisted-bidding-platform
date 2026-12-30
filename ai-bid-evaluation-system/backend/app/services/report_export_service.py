"""Word/Excel export from frozen evaluation report snapshots (no evidence dump)."""
from __future__ import annotations

import logging
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.project import Project
from app.services.evaluation_report_service import REPORT_SCHEMA_VERSION, evaluation_report_service

logger = logging.getLogger(__name__)

DISCLAIMER_TEXT = (
    "本报告为公司内部模拟 AI 辅助评审结果，仅供完善投标文件参考，"
    "不代表招标方正式评标结论，不能替代评标专家最终判断。"
)


class ReportExportService:
    def __init__(self, backend_root: Path | None = None):
        self.backend_root = backend_root or Path(__file__).resolve().parents[2]
        self.export_root = settings.export_root_path

    @staticmethod
    def _run_namespace(context, *, history_run_id: int | None = None) -> str:
        run_instance_id = getattr(context, "run_instance_id", None) if context is not None else None
        if not run_instance_id and isinstance(context, dict):
            run_instance_id = context.get("run_instance_id")
        if run_instance_id:
            return str(run_instance_id)
        if history_run_id:
            return f"history_{int(history_run_id)}"
        return "legacy"

    def export_excel(
        self,
        db: Session,
        project_id: int,
        *,
        selection_hash: str | None = None,
        history_run_id: int | None = None,
    ) -> Path:
        report = self._load_report_payload(
            db, project_id, selection_hash=selection_hash, history_run_id=history_run_id
        )
        meta = report["deterministic"]["report_metadata"]
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = self._safe_filename(meta.get("project_name") or f"项目{project_id}")
        run_ns = f"history_{int(history_run_id)}" if history_run_id else "legacy"
        output_dir = self.export_root / str(project_id) / "runs" / run_ns
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"AI辅助评标评分表_{safe_name}_{timestamp}.xlsx"

        workbook = Workbook()
        self._write_overview_sheet(workbook.active, report)
        self._write_detail_sheet(workbook.create_sheet("评分明细"), report)
        self._write_improvement_sheet(workbook.create_sheet("重点改进清单"), report)
        workbook.save(output_path)
        logger.info("Excel 导出完成：%s", output_path)
        return output_path

    def export_word(
        self,
        db: Session,
        project_id: int,
        *,
        selection_hash: str | None = None,
        history_run_id: int | None = None,
    ) -> Path:
        report = self._load_report_payload(
            db, project_id, selection_hash=selection_hash, history_run_id=history_run_id
        )
        meta = report["deterministic"]["report_metadata"]
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = self._safe_filename(meta.get("project_name") or f"项目{project_id}")
        run_ns = f"history_{int(history_run_id)}" if history_run_id else "legacy"
        output_dir = self.export_root / str(project_id) / "runs" / run_ns
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"AI辅助评标综合报告_{safe_name}_{timestamp}.docx"

        document = Document()
        self._setup_doc_style(document)
        self._write_word_report(document, report)
        document.save(output_path)
        logger.info("Word 导出完成：%s", output_path)
        return output_path

    def _load_report_payload(
        self,
        db: Session,
        project_id: int,
        *,
        selection_hash: str | None,
        history_run_id: int | None,
    ) -> dict:
        if not history_run_id:
            # Resolve latest history run for this selection if possible.
            from app.models.evaluation_history_run import EvaluationHistoryRun

            if not selection_hash:
                raise ValueError("请指定历史评标执行后再导出报告")
            run = (
                db.query(EvaluationHistoryRun)
                .filter(
                    EvaluationHistoryRun.project_id == project_id,
                    EvaluationHistoryRun.selection_hash == selection_hash,
                )
                .order_by(EvaluationHistoryRun.id.desc())
                .first()
            )
            if not run:
                raise ValueError("当前文件组合尚无历史评标执行，请先完成一键AI评标")
            history_run_id = run.id

        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            raise ValueError("项目不存在")

        payload = evaluation_report_service.get_report(db, project_id, history_run_id)
        report = payload.get("report")
        if not report or not report.get("deterministic"):
            # Build deterministic on the fly without forcing LLM.
            from app.services.evaluation_history_service import evaluation_history_service

            run = evaluation_history_service.get_run(db, project_id, history_run_id)
            if not run:
                raise ValueError("历史评标记录不存在")
            deterministic = evaluation_report_service.build_deterministic_report(db, run)
            report = {
                "schema_version": REPORT_SCHEMA_VERSION,
                "status": payload.get("status") or "pending",
                "deterministic": deterministic,
                "narrative": None,
                "message": payload.get("message"),
            }
        # Prefer completed narrative; otherwise export with deterministic-only note.
        if report.get("status") != "completed":
            # Try ensure once for Word/Excel completeness when scores exist.
            ensured = evaluation_report_service.ensure_report(db, project_id, history_run_id, force=False)
            if ensured.get("report") and ensured["report"].get("deterministic"):
                report = ensured["report"]
        return report

    def _write_overview_sheet(self, sheet, report: dict) -> None:
        sheet.title = "评标总览"
        det = report["deterministic"]
        meta = det["report_metadata"]
        summary = det["score_summary"]
        narrative = report.get("narrative") or {}
        thin = Border(
            left=Side(style="thin", color="D0D7DE"),
            right=Side(style="thin", color="D0D7DE"),
            top=Side(style="thin", color="D0D7DE"),
            bottom=Side(style="thin", color="D0D7DE"),
        )
        header_font = Font(name="微软雅黑", bold=True, size=12, color="1F4E79")
        body_font = Font(name="微软雅黑", size=11)

        rows = [
            ("项目名称", meta.get("project_name")),
            ("招标文件", "、".join(meta.get("tender_filenames") or []) or "-"),
            ("投标文件", "、".join(meta.get("bid_filenames") or []) or "-"),
            ("评标模型", (meta.get("models") or {}).get("llm") or "-"),
            ("评标执行编号", meta.get("display_no") or meta.get("history_run_id")),
            ("评标时间", meta.get("evaluation_finished_at") or meta.get("evaluation_started_at") or "-"),
            ("报告状态", report.get("status") or "-"),
            ("评分完整性", "完整" if (det.get("integrity") or {}).get("is_complete") else "不完整，请核对未评分项"),
            ("AI得分（已评分项）", summary.get("ai_total") if summary.get("scored_item_count") else None),
            ("满分（已评分项）", summary.get("max_total")),
            ("得分率(%)", summary.get("score_rate")),
            ("已评分项数", summary.get("scored_item_count")),
            ("其中未检索到有效证据计0分", summary.get("no_evidence_count", 0)),
            ("评分失败项数", summary.get("failed_item_count")),
            ("待复核项数", summary.get("pending_item_count")),
            ("失分项数", summary.get("loss_item_count")),
            ("综合结论", narrative.get("overview_summary") or report.get("message") or "-"),
            ("声明", meta.get("disclaimer") or DISCLAIMER_TEXT),
        ]
        sheet.append(["字段", "内容"])
        for cell in sheet[1]:
            cell.font = header_font
            cell.fill = PatternFill("solid", fgColor="D6E3F0")
            cell.border = thin
        for key, value in rows:
            sheet.append([key, value if value is not None else "-"])
        sheet.append([])
        sheet.append(["评审维度", "满分", "AI得分", "失分", "得分率(%)"])
        for cell in sheet[sheet.max_row]:
            cell.font = header_font
            cell.fill = PatternFill("solid", fgColor="D6E3F0")
            cell.border = thin
        for dim in det.get("dimensions") or []:
            sheet.append(
                [dim.get("name"), dim.get("max_score"), dim.get("ai_score"), dim.get("loss"), dim.get("score_rate")]
            )
        for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row):
            for cell in row:
                cell.font = body_font
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                cell.border = thin
        sheet.column_dimensions["A"].width = 22
        sheet.column_dimensions["B"].width = 60
        sheet.column_dimensions["C"].width = 12
        sheet.column_dimensions["D"].width = 12
        sheet.column_dimensions["E"].width = 12
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:B{len(rows)+1}"

    def _write_detail_sheet(self, sheet, report: dict) -> None:
        det = report["deterministic"]
        header_font = Font(name="微软雅黑", bold=True, size=11, color="1F4E79")
        body_font = Font(name="微软雅黑", size=10)
        thin = Border(
            left=Side(style="thin", color="D0D7DE"),
            right=Side(style="thin", color="D0D7DE"),
            top=Side(style="thin", color="D0D7DE"),
            bottom=Side(style="thin", color="D0D7DE"),
        )
        headers = [
            "序号",
            "评审维度",
            "评分项",
            "评分要求简述",
            "满分",
            "AI得分",
            "失分",
            "简明评分理由",
            "是否需要改进",
            "改进方向",
            "评分状态",
            "人工评分",
        ]
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = header_font
            cell.fill = PatternFill("solid", fgColor="D6E3F0")
            cell.border = thin
            cell.alignment = Alignment(wrap_text=True, vertical="center")

        improvements = {
            int(item.get("score_item_id") or 0): item
            for item in (det.get("improvement_priorities") or [])
        }
        for idx, row in enumerate(det.get("score_items") or [], start=1):
            sid = int(row.get("score_item_id") or 0)
            imp = improvements.get(sid) or {}
            status_map = {"scored": "已评分", "failed": "评分失败", "pending": "待复核"}
            status_label = status_map.get(row.get("score_status"), row.get("score_status"))
            if row.get("no_evidence_zero"):
                status_label = "未检索到有效证据，计0分"
            action = imp.get("actions") or ""
            if imp.get("generation_source") == "rule_fallback":
                action = "【规则建议】" + action
            sheet.append(
                [
                    idx,
                    row.get("dimension"),
                    row.get("item_name"),
                    row.get("rule_brief"),
                    row.get("max_score"),
                    row.get("ai_score") if row.get("ai_score") is not None else "",
                    row.get("loss") if row.get("loss") is not None else "",
                    row.get("score_reason"),
                    "待复核" if row.get("loss") is None else ("是" if row.get("needs_improvement") else "否"),
                    action,
                    status_label,
                    row.get("manual_score") if row.get("is_manual_scored") else "",
                ]
            )
        for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row):
            for cell in row:
                cell.font = body_font
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                cell.border = thin
        widths = [8, 16, 22, 36, 10, 10, 10, 36, 12, 36, 22, 10]
        for idx, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(idx)].width = width
        sheet.freeze_panes = "A2"
        if sheet.max_row >= 1:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{sheet.max_row}"

    def _write_improvement_sheet(self, sheet, report: dict) -> None:
        det = report["deterministic"]
        header_font = Font(name="微软雅黑", bold=True, size=11, color="1F4E79")
        body_font = Font(name="微软雅黑", size=10)
        thin = Border(
            left=Side(style="thin", color="D0D7DE"),
            right=Side(style="thin", color="D0D7DE"),
            top=Side(style="thin", color="D0D7DE"),
            bottom=Side(style="thin", color="D0D7DE"),
        )
        headers = ["序号", "优先级", "评审维度", "评分项", "评审情况", "建议改进措施", "对应失分", "补强建议状态"]
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = header_font
            cell.fill = PatternFill("solid", fgColor="D6E3F0")
            cell.border = thin
        for idx, item in enumerate(det.get("improvement_priorities") or [], start=1):
            sheet.append(
                [
                    idx,
                    item.get("priority"),
                    item.get("dimension"),
                    item.get("item_name"),
                    item.get("problem"),
                    item.get("actions"),
                    item.get("loss"),
                    item.get("suggestion_status_label") or item.get("suggestion_status"),
                ]
            )
        for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row):
            for cell in row:
                cell.font = body_font
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                cell.border = thin
        for idx, width in enumerate([8, 10, 16, 22, 36, 42, 10, 14], start=1):
            sheet.column_dimensions[get_column_letter(idx)].width = width
        sheet.freeze_panes = "A2"
        if sheet.max_row >= 1:
            sheet.auto_filter.ref = f"A1:H{sheet.max_row}"

    def _setup_doc_style(self, document: Document) -> None:
        section = document.sections[0]
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.2)
        section.top_margin = Cm(2.2)
        section.bottom_margin = Cm(2.2)
        styles = document.styles
        for style_name in ("Normal", "Heading 1", "Heading 2"):
            style = styles[style_name]
            style.font.name = "微软雅黑"
            style._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        styles["Normal"].font.size = Pt(11)
        styles["Heading 1"].font.size = Pt(16)
        styles["Heading 1"].font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
        styles["Heading 2"].font.size = Pt(13)
        styles["Heading 2"].font.color.rgb = RGBColor(0x2E, 0x75, 0xB6)
        footer = section.footer.paragraphs[0]
        footer.text = "AI辅助评标综合报告（内部模拟）"
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def _write_word_report(self, document: Document, report: dict) -> None:
        det = report["deterministic"]
        meta = det["report_metadata"]
        summary = det["score_summary"]
        narrative = report.get("narrative") or {}
        assessment = narrative.get("overall_assessment") or {}

        title = document.add_heading("AI辅助评标综合报告", level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(meta.get("project_name") or "")
        document.add_paragraph(
            f"招标文件：{'、'.join(meta.get('tender_filenames') or []) or '-'}"
        )
        document.add_paragraph(
            f"投标文件：{'、'.join(meta.get('bid_filenames') or []) or '-'}"
        )
        document.add_paragraph(f"评标模型：{(meta.get('models') or {}).get('llm') or '-'}")
        document.add_paragraph(
            f"评标执行：{meta.get('display_no') or meta.get('history_run_id')}　"
            f"评标时间：{meta.get('evaluation_finished_at') or meta.get('evaluation_started_at') or '-'}"
        )
        document.add_paragraph(
            f"报告生成时间：{report.get('generated_at') or datetime.now().isoformat(timespec='seconds')}"
        )
        document.add_paragraph(meta.get("disclaimer") or DISCLAIMER_TEXT)

        document.add_heading("第一章　综合评标结论", level=1)
        if summary.get("scored_item_count"):
            rate = summary.get("score_rate")
            rate_text = f"{rate}%" if rate is not None else "—"
            document.add_paragraph(
                f"已评分项得分 {summary.get('ai_total')} / {summary.get('max_total')}　得分率 {rate_text}"
            )
        else:
            document.add_paragraph("暂无可计分项，请人工复核。")
        document.add_paragraph(
            f"已评分项：{summary.get('scored_item_count')}　"
            f"评分失败项：{summary.get('failed_item_count')}　待复核项：{summary.get('pending_item_count')}　"
            f"失分项：{summary.get('loss_item_count')}　"
            f"重点改进项：{summary.get('focus_improvement_count')}"
        )
        for note in (det.get("integrity") or {}).get("notes") or []:
            document.add_paragraph(f"数据说明：{note}")
        document.add_paragraph(narrative.get("overview_summary") or report.get("message") or "报告分析尚未完成。")
        if narrative.get("strengths"):
            document.add_paragraph("主要优势：")
            for item in narrative["strengths"]:
                document.add_paragraph(item, style="List Bullet")
        if narrative.get("weaknesses"):
            document.add_paragraph("主要不足：")
            for item in narrative["weaknesses"]:
                document.add_paragraph(item, style="List Bullet")

        document.add_heading("第二章　各评审维度得分分析", level=1)
        table = document.add_table(rows=1, cols=5)
        table.style = "Table Grid"
        for idx, text in enumerate(["评审维度", "满分", "AI得分", "失分", "得分率(%)"]):
            table.rows[0].cells[idx].text = text
        for dim in det.get("dimensions") or []:
            row = table.add_row().cells
            row[0].text = str(dim.get("name") or "")
            row[1].text = str(dim.get("max_score") if dim.get("max_score") is not None else "")
            row[2].text = str(dim.get("ai_score") if dim.get("ai_score") is not None else "")
            row[3].text = str(dim.get("loss") if dim.get("loss") is not None else "")
            row[4].text = str(dim.get("score_rate") if dim.get("score_rate") is not None else "")
            if dim.get("analysis"):
                document.add_paragraph(f"{dim.get('name')}：{dim.get('analysis')}")

        document.add_heading("第三章　主要失分问题", level=1)
        issues = det.get("major_issues") or []
        if not issues:
            document.add_paragraph("本次已评分项中暂无显著失分问题。")
        else:
            for issue in issues:
                document.add_heading(
                    f"{issue.get('index')}. {issue.get('item_name')}（失分 {issue.get('loss')}）",
                    level=2,
                )
                document.add_paragraph(
                    f"维度：{issue.get('dimension')}　满分：{issue.get('max_score')}　AI得分：{issue.get('ai_score')}"
                )
                document.add_paragraph(f"主要失分原因：{issue.get('main_reason') or '信息不足'}")

        document.add_heading("第四章　逐项补强建议", level=1)
        improvements = det.get("improvement_priorities") or []
        if not improvements:
            document.add_paragraph("暂无重点改进清单。")
        else:
            for idx, item in enumerate(improvements, start=1):
                document.add_heading(
                    f"{idx}. [{item.get('priority')}] {item.get('item_name')}",
                    level=2,
                )
                document.add_paragraph(f"评审情况：{item.get('problem') or '-'}")
                document.add_paragraph(f"建议措施：{item.get('actions') or '-'}")
                loss = item.get("loss")
                status = item.get("suggestion_status_label") or item.get("suggestion_status")
                document.add_paragraph(f"对应失分：{loss if loss is not None else '待复核'}　补强建议状态：{status}")

        document.add_heading("第五章　综合评价与后续建议", level=1)
        document.add_paragraph(f"整体表现：{assessment.get('overall_performance') or '-'}")
        document.add_paragraph(f"主要短板：{assessment.get('key_gaps') or '-'}")
        document.add_paragraph(f"后续重点：{assessment.get('next_focus') or '-'}")
        document.add_paragraph(narrative.get("closing_note") or DISCLAIMER_TEXT)

    @staticmethod
    def _safe_filename(name: str) -> str:
        cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "").strip())
        return cleaned[:60] or "project"


report_export_service = ReportExportService()
