"""Extract source-linked score rules from Word/PDF tables and verify model fallback."""

import json
import logging
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.services.llm_client import llm_client
from app.services.excel_score_hierarchy import score_column_bounds
from app.services.score_table_layout import direct_rule, normalize_score_tables, prepare_rows

logger = logging.getLogger(__name__)


def _parse_model_rules(raw: str) -> tuple[list, list]:
    """Accept the documented object or a direct array without hiding malformed output."""
    parsed = json.loads(raw)
    if isinstance(parsed, list):
        return parsed, []
    if not isinstance(parsed, dict):
        raise ValueError(f"顶层 JSON 类型为 {type(parsed).__name__}，应为对象或数组")
    rules = parsed.get("score_items")
    if not isinstance(rules, list):
        raise ValueError(f"score_items 类型为 {type(rules).__name__}，应为数组")
    ignored = parsed.get("ignored_rows", [])
    if not isinstance(ignored, list):
        raise ValueError(f"ignored_rows 类型为 {type(ignored).__name__}，应为数组")
    return rules, ignored


def load_score_tables(json_path: str, *, source_path: str | None = None) -> list[dict]:
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    if source_path and Path(source_path).suffix.lower() == ".pdf" and not payload.get("table_geometry"):
        # Older caches and external parser markdown lack the original cell geometry.
        from app.utils.pdf_text_parser import parse_pdf_text_and_tables
        try:
            payload = parse_pdf_text_and_tables(Path(source_path))
        except Exception as exc:
            logger.warning("未能读取 PDF 原生表格，使用已解析正文：%s", type(exc).__name__)
    if payload.get("parser") not in {"python-docx", "pymupdf_pdfplumber"}:
        return []
    return normalize_score_tables(payload.get("tables") or [])


def _add_source(rule: dict, table: dict, table_id: str, row: dict):
    text = "；".join(str(cell["value"]).strip() for cell in row["cells"] if cell.get("value"))
    anchor = f"[{table_id} 第{row['source_row']}行]"
    if row.get("end"):
        anchor += "至" + row["end"]
    rule.update(score_rule=text, source_text=f"{anchor} {text}", source_table_id=table_id,
                source_page_start=table.get("page_no"), source_page_end=row.get("end_page") or table.get("page_no"))


def extract_score_tables(tables: list[dict]) -> tuple[list[dict], list[str]]:
    items: list[dict] = []
    warnings: list[str] = []
    previous_aspect = ""
    previous_category = ""
    previous_tail: list[dict] = []
    for table_index, table in enumerate(tables, start=1):
        table_id = str(table.get("table_id") or f"docx-table-{table_index:03d}")
        rows = table.get("prepared") or prepare_rows(table)
        if not rows:
            warnings.append(f"{table_id}：没有可提取的数据行")
            continue
        context = table.get("context_before") or []
        table_items: list[dict] = []
        pending = []
        for row in rows:
            rule = direct_rule(table, row)
            if rule is None:
                pending.append(row)
                continue
            rule["category"] = rule["aspect_name"][:65]
            _add_source(rule, table, table_id, row)
            table_items.append(rule)
        accounted: set[int] = set()
        seen_items: set[tuple[int, str, Decimal]] = set()
        for offset in range(0, len(pending), 12):
            batch = pending[offset:offset + 12]
            source = {int(row["source_row"]): row for row in batch if isinstance(row.get("source_row"), int)}
            prompt_data = {"table_id": table_id, "table_title": table.get("title"),
                           "preceding_paragraphs": context, "header": (table.get("raw_rows") or [None])[0],
                           "merged_cells": (table.get("merged_cells") or [])[:40],
                           "previous_table_tail": previous_tail if offset == 0 else pending[max(0, offset - 2):offset],
                           "rows": batch}
            prompt = (
                "识别招标评分表中的评分方面、上级项目路径与可独立计分的最细条目。"
                "上方普通段落只是候选名称，须结合表格语义判断；无法确定时用‘待确认评分方面’。"
                "仅类别/项目列可按语义继承空白，不能继承评分标准、分值或备注。"
                "重复表头、小计和说明不要当作评分条目；父级汇总分与子项不得重复计分。"
                "仅当父级本身明确独立计分时才输出该父级，并设置 independent_parent_score=true。"
                "可累计条件与互斥条件按原文保持，不能编造。每条规则须引用 source_row。"
                "只输出 JSON：{\"score_items\":[{\"aspect_name\":\"\",\"parent_path\":[\"\"],"
                "\"source_row\":2,\"item_name\":\"\",\"max_score\":8,"
                "\"evidence_required\":\"\"}],\"ignored_rows\":[2]}。\n"
                + json.dumps(prompt_data, ensure_ascii=False)
            )
            if len(prompt) > 24000:
                warnings.append(f"{table_id} 第{offset + 1}批内容过长，需人工核对")
                continue
            model_rules = None
            ignored_rows = []
            for attempt in range(2):
                try:
                    raw = llm_client.chat(system_prompt="只依据原文提取评分条目，输出合法 JSON。",
                                          user_prompt=prompt, temperature=0.1, json_mode=True)
                except Exception as exc:
                    detail = f"{type(exc).__name__}"
                    status = re.search(r"HTTP\s*\d+", str(exc))
                    if status:
                        detail += f"，{status.group()}"
                    warnings.append(f"{table_id} 第{offset + 1}批模型 HTTP 调用失败或请求异常（{detail}）")
                    logger.warning("评分表模型请求失败 table_id=%s batch=%s error_type=%s",
                                   table_id, offset + 1, type(exc).__name__)
                    break
                try:
                    candidate_rules, candidate_ignored = _parse_model_rules(raw)
                    if not candidate_rules:
                        raise ValueError("评分条目数组为空")
                except (ValueError, TypeError) as exc:
                    logger.warning("评分表模型返回内容解析失败 table_id=%s batch=%s reason=%s",
                                   table_id, offset + 1, str(exc))
                    if attempt == 1:
                        warnings.append(f"{table_id} 第{offset + 1}批模型返回内容解析失败（{exc}），需人工核对")
                    continue
                model_rules, ignored_rows = candidate_rules, candidate_ignored
                break
            if model_rules is None:
                continue
            for rule_index, rule in enumerate(model_rules, start=1):
                if not isinstance(rule, dict):
                    warnings.append(f"{table_id} 第{offset + 1}批第{rule_index}项类型为{type(rule).__name__}，不是评分规则对象")
                    continue
                if type(rule.get("source_row")) is not int or rule["source_row"] not in source:
                    warnings.append(f"{table_id} 第{offset + 1}批第{rule_index}项来源行无效")
                    continue
                row = source[rule["source_row"]]
                row_text = "；".join(str(cell.get("value") or "").strip()
                                     for cell in row["cells"] if str(cell.get("value") or "").strip())
                try:
                    score = Decimal(str(rule.get("max_score")))
                    if not score.is_finite() or score <= 0:
                        raise ValueError()
                except (InvalidOperation, ValueError, TypeError):
                    warnings.append(f"{table_id} 第{rule['source_row']}行分值不明确")
                    continue
                header_cells = (table.get("raw_rows") or [{}])[0].get("cells") or []
                score_columns = {index for index, cell in enumerate(header_cells)
                                 if any(word in str(cell.get("value") or "")
                                        for word in ("分值", "满分", "最高分", "分数"))}
                if "score" in (table.get("roles") or []):
                    score_columns = {i for i, role in enumerate(table["roles"]) if role == "score"}
                score_text = " ".join(str(cell.get("value") or "") for index, cell in enumerate(row["cells"])
                                      if index in score_columns) if score_columns else row_text
                numeric_tokens = {Decimal(value) for value in re.findall(r"(?<!\d)\d+(?:\.\d+)?(?!\d)", score_text)}
                if not score_columns or not score_text.strip():
                    numeric_tokens = {Decimal(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s*分", row_text)}
                if score not in numeric_tokens:
                    warnings.append(f"{table_id} 第{rule['source_row']}行返回分值与原文数字不一致，需人工核对")
                    continue
                item_name = str(rule.get("item_name") or "").strip()
                if not item_name:
                    warnings.append(f"{table_id} 第{rule['source_row']}行条目名称为空")
                    continue
                identity = (rule["source_row"], item_name, score)
                if identity in seen_items:
                    warnings.append(f"{table_id} 第{rule['source_row']}行模型重复返回同一条目")
                    continue
                seen_items.add(identity)
                aspect = str(rule.get("aspect_name") or "待确认评分方面").strip()[:65]
                if aspect == previous_aspect and previous_category:
                    category = previous_category
                else:
                    category = f"{aspect} [{table_id}]"
                previous_aspect, previous_category = aspect, category
                raw_path = rule.get("parent_path") or []
                if not isinstance(raw_path, list):
                    warnings.append(f"{table_id} 第{rule['source_row']}行上级路径不是数组，需核对层级")
                    raw_path = []
                path = [str(part).strip() for part in raw_path if isinstance(part, str) and part.strip()]
                bounds = score_column_bounds(score_text, row_text) if score_columns and score_text.strip() else None
                lower = bounds[0] if bounds and bounds[1] == score else score_column_bounds(format(score, "f"), row_text)[0]
                rule.update(category=category, parent_path=path, ai_reason=f"score_min={lower};score_max={score}")
                _add_source(rule, table, table_id, row)
                table_items.append(rule)
                accounted.add(rule["source_row"])
            ignored = {value for value in ignored_rows if type(value) is int and value in source}
            missing = set(source) - accounted - ignored
            if missing:
                warnings.append(f"{table_id} 第{','.join(map(str, sorted(missing)))}行未提取，需人工核对")
            if ignored:
                warnings.append(f"{table_id} 有{len(ignored)}行被判定为非独立计分行，请核对")
        parent_titles = {part for item in table_items for part in item.get("parent_path") or []}
        kept_items = []
        for item in table_items:
            if item["source_row"] in accounted and item.get("item_name") in parent_titles and not item.get("independent_parent_score"):
                warnings.append(f"{table_id} 第{item['source_row']}行疑似父级汇总分，未重复计入")
                continue
            kept_items.append(item)
        table_items = kept_items
        if not table_items:
            warnings.append(f"{table_id} 未提取到有效计分规则")
        items.extend(sorted(table_items, key=lambda rule: rule["source_row"]))
        previous_tail = rows[-2:]
    return items, warnings
