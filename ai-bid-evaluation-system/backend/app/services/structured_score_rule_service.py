import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.score_item import ScoreItem
from app.models.structured_score_rule import StructuredScoreRule
from app.models.uploaded_file import UploadedFile
from app.services.excel_structure_parser import excel_structure_parser
from app.services.rule_structure_engine import rule_structure_engine
from app.utils.json_utils import json_dumps_safe

EXCEL_EXTENSIONS = {".xlsx", ".xlsm", ".xltx", ".xltm", ".xls"}


class StructuredScoreRuleService:
    def extract_file_rules(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> list[StructuredScoreRule]:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")
        if uploaded_file.project_id != project_id:
            raise ValueError("项目与文件不匹配")

        ext = (uploaded_file.file_ext or Path(uploaded_file.file_path).suffix or "").lower()
        if ext in EXCEL_EXTENSIONS:
            source_path = Path(uploaded_file.file_path)
            if not source_path.exists():
                raise ValueError("源文件不存在")

            parsed_items = excel_structure_parser.parse(source_path)
            if not parsed_items:
                raise ValueError("未从 Excel 中识别到评分规则行")
            return self._save_parsed_rows(
                db,
                project_id,
                file_id,
                parsed_items,
                source_file_type="excel",
                selection_hash=selection_hash,
                evaluation_task_id=evaluation_task_id,
            )

        # 非 Excel 文件：使用已提取的评分项归一化入库
        score_item_query = db.query(ScoreItem).filter(
            ScoreItem.project_id == project_id,
            ScoreItem.file_id == file_id,
            ScoreItem.live_clause(),
        )
        if selection_hash:
            score_item_query = score_item_query.filter(ScoreItem.selection_hash == selection_hash)
        score_items = score_item_query.order_by(ScoreItem.item_index.asc()).all()
        if not score_items:
            raise ValueError("非Excel文件暂无可归一化评分规则，请先执行评分规则提取")
        return self.sync_from_score_items(
            db,
            project_id,
            file_id,
            score_items,
            source_file_type="pdf" if ext == ".pdf" else "doc",
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
        )

    def list_file_rules(
        self,
        db: Session,
        file_id: int,
        *,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> list[StructuredScoreRule]:
        query = db.query(StructuredScoreRule).filter(StructuredScoreRule.file_id == file_id)
        if selection_hash:
            query = query.filter(StructuredScoreRule.selection_hash == selection_hash)
        if evaluation_task_id:
            query = query.filter(StructuredScoreRule.evaluation_task_id == evaluation_task_id)
        return query.order_by(StructuredScoreRule.source_sheet.asc(), StructuredScoreRule.source_row_index.asc()).all()

    def get_rule(self, db: Session, rule_id: int) -> StructuredScoreRule | None:
        return db.query(StructuredScoreRule).filter(StructuredScoreRule.id == rule_id).first()

    def update_rule(self, db: Session, rule_id: int, payload: dict) -> StructuredScoreRule:
        row = self.get_rule(db, rule_id)
        if not row:
            raise ValueError("结构化评分规则不存在")

        for key in (
            "item_name",
            "category",
            "sub_category",
            "score_mode",
            "rule_text",
            "evidence_required",
            "correction_note",
            "mapping_status",
        ):
            if key in payload and payload[key] is not None:
                setattr(row, key, str(payload[key]).strip())

        if "is_objective" in payload and payload["is_objective"] is not None:
            row.is_objective = bool(payload["is_objective"])
        if "max_score" in payload and payload["max_score"] is not None:
            row.max_score = self._to_decimal(payload["max_score"])
        if "structured_json" in payload and payload["structured_json"] is not None:
            row.structured_json = self._normalize_structured_json(payload["structured_json"])
        if row.mapping_status != "manual_confirmed":
            row.mapping_status = "manual_confirmed"

        db.commit()
        db.refresh(row)
        return row

    def sync_from_score_items(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        score_items: list[ScoreItem],
        *,
        source_file_type: str,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> list[StructuredScoreRule]:
        parsed_rows: list[dict] = []
        for index, item in enumerate(score_items, start=1):
            structured = rule_structure_engine.parse(item.score_rule, item.max_score)
            source_match = re.match(r"^\[((?:docx|pdf)-table-\d+) 第(\d+)行\]", item.source_text or "")
            parsed_rows.append(
                {
                    "source_file_type": source_file_type,
                    "source_sheet": source_match.group(1) if source_match else "llm_extract",
                    "source_row_index": int(source_match.group(2)) if source_match else index,
                    "source_cell_range": None,
                    "raw_headers": ["category", "item_name", "max_score", "score_rule", "evidence_required"],
                    "raw_row": {
                        "category": item.category or "",
                        "item_name": item.item_name or "",
                        "max_score": str(item.max_score or 0),
                        "score_rule": item.score_rule or "",
                        "evidence_required": item.evidence_required or "",
                    },
                    "raw_merge_ranges": [],
                    "item_name": item.item_name,
                    "category": item.category,
                    "sub_category": None,
                    "max_score": float(item.max_score or 0),
                    "score_mode": (structured or {}).get("score_mode") or "text_rule",
                    "rule_text": item.score_rule or "",
                    "evidence_required": item.evidence_required or "",
                    "objective": False,
                    "structured_json": structured,
                    "header_mapping": {
                        "category": {"standard_field": "category", "confidence": 1, "strategy": "source", "status": "auto_mapped"},
                        "item_name": {"standard_field": "item_name", "confidence": 1, "strategy": "source", "status": "auto_mapped"},
                        "max_score": {"standard_field": "max_score", "confidence": 1, "strategy": "source", "status": "auto_mapped"},
                        "score_rule": {"standard_field": "rule_text", "confidence": 1, "strategy": "source", "status": "auto_mapped"},
                        "evidence_required": {"standard_field": "evidence_required", "confidence": 1, "strategy": "source", "status": "auto_mapped"},
                    },
                    "mapping_confidence": 1.0,
                    "mapping_status": "auto_mapped",
                }
            )
        return self._save_parsed_rows(
            db,
            project_id,
            file_id,
            parsed_rows,
            source_file_type=source_file_type,
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
        )

    def _save_parsed_rows(
        self,
        db: Session,
        project_id: int,
        file_id: int,
        parsed_items: list[dict],
        *,
        source_file_type: str,
        selection_hash: str | None = None,
        evaluation_task_id: int | None = None,
    ) -> list[StructuredScoreRule]:
        delete_query = db.query(StructuredScoreRule).filter(StructuredScoreRule.file_id == file_id)
        if selection_hash:
            delete_query = delete_query.filter(StructuredScoreRule.selection_hash == selection_hash)
        delete_query.delete(synchronize_session=False)

        rows: list[StructuredScoreRule] = []
        for item in parsed_items:
            structured = item.get("structured_json")
            if not structured:
                structured = rule_structure_engine.parse(item.get("rule_text"), item.get("max_score"))
            row = StructuredScoreRule(
                project_id=project_id,
                file_id=file_id,
                evaluation_task_id=evaluation_task_id,
                selection_hash=selection_hash,
                legacy_sheet_name=item.get("source_sheet"),
                legacy_row_index=int(item.get("source_row_index") or 0),
                legacy_score_type=(item.get("score_mode") or "").strip() or None,
                legacy_objective=bool(item.get("objective")),
                legacy_source_cells_json=json_dumps_safe(item.get("raw_cells") or []),
                legacy_is_corrected=False,
                source_file_type=item.get("source_file_type") or source_file_type,
                source_sheet=item.get("source_sheet"),
                source_row_index=int(item.get("source_row_index") or 0),
                source_cell_range=item.get("source_cell_range"),
                raw_headers_json=json_dumps_safe(item.get("raw_headers") or []),
                raw_row_json=json_dumps_safe(item.get("raw_row") or {}),
                raw_merge_ranges_json=json_dumps_safe(item.get("raw_merge_ranges") or []),
                item_name=((item.get("item_name") or "").strip() or "未命名评分项")[:500],
                category=(item.get("category") or "").strip() or None,
                sub_category=(item.get("sub_category") or "").strip() or None,
                max_score=self._to_decimal(item.get("max_score")),
                score_mode=(item.get("score_mode") or "").strip() or "text_rule",
                rule_text=item.get("rule_text") or "",
                evidence_required=item.get("evidence_required") or "",
                is_objective=bool(item.get("objective")),
                structured_json=json_dumps_safe(structured),
                mapping_confidence=self._to_decimal(item.get("mapping_confidence"), quantize="0.0001"),
                mapping_status=item.get("mapping_status") or "auto_mapped",
                header_mapping_json=json_dumps_safe(item.get("header_mapping") or {}),
                correction_note=None,
            )
            db.add(row)
            rows.append(row)

        db.commit()
        for row in rows:
            db.refresh(row)
        return rows

    def _normalize_structured_json(self, value) -> str:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return "{}"
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"structured_json 不是合法 JSON：{exc}") from exc
            return json_dumps_safe(parsed)
        return json_dumps_safe(value)

    def _to_decimal(self, value, *, quantize: str = "0.01") -> Decimal:
        try:
            return Decimal(str(value or 0)).quantize(Decimal(quantize))
        except (InvalidOperation, ValueError):
            return Decimal("0").quantize(Decimal(quantize))


structured_score_rule_service = StructuredScoreRuleService()
