import re
import shutil
from decimal import Decimal
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.services.excel_score_hierarchy import (
    column_role,
    parse_score_bounds,
    parse_score_policy,
    refine_score_items,
    score_column_bounds,
    strip_score_annotation,
)
from app.services.header_mapping_engine import header_mapping_engine


class ExcelStructureParser:
    HEADER_HINT_WORDS = ("评分", "评审", "分值", "得分", "满分", "权重", "条款", "标准", "材料")

    def parse(self, excel_path: str | Path) -> list[dict]:
        path = Path(excel_path)
        workbook = self._load_compatible_workbook(path)
        items: list[dict] = []
        for sheet in workbook.worksheets:
            items.extend(self._parse_sheet(sheet))
        return items

    def parse_tables(self, excel_path: str | Path, *, source_file_id: int | None = None) -> list[dict]:
        path = Path(excel_path)
        workbook = self._load_compatible_workbook(path)
        tables: list[dict] = []
        table_index = 0
        for sheet in workbook.worksheets:
            table_index += 1
            tables.append(
                self._parse_sheet_table(
                    sheet,
                    table_index=table_index,
                    source_file_id=source_file_id,
                )
            )
        return tables

    def _load_compatible_workbook(self, path: Path):
        if path.suffix.lower() == ".xls":
            converter = shutil.which("libreoffice") or shutil.which("soffice")
            if not converter:
                raise ValueError("解析 .xls 需要安装 LibreOffice 以转换为 XLSX")
            with TemporaryDirectory(prefix="ai_bid_xls_") as temp:
                temp_dir = Path(temp)
                result = subprocess.run(
                    [converter, f"-env:UserInstallation={(temp_dir / 'lo_profile').as_uri()}",
                     "--headless", "--convert-to", "xlsx", "--outdir", str(temp_dir), str(path)],
                    capture_output=True, timeout=120, check=False,
                )
                converted = temp_dir / f"{path.stem}.xlsx"
                if result.returncode != 0 or not converted.exists():
                    raise ValueError("XLS 转 XLSX 失败，请检查文件和 LibreOffice")
                return self._load_xlsx_with_formula_check(converted)
        return self._load_xlsx_with_formula_check(path)

    @staticmethod
    def _load_xlsx_with_formula_check(path: Path):
        values = load_workbook(path, data_only=True)
        formulas = load_workbook(path, data_only=False)
        for sheet in formulas.worksheets:
            value_sheet = values[sheet.title]
            for row in sheet:
                for cell in row:
                    if cell.data_type == "f" and value_sheet[cell.coordinate].value is None:
                        raise ValueError(
                            f"Excel 公式缺少缓存计算结果：工作表 {sheet.title} 单元格 {cell.coordinate}；"
                            "请在 Excel 或 LibreOffice 中重新计算并保存"
                        )
        return values

    def _parse_sheet(self, sheet: Worksheet) -> list[dict]:
        if sheet.max_row == 0 or sheet.max_column == 0:
            return []

        merged_map = self._build_merged_map(sheet)
        header_start, header_end = self._detect_header_rows(sheet, merged_map)
        headers = self._build_column_headers(sheet, merged_map, header_start, header_end)
        if not headers:
            return []
        mapping = header_mapping_engine.map_headers([headers[col] for col in sorted(headers)])
        roles = {col: column_role(header) for col, header in headers.items()}
        hierarchy_columns = self._hierarchy_columns(headers, mapping, roles)
        content_columns = [col for col, role in roles.items() if role == "content"]
        score_columns = [col for col, role in roles.items() if role == "score"]

        last_values_by_col: dict[int, str] = {}
        items: list[dict] = []
        header_texts = {text for text in headers.values() if text}
        for row_idx in range(header_end + 1, sheet.max_row + 1):
            row_cells = []
            row_values: dict[int, str] = {}
            own_values: dict[int, str] = {}
            has_non_empty = False
            non_empty_cols: list[int] = []

            for col_idx in range(1, sheet.max_column + 1):
                raw_value, merged_range = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                text = self._normalize_value(raw_value)
                own_values[col_idx] = text
                inherited = False
                if not text and col_idx in hierarchy_columns:
                    text = last_values_by_col.get(col_idx, "")
                    inherited = bool(text)
                if text:
                    has_non_empty = True
                    non_empty_cols.append(col_idx)
                    if col_idx in hierarchy_columns and own_values[col_idx]:
                        last_values_by_col[col_idx] = own_values[col_idx]
                        for later_col in list(last_values_by_col):
                            if later_col > col_idx:
                                last_values_by_col.pop(later_col, None)

                row_values[col_idx] = text
                row_cells.append(
                    {
                        "col_index": col_idx,
                        "coord": f"{self._column_letter(col_idx)}{row_idx}",
                        "header": headers.get(col_idx, ""),
                        "value": text,
                        "inherited": inherited,
                        "merged_range": merged_range,
                        "is_origin": (not inherited) and self._is_merge_origin(merged_range, row_idx, col_idx),
                    }
                )

            own_texts = [value for value in own_values.values() if value]
            if own_texts and header_texts and all(value in header_texts for value in own_texts):
                last_values_by_col.clear()
                continue
            if not has_non_empty:
                continue

            item = self._build_item(
                sheet.title,
                row_idx,
                headers,
                mapping,
                row_values,
                row_cells,
                non_empty_cols,
                self._sheet_merged_ranges(sheet),
                hierarchy_columns=hierarchy_columns,
                scoring_columns=self._scoring_columns(headers, mapping, hierarchy_columns, content_columns),
                content_columns=content_columns,
                score_columns=score_columns,
            )
            if item:
                items.append(item)
        return refine_score_items(items)

    def _hierarchy_columns(
        self,
        headers: dict[int, str],
        mapping: dict[str, dict],
        roles: dict[int, str] | None = None,
    ) -> set[int]:
        roles = roles or {}
        if any(role == "content" for role in roles.values()):
            return {col for col, role in roles.items() if role in {"project", "element"}}
        hierarchy = set()
        content_cols = []
        for col, header in headers.items():
            standard = (mapping.get(header) or {}).get("standard_field")
            if standard in {"category", "sub_category"} or self._looks_like_hierarchy_header(header):
                hierarchy.add(col)
            if standard in {"max_score", "rule_text", "item_name", "evidence_required"}:
                content_cols.append(col)
        if hierarchy:
            return hierarchy
        if content_cols:
            boundary = min(content_cols)
            return {col for col in headers if col < boundary}
        return set()

    def _scoring_columns(
        self,
        headers: dict[int, str],
        mapping: dict[str, dict],
        hierarchy_columns: set[int],
        content_columns: list[int] | None = None,
    ) -> list[int]:
        if content_columns:
            return list(content_columns)
        """Rule/score columns that can start an independent scoring leaf. Category columns never qualify."""
        rule_cols = []
        score_cols = []
        for col, header in headers.items():
            if col in hierarchy_columns:
                continue
            standard = (mapping.get(header) or {}).get("standard_field")
            if standard == "max_score":
                score_cols.append(col)
            elif standard in {"rule_text", "item_name"}:
                rule_cols.append(col)
        if rule_cols or score_cols:
            return sorted(set(rule_cols + score_cols))
        return sorted(col for col in headers if col not in hierarchy_columns)

    @staticmethod
    def _is_merge_origin(merged_range: str | None, row_idx: int, col_idx: int) -> bool:
        if not merged_range:
            return True
        origin = str(merged_range).split(":")[0]
        letters = []
        quotient = col_idx
        while quotient > 0:
            quotient, remainder = divmod(quotient - 1, 26)
            letters.append(chr(65 + remainder))
        coord = f"{''.join(reversed(letters))}{row_idx}"
        return origin == coord

    @staticmethod
    def _looks_like_hierarchy_header(header: str) -> bool:
        text = header or ""
        if any(word in text for word in ("评分标准", "评分内容", "评分说明", "分值", "证明", "得分")):
            return False
        return any(word in text for word in ("分类", "类别", "项目", "层级", "方面"))

    def _parse_sheet_table(
        self,
        sheet: Worksheet,
        *,
        table_index: int,
        source_file_id: int | None = None,
    ) -> dict:
        merged_map = self._build_merged_map(sheet)
        header_start, header_end = self._detect_header_rows(sheet, merged_map)
        headers_by_col = self._build_column_headers(sheet, merged_map, header_start, header_end)
        column_count = max(sheet.max_column or 0, 1)
        header_levels = self._build_header_levels(
            sheet,
            merged_map=merged_map,
            header_start=header_start,
            header_end=header_end,
            column_count=column_count,
        )

        rows: list[dict] = []
        for row_idx in range(header_end + 1, (sheet.max_row or 0) + 1):
            cells = []
            has_value = False
            for col_idx in range(1, column_count + 1):
                raw_value, merged_range = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                value = self._normalize_value(raw_value)
                if value:
                    has_value = True
                header_path = [part for part in (headers_by_col.get(col_idx) or "").split("/") if part]
                cells.append(
                    {
                        "col_index": col_idx,
                        "coordinate": f"{self._column_letter(col_idx)}{row_idx}",
                        "header_path": header_path,
                        "value": value,
                        "merged_range": merged_range,
                        "images": [],
                    }
                )
            if has_value:
                rows.append({"row_index": row_idx, "cells": cells})

        merged_cells = []
        for cell_range in sheet.merged_cells.ranges:
            min_col, min_row, max_col, max_row = (
                cell_range.min_col,
                cell_range.min_row,
                cell_range.max_col,
                cell_range.max_row,
            )
            value = self._normalize_value(sheet.cell(row=min_row, column=min_col).value)
            merged_cells.append(
                {
                    "range": str(cell_range),
                    "value": value,
                }
            )

        title = f"{sheet.title}：{self._sheet_title_from_headers(sheet.title, header_levels)}"
        plain_text = self._build_table_plain_text(title=title, rows=rows)
        markdown_table = self._build_markdown_table(headers_by_col, rows, column_count)

        return {
            "table_id": f"excel-table-{table_index:03d}",
            "source_file_id": source_file_id,
            "source_type": "excel",
            "source_sheet": sheet.title,
            "sheet_name": sheet.title,
            "page_no": table_index,
            "title": title,
            "headers": header_levels,
            "merged_cells": merged_cells,
            "rows": rows,
            "markdown_table": markdown_table,
            "plain_text": plain_text,
            "structure_confidence": "medium",
            "warning": "",
        }

    def _build_item(
        self,
        sheet_name: str,
        row_idx: int,
        headers: dict[int, str],
        header_mapping: dict[str, dict],
        row_values: dict[int, str],
        row_cells: list[dict],
        non_empty_cols: list[int],
        merged_ranges: list[str],
        *,
        hierarchy_columns: set[int] | None = None,
        scoring_columns: list[int] | None = None,
        content_columns: list[int] | None = None,
        score_columns: list[int] | None = None,
    ) -> dict | None:
        raw_row = {headers[col]: row_values[col] for col in row_values if headers.get(col)}
        normalized = self._normalize_row_by_mapping(raw_row, header_mapping)

        item_name = (normalized.get("item_name") or "").strip()
        rule_text = (normalized.get("rule_text") or "").strip()
        category = (normalized.get("category") or "").strip()
        sub_category = (normalized.get("sub_category") or "").strip()
        score_mode = (normalized.get("score_mode") or "").strip()
        score_raw = (normalized.get("max_score") or "").strip()
        evidence_required = (normalized.get("evidence_required") or "").strip()
        objective_raw = (normalized.get("is_objective") or "").strip()

        if not item_name and not rule_text and not score_raw and not category and not any(
            cell.get("value") for cell in row_cells
        ):
            return None

        if content_columns:
            content_text = next((row_values.get(col) or "" for col in content_columns if row_values.get(col)), "")
            if content_text:
                rule_text = content_text
                item_name = content_text
        if score_columns:
            score_text = next((row_values.get(col) or "" for col in score_columns if row_values.get(col)), "")
            if score_text:
                score_raw = score_text
        if not item_name:
            item_name = rule_text or self._pick_first_non_empty(raw_row) or f"{sheet_name}-第{row_idx}行"
        if rule_text and strip_score_annotation(item_name) in {
            strip_score_annotation(category),
            strip_score_annotation(sub_category),
        }:
            item_name = rule_text

        objective = self._infer_objective(score_mode, objective_raw, rule_text)
        cell_by_col = {cell.get("col_index"): cell for cell in row_cells}
        hierarchy_labels = []
        hierarchy_nodes = []
        for col in sorted(hierarchy_columns or []):
            raw_label = row_values.get(col) or ""
            label = strip_score_annotation(raw_label)
            if not label:
                continue
            hierarchy_labels.append(label)
            annotation = parse_score_bounds(raw_label)
            cell = cell_by_col.get(col) or {}
            hierarchy_nodes.append(
                {
                    "name": label,
                    "annotated_min": float(annotation[0]) if annotation else None,
                    "annotated_max": float(annotation[1]) if annotation else None,
                    "anchor": cell.get("merged_range") or cell.get("coord"),
                }
            )
        scoring_origins = []
        for col in scoring_columns or []:
            cell = cell_by_col.get(col) or {}
            if cell.get("value") and cell.get("is_origin"):
                scoring_origins.append(cell.get("merged_range") or cell.get("coord"))
        # A merged scoring block is one unit. Continuation rows are not new leaves.
        if not scoring_origins:
            if not any((cell_by_col.get(col) or {}).get("is_origin") for col in (hierarchy_columns or [])):
                return None
            item_name = hierarchy_labels[-1] if hierarchy_labels else item_name
            return self._category_only_item(
                sheet_name=sheet_name,
                row_idx=row_idx,
                item_name=item_name or "未命名分类",
                hierarchy_labels=hierarchy_labels,
                hierarchy_nodes=hierarchy_nodes,
                raw_row=raw_row,
                merged_ranges=merged_ranges,
                header_mapping=header_mapping,
                row_cells=row_cells,
            )
        # Category annotations are reference only. Leaf bounds come from the score/rule cells.
        bounds = score_column_bounds(score_raw, rule_text)
        if bounds is None and item_name and strip_score_annotation(item_name) == item_name:
            bounds = parse_score_bounds(item_name)
        max_score = float(bounds[1]) if bounds else self._parse_max_score(score_raw, rule_text)
        min_score = float(bounds[0]) if bounds else None
        leaf_key = f"{sheet_name}|{'+'.join(scoring_origins)}"
        source_cell_range = scoring_origins[0] if len(scoring_origins) == 1 else "+".join(scoring_origins)
        mapping_confidence, mapping_status = self._mapping_quality(raw_row, header_mapping)
        structured = self._build_structured_stub(
            max_score=max_score,
            score_mode=score_mode,
            item_name=item_name,
            rule_text=rule_text,
        )
        policy = parse_score_policy(
            rule_text,
            Decimal(str(min_score)) if min_score is not None else None,
            Decimal(str(max_score)) if max_score is not None else None,
        )
        structured["min_score"] = min_score
        structured["parent_path"] = hierarchy_labels
        structured["allowed_scores"] = policy["allowed_scores"]
        structured["score_step"] = policy["score_step"]
        structured["hierarchy_nodes"] = hierarchy_nodes
        structured["is_leaf"] = True
        structured["leaf_key"] = leaf_key

        return {
            "source_file_type": "excel",
            "source_sheet": sheet_name,
            "source_row_index": row_idx,
            "raw_headers": list(raw_row.keys()),
            "raw_row": raw_row,
            "raw_merge_ranges": merged_ranges,
            "item_name": item_name,
            "category": category or "未分类",
            "sub_category": sub_category or None,
            "hierarchy_labels": hierarchy_labels,
            "hierarchy_nodes": hierarchy_nodes,
            "leaf_key": leaf_key,
            "is_leaf": True,
            "score_raw": score_raw,
            "objective": objective,
            "min_score": min_score,
            "max_score": max_score,
            "score_mode": score_mode or ("objective" if objective else "manual_review"),
            "rule_text": rule_text or item_name,
            "evidence_required": evidence_required or "",
            "source_cell_range": source_cell_range,
            "structured_json": structured,
            "header_mapping": header_mapping,
            "mapping_confidence": mapping_confidence,
            "mapping_status": mapping_status,
            "raw_cells": [cell for cell in row_cells if cell["value"]],
        }

    def _category_only_item(
        self,
        *,
        sheet_name: str,
        row_idx: int,
        item_name: str,
        hierarchy_labels: list[str],
        hierarchy_nodes: list[dict],
        raw_row: dict,
        merged_ranges: list[str],
        header_mapping: dict,
        row_cells: list[dict],
    ) -> dict:
        """Classification row. Its annotated score is reference only and is not a ScoreItem."""
        anchor = "+".join(str(node.get("anchor")) for node in hierarchy_nodes if node.get("anchor"))
        structured = {
            "is_leaf": False,
            "parent_path": hierarchy_labels,
            "hierarchy_nodes": hierarchy_nodes,
            "leaf_key": f"{sheet_name}|category|{anchor or row_idx}",
            "max_score": 0,
            "min_score": None,
        }
        return {
            "source_file_type": "excel",
            "source_sheet": sheet_name,
            "source_row_index": row_idx,
            "raw_headers": list(raw_row.keys()),
            "raw_row": raw_row,
            "raw_merge_ranges": merged_ranges,
            "item_name": item_name,
            "category": hierarchy_labels[0] if hierarchy_labels else item_name,
            "sub_category": None,
            "hierarchy_labels": hierarchy_labels,
            "hierarchy_nodes": hierarchy_nodes,
            "leaf_key": structured["leaf_key"],
            "is_leaf": False,
            "score_raw": "",
            "objective": False,
            "min_score": None,
            "max_score": 0,
            "score_mode": "category",
            "rule_text": "",
            "evidence_required": "",
            "source_cell_range": anchor or f"A{row_idx}",
            "structured_json": structured,
            "header_mapping": header_mapping,
            "mapping_confidence": 1,
            "mapping_status": "category_only",
            "raw_cells": [cell for cell in row_cells if cell.get("value")],
        }

    def _detect_header_rows(self, sheet: Worksheet, merged_map: dict) -> tuple[int, int]:
        candidates: list[tuple[int, int]] = []
        max_probe = min(sheet.max_row, 10)
        for row_idx in range(1, max_probe + 1):
            row_text: list[str] = []
            for col_idx in range(1, sheet.max_column + 1):
                value, _ = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                text = self._normalize_value(value)
                if text:
                    row_text.append(text)
            if not row_text:
                continue
            keyword_hits = sum(
                1
                for text in row_text
                if any(keyword in text for keyword in self.HEADER_HINT_WORDS)
            )
            candidates.append((row_idx, keyword_hits))

        if not candidates:
            return 1, 1

        header_start = 1
        for row_idx, hits in candidates:
            if hits >= 2:
                header_start = row_idx
                break

        header_end = header_start
        for row_idx in range(header_start + 1, min(header_start + 3, sheet.max_row) + 1):
            row_text = []
            for col_idx in range(1, sheet.max_column + 1):
                value, _ = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                text = self._normalize_value(value)
                if text:
                    row_text.append(text)
            if not row_text:
                continue
            keyword_hits = sum(
                1
                for text in row_text
                if any(keyword in text for keyword in self.HEADER_HINT_WORDS)
            )
            if keyword_hits >= 2:
                header_end = row_idx
            else:
                break
        return header_start, header_end

    def _build_column_headers(
        self,
        sheet: Worksheet,
        merged_map: dict,
        header_start: int,
        header_end: int,
    ) -> dict[int, str]:
        headers: dict[int, str] = {}
        for col_idx in range(1, sheet.max_column + 1):
            parts: list[str] = []
            for row_idx in range(header_start, header_end + 1):
                value, _ = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                text = self._normalize_value(value)
                if text and text not in parts:
                    parts.append(text)
            header = "/".join(parts).strip("/")
            if not header:
                header = f"列{col_idx}"
            headers[col_idx] = header
        return headers

    def _build_header_levels(
        self,
        sheet: Worksheet,
        *,
        merged_map: dict[tuple[int, int], tuple[Any, str]],
        header_start: int,
        header_end: int,
        column_count: int,
    ) -> list[list[str]]:
        levels: list[list[str]] = []
        for row_idx in range(header_start, header_end + 1):
            level: list[str] = []
            for col_idx in range(1, column_count + 1):
                value, _ = self._resolve_cell_value(sheet, merged_map, row_idx, col_idx)
                level.append(self._normalize_value(value))
            if any(level):
                levels.append(level)
        return levels

    def _build_merged_map(self, sheet: Worksheet) -> dict[tuple[int, int], tuple[Any, str]]:
        merged_map: dict[tuple[int, int], tuple[Any, str]] = {}
        for merged_range in sheet.merged_cells.ranges:
            min_col, min_row, max_col, max_row = (
                merged_range.min_col,
                merged_range.min_row,
                merged_range.max_col,
                merged_range.max_row,
            )
            top_left_value = sheet.cell(row=min_row, column=min_col).value
            coord = str(merged_range)
            for row in range(min_row, max_row + 1):
                for col in range(min_col, max_col + 1):
                    merged_map[(row, col)] = (top_left_value, coord)
        return merged_map

    def _resolve_cell_value(
        self,
        sheet: Worksheet,
        merged_map: dict[tuple[int, int], tuple[Any, str]],
        row_idx: int,
        col_idx: int,
    ) -> tuple[Any, str | None]:
        if (row_idx, col_idx) in merged_map:
            value, coord = merged_map[(row_idx, col_idx)]
            return value, coord
        cell = sheet.cell(row=row_idx, column=col_idx)
        return cell.value, None

    def _normalize_row_by_mapping(self, raw_row: dict[str, str], mapping: dict[str, dict]) -> dict[str, str]:
        result: dict[str, str] = {}
        for header, value in raw_row.items():
            meta = mapping.get(header) or {}
            standard = meta.get("standard_field")
            if not standard or value is None:
                continue
            text = str(value).strip()
            if not text:
                continue
            if standard in {"rule_text", "evidence_required"} and result.get(standard):
                result[standard] = f"{result[standard]}；{text}"
            else:
                result.setdefault(standard, text)
        return result

    def _parse_max_score(self, score_raw: str, rule_text: str) -> float:
        score = self._extract_first_number(score_raw)
        if score is not None:
            return score
        numbers = self._extract_numbers(rule_text)
        if not numbers:
            return 0.0
        return max(numbers)

    def _infer_objective(self, score_mode: str, objective_raw: str, rule_text: str) -> bool:
        haystack = f"{score_mode} {objective_raw} {rule_text}".lower()
        if "客观" in haystack:
            return True
        if "主观" in haystack or "人工" in haystack or "评委" in haystack:
            return False
        return False

    def _to_range(self, row_idx: int, cols: list[int]) -> str:
        if not cols:
            return f"A{row_idx}"
        min_col = min(cols)
        max_col = max(cols)
        return f"{self._column_letter(min_col)}{row_idx}:{self._column_letter(max_col)}{row_idx}"

    def _normalize_value(self, value: Any) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return " ".join(text.split())

    def _extract_first_number(self, text: str) -> float | None:
        numbers = self._extract_numbers(text)
        if not numbers:
            return None
        return numbers[0]

    def _extract_numbers(self, text: str) -> list[float]:
        if not text:
            return []
        return [float(item) for item in re.findall(r"-?\d+(?:\.\d+)?", text)]

    def _pick_first_non_empty(self, row_map: dict[str, str]) -> str:
        for _, value in row_map.items():
            if value and str(value).strip():
                return str(value).strip()
        return ""

    def _mapping_quality(self, raw_row: dict[str, str], mapping: dict[str, dict]) -> tuple[float, str]:
        scores = []
        for header in raw_row:
            meta = mapping.get(header) or {}
            if meta.get("standard_field"):
                scores.append(float(meta.get("confidence") or 0))
        if not scores:
            return 0.0, "need_review"
        confidence = round(sum(scores) / len(scores), 4)
        return confidence, ("auto_mapped" if confidence >= 0.75 else "need_review")

    def _build_structured_stub(self, *, max_score: float, score_mode: str, item_name: str, rule_text: str) -> dict:
        return {
            "score_mode": score_mode or "text_rule",
            "max_score": max_score,
            "item_name": item_name,
            "raw_rule": rule_text,
            "levels": [],
            "deductions": [],
            "bonuses": [],
        }

    def _sheet_merged_ranges(self, sheet: Worksheet) -> list[str]:
        return [str(cell_range) for cell_range in sheet.merged_cells.ranges]

    def _column_letter(self, col_idx: int) -> str:
        quotient = col_idx
        letters = []
        while quotient > 0:
            quotient, remainder = divmod(quotient - 1, 26)
            letters.append(chr(65 + remainder))
        return "".join(reversed(letters))

    def _sheet_title_from_headers(self, sheet_name: str, header_levels: list[list[str]]) -> str:
        if header_levels and header_levels[0]:
            first = next((cell for cell in header_levels[0] if cell), "")
            if first:
                return first
        return f"{sheet_name} 表格"

    def _build_table_plain_text(self, *, title: str, rows: list[dict]) -> str:
        lines = [f"表格：{title}"]
        for row in rows:
            lines.append(f"第{row['row_index']}行：")
            for cell in row.get("cells") or []:
                value = self._normalize_value(cell.get("value"))
                if not value:
                    continue
                header_path = cell.get("header_path") or []
                field = " > ".join(header_path) if header_path else f"列{cell.get('col_index')}"
                lines.append(f"{field}：{value}")
        return "\n".join(lines).strip()

    def _build_markdown_table(self, headers_by_col: dict[int, str], rows: list[dict], column_count: int) -> str:
        headers = [headers_by_col.get(col_idx, f"列{col_idx}") for col_idx in range(1, column_count + 1)]
        if not headers:
            return ""
        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
        for row in rows:
            by_col = {cell.get("col_index"): self._normalize_value(cell.get("value")) for cell in row.get("cells") or []}
            values = [by_col.get(col_idx, "") for col_idx in range(1, column_count + 1)]
            lines.append("| " + " | ".join(value.replace("|", "\\|") for value in values) + " |")
        return "\n".join(lines)


excel_structure_parser = ExcelStructureParser()
