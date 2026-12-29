"""Normalize physical Word/PDF tables while keeping original row and page references."""

import re
from decimal import Decimal

from openpyxl.utils.cell import range_boundaries

from app.services.excel_score_hierarchy import column_role, is_summary_label, parse_score_bounds


HIERARCHY_WORDS = ("项目", "分类", "类别", "因素", "维度", "指标", "一级", "二级", "三级")
NON_HIERARCHY_WORDS = ("分值", "满分", "得分", "评分标准", "评分细则", "备注", "说明")


def _role(text: str) -> str:
    label = re.sub(r"\s+|[（(]分[）)]", "", text)
    if label in {"评分因素名称", "评价因素", "评审子项", "评分子项", "评分项", "评审因素", "评审项", "指标", "评审指标", "评分指标", "要素", "项目名称"}:
        return "element"
    if label in {"分数值", "最高得分", "得分上限", "分值范围", "配分"}:
        return "score"
    if label in {"评分规则", "计分标准", "打分标准", "评分办法", "评分依据", "评分描述", "标准"}:
        return "content"
    if label in {"评分方面", "评审分类", "评分维度", "评审部分"}:
        return "project"
    if label in {"证明材料", "佐证材料", "材料要求", "提供材料"}:
        return "evidence"
    return column_role(label)


def _grid(table: dict) -> list[list[str]]:
    if table.get("raw_rows"):
        rows = [[str(cell.get("value") or "").strip() for cell in row["cells"]]
                for row in table["raw_rows"]]
    else:
        # pdfplumber artifacts (also previously parsed files) use sparse body cells.
        rows = [list(header) for header in table.get("headers", [])]
        for body in table.get("rows", []):
            while len(rows) < body["row_index"]:
                rows.append([""] * len(rows[0]))
            for cell in body["cells"]:
                rows[body["row_index"] - 1][cell["col_index"] - 1] = cell["value"]
    width = max(map(len, rows), default=0)
    for row in rows:
        row.extend([""] * (width - len(row)))
    return rows


def _header(values: list[str]) -> bool:
    roles = {_role(value) for value in values if value} - {"other"}
    return bool(roles & {"content", "score"}) and len(roles) >= 2


def prepare_rows(table: dict) -> list[dict]:
    raw_rows = table.get("raw_rows") or []
    if not raw_rows:
        return []
    headers = [str(cell.get("value") or "") for cell in raw_rows[0].get("cells") or []]
    hierarchy_columns = {index for index, header in enumerate(headers) if
                         any(word in header for word in HIERARCHY_WORDS) and
                         not any(word in header for word in NON_HIERARCHY_WORDS)}
    if table.get("roles"):
        hierarchy_columns = {i for i, role in enumerate(table["roles"]) if role in {"project", "element"}}
    inherited = dict(table.get("inherited", {}))
    rows = []
    for row in raw_rows[1:]:
        cells = row.get("cells") or []
        values = [str(cell.get("value") or "").strip() for cell in cells]
        if values == headers or not any(values):
            continue
        inferred = {}
        for index in sorted(hierarchy_columns):
            if index >= len(values):
                continue
            if values[index]:
                inherited[index] = values[index]
                for lower in hierarchy_columns:
                    if lower > index:
                        inherited.pop(lower, None)
            elif inherited.get(index):
                inferred[str(index + 1)] = inherited[index]
        row.update(source_row=row.get("row_index"), inferred_parent_columns=inferred)
        rows.append(row)
    table["last_labels"] = inherited
    return rows


def _append_fragment(row: dict, values: list[str], table: dict, index: int):
    for cell, text in zip(row["cells"], values):
        if text and text != cell["value"]:
            cell["value"] = (cell["value"] + "\n" + text).strip()
    row["end"] = f"[{table['table_id']} 第{index}行]"
    row["end_page"] = table.get("page_no")


def normalize_score_tables(tables: list[dict]) -> list[dict]:
    """Ignore repeated headings and combine fragments only at compatible boundaries."""
    result = []
    previous = None
    for table in tables:
        grid = _grid(table)
        if not grid:
            previous = None
            continue
        page = table.get("page_no")
        width = len(grid[0])
        spans = []
        for merge in table.get("merged_cells", []):
            x, y, right, bottom = range_boundaries(merge["range"])
            spans.append((x, y, right, bottom))
            for line in grid[y - 1:bottom]:
                for col in range(x - 1, right):
                    line[col] = merge["value"]
        start = next((i for i, row in enumerate(grid[:5]) if _header(row)), None)
        adjacent = previous and len(previous["roles"]) == width and (
            (page and previous.get("page_no") == page - 1) or
            (not page and table.get("position_order") == previous.get("position_order", -2) + 1)
        )
        if start is None and adjacent:
            # Suppress unrelated tables of the same width, e.g. bills of quantities.
            prior_roles = previous["roles"]
            if prior_roles.count("score") != 1:
                previous = None
                continue
            score = grid[0][prior_roles.index("score")]
            if score and not re.search(r"\d", score):
                previous = None
                continue
            headers = previous["headers"][0]
            start = -1
        elif start is not None:
            headers = grid[start].copy()
            if start + 1 < len(grid) and _header(grid[start + 1]) and grid[start + 1] != headers:
                start += 1
                headers = [lower or upper for lower, upper in zip(grid[start], headers)]
        else:
            # Unusual scoring tables still go through the model with the source layout.
            if not any(re.search(r"评分|评审|满分|分值|分数|得分|\d+\s*分", "".join(r)) for r in grid):
                previous = None
                continue
            headers, start = grid[0], 0

        roles = [_role(cell) for cell in headers]
        score = roles.index("score") if roles.count("score") == 1 else None
        carries = adjacent and previous["roles"] == roles
        # A vertically merged score is one budget shared by its lines, never N copies.
        shared = {i for x, y, right, bottom in spans if score is not None and x == right == score + 1
                  for i in range(y + 1, bottom + 1)}
        rows = [{"row_index": 0, "cells": [{"value": text} for text in headers]}]
        for index, values in enumerate(grid[start + 1:], start + 2):
            if not any(values) or values == headers or _header(values):
                continue
            if any(is_summary_label(v) for v in values):
                continue
            if index in shared and len(rows) > 1:
                _append_fragment(rows[-1], values, table, index)
                continue
            if carries and score is not None and len(rows) == 1 and len(previous["raw_rows"]) > 1:
                prior = previous["raw_rows"][-1]
                fragment = all(not v or role in {"content", "score"} for v, role in zip(values, roles))
                if fragment and (not values[score] or not prior["cells"][score]["value"]):
                    _append_fragment(prior, values, table, index)
                    continue
            rows.append({"row_index": index, "cells": [{"value": v} for v in values]})
        current = dict(table, headers=[headers], roles=roles, raw_rows=rows)
        if carries:
            current["inherited"] = previous["last_labels"]
        current["prepared"] = prepare_rows(current)
        if len(rows) > 1:
            result.append(current)
        previous = current
    return result


def direct_rule(table: dict, row: dict) -> dict | None:
    """Read unambiguous columns literally. Leave uncertain layouts to the model."""
    roles = table.get("roles") or []
    if roles.count("score") != 1 or "content" not in roles:
        return None
    values = [cell["value"] for cell in row["cells"]]
    score = re.sub(r"\s+", "", values[roles.index("score")])
    if re.fullmatch(r"\d+(?:\.\d+)?分?", score):
        lower, upper = Decimal(0), Decimal(score.rstrip("分"))
    elif re.fullmatch(r"-?\d+(?:\.\d+)?[-~～—至到]-?\d+(?:\.\d+)?分?", score):
        lower, upper = parse_score_bounds(score)
    else:
        return None
    criteria = [v for v, r in zip(values, roles) if r == "content" and v]
    if not criteria or upper < 0 or upper == lower == 0:
        return None
    labels = []
    for i, role in enumerate(roles):
        if role in {"project", "element"}:
            value = values[i] or row["inferred_parent_columns"].get(str(i + 1))
            if value and value not in labels:
                labels.append(value)
    if len(criteria) > 1 and criteria[0] not in labels:
        labels.append(criteria[0])
    evidence = "；".join(v for v, r in zip(values, roles) if r == "evidence" and v)
    return {
        "item_name": labels[-1] if labels else criteria[0][:80],
        "aspect_name": labels[0] if len(labels) > 1 else "评分标准",
        "parent_path": labels[1:-1],
        "source_row": row["source_row"],
        "max_score": float(upper),
        "ai_reason": f"score_min={lower};score_max={upper}",
        "evidence_required": evidence,
    }
