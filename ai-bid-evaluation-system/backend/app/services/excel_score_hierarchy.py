"""Recover Excel score-tree leaves, ranges, and summary-row exclusion."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_RANGE_RE = re.compile(
    r"(?P<a>-?\d+(?:\.\d+)?)\s*分?\s*[-~～—至到]\s*(?P<b>-?\d+(?:\.\d+)?)\s*分?"
)
_SINGLE_RE = re.compile(r"(?P<a>-?\d+(?:\.\d+)?)\s*分")
_ANNOTATION_RE = re.compile(
    r"[（(]\s*-?\d+(?:\.\d+)?(?:\s*[-~～—至到]\s*-?\d+(?:\.\d+)?)?\s*分?\s*[）)]\s*$"
)
_SUMMARY_RE = re.compile(
    r"^(?:合计|总计|小计|总分|总得分|合计分)(?:\s*[:：].*)?$"
)


def column_role(header: str | None) -> str:
    """Map a header to project / element / content / score. Content is the only scoreable leaf."""
    segments = [part for part in re.split(r"[/／]", re.sub(r"\s+", "", header or "")) if part]
    roles = [_column_role_segment(part) for part in segments]
    for role in reversed(roles):
        if role != "other":
            return role
    return "other"


def _column_role_segment(text: str) -> str:
    """Match a single header cell. A longer title such as 评分标准表 is not a content column."""
    if not text:
        return "other"

    def matches(words: tuple[str, ...]) -> bool:
        return any(text == word or text.endswith(word) for word in words)

    if matches(("分值", "满分", "最高分", "分数", "得分区间")) and "内容" not in text and "标准" not in text:
        return "score"
    if matches(("评审内容", "评分内容", "评分标准", "评审标准", "评分细则", "评审细则", "评分说明")):
        return "content"
    if matches(("评审要素", "评分要素", "评分因素", "二级项目")):
        return "element"
    if text in {"项目", "一级项目", "评审项目"} or (text.endswith("项目") and "内容" not in text):
        return "project"
    if matches(("分类", "类别", "层级")):
        return "project"
    return "other"


def parse_score_policy(rule_text: str | None, min_score: Decimal | None, max_score: Decimal | None) -> dict:
    """Allowed bands or step size stated by the rule. Empty when the text does not constrain the step."""
    text = rule_text or ""
    step_match = re.search(r"(?:以|按)\s*(?P<step>\d+(?:\.\d+)?)\s*分(?:为)?级差", text)
    if step_match and min_score is not None and max_score is not None:
        step = _decimal(step_match.group("step"))
        if step > 0 and max_score - min_score <= step * 10000:
            values = []
            current = min_score
            while current <= max_score + step / Decimal("100"):
                values.append(current)
                current += step
            return {"score_step": float(step), "allowed_scores": [float(item) for item in values]}
    if min_score is None or max_score is None:
        return {"score_step": None, "allowed_scores": None}
    found = []
    for match in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)分", text):
        value = _decimal(match.group(1))
        if min_score <= value <= max_score:
            found.append(value)
    unique = sorted(set(found))
    if len(unique) >= 2:
        return {"score_step": None, "allowed_scores": [float(item) for item in unique]}
    return {"score_step": None, "allowed_scores": None}


def snap_score(value: Decimal, *, lower: Decimal, upper: Decimal, allowed: list[Decimal] | None) -> Decimal:
    if value < lower:
        value = lower
    if value > upper:
        value = upper
    if not allowed:
        return value.quantize(Decimal("0.01"))
    nearest = min(allowed, key=lambda item: (abs(item - value), item))
    return nearest.quantize(Decimal("0.01"))


def parse_score_bounds(text: str | None) -> tuple[Decimal, Decimal] | None:
    """Return (min, max). Upper bound is max even when it is 0 or the range is negative."""
    raw = (text or "").strip().replace(" ", "")
    if not raw:
        return None
    match = _RANGE_RE.search(raw)
    if match:
        left = _decimal(match.group("a"))
        right = _decimal(match.group("b"))
        return (min(left, right), max(left, right))
    single = _SINGLE_RE.search(raw)
    if single and _RANGE_RE.search(raw) is None:
        value = _decimal(single.group("a"))
        return (value, value)
    return None


def score_column_bounds(score_cell: str, rule: str) -> tuple[Decimal, Decimal] | None:
    """A single full-mark cell is an upper bound, not a requirement to award full marks."""
    cell = re.sub(r"\s+", "", score_cell or "")
    if not re.fullmatch(r"(?:满分|最高分)?[:：]?\d+(?:\.\d+)?分?", cell):
        return parse_score_bounds(cell) or parse_score_bounds(rule)
    upper = Decimal(re.search(r"\d+(?:\.\d+)?", cell).group())
    text = re.sub(r"\s+", "", rule or "")
    minimum = re.search(r"(?:最低(?:得分|分值|分)|得分下限)(?:为|是|[:：])?(-?\d+(?:\.\d+)?)", text)
    if not minimum:
        minimum = re.search(r"最低(?:为|是|[:：])?(-?\d+(?:\.\d+)?)分", text)
    if minimum:
        return Decimal(minimum.group(1)), upper
    for match in re.finditer(r"(-?\d+(?:\.\d+)?)分?[-~～—至到](-?\d+(?:\.\d+)?)分", text):
        if Decimal(match.group(2)) == upper:
            return Decimal(match.group(1)), upper
    return Decimal(0), upper


def strip_score_annotation(text: str | None) -> str:
    value = (text or "").strip()
    return _ANNOTATION_RE.sub("", value).strip()


def is_summary_label(text: str | None) -> bool:
    """True only when the cell itself is a total/subtotal label, not a rule that mentions 合计."""
    value = strip_score_annotation(text or "")
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"[:：].*$", "", value)
    value = re.sub(r"-?\d+(?:\.\d+)?(?:\s*[-~～—至到]\s*-?\d+(?:\.\d+)?)?分?$", "", value)
    if not value or len(value) > 8:
        return False
    return bool(_SUMMARY_RE.match(value))


def is_summary_row(*, labels: list[str], leaf_text: str, rule_text: str) -> bool:
    candidates = [leaf_text, rule_text, *labels]
    short_labels = [strip_score_annotation(item) for item in candidates if item and len(strip_score_annotation(item)) <= 12]
    if not short_labels:
        return False
    # A long scoring sentence that merely contains “合计” stays.
    if len(strip_score_annotation(rule_text or leaf_text)) > 20 and not any(
        is_summary_label(item) and len(strip_score_annotation(item)) <= 6 for item in (leaf_text, *labels[:1])
    ):
        return False
    return any(is_summary_label(item) for item in candidates)


def refine_score_items(items: list[dict]) -> list[dict]:
    """One merged scoring anchor yields one leaf. Category rows stay non-scoring."""
    prepared: list[dict] = []
    seen_keys: set[str] = set()
    for item in items:
        labels = [str(part).strip() for part in (item.get("hierarchy_labels") or []) if str(part).strip()]
        leaf = str(item.get("item_name") or "").strip()
        rule = str(item.get("rule_text") or "").strip()
        score_raw = str(item.get("score_raw") or "").strip()
        leaf_key = str(item.get("leaf_key") or "")
        if leaf_key and leaf_key in seen_keys:
            continue
        if is_summary_row(labels=labels, leaf_text=leaf, rule_text=rule or leaf):
            continue
        if leaf_key:
            seen_keys.add(leaf_key)
        if item.get("is_leaf") is False:
            copied = dict(item)
            copied["is_leaf"] = False
            copied["max_score"] = 0
            copied["min_score"] = None
            structured = dict(copied.get("structured_json") or {})
            structured["is_leaf"] = False
            structured["max_score"] = 0
            copied["structured_json"] = structured
            prepared.append(copied)
            continue
        parent_path = []
        for label in labels:
            name = strip_score_annotation(label)
            if name:
                parent_path.append(name)
        leaf_name = strip_score_annotation(leaf) or leaf
        if parent_path and parent_path[-1] == leaf_name and not rule:
            parent_path = parent_path[:-1]
        bounds = score_column_bounds(score_raw, rule)
        copied = dict(item)
        copied["item_name"] = leaf_name or leaf or "未命名评分项"
        copied["parent_path"] = parent_path
        copied["is_leaf"] = True
        copied["level"] = len(parent_path) + 1
        if bounds is not None:
            copied["min_score"] = float(bounds[0])
            copied["max_score"] = float(bounds[1])
        structured = dict(copied.get("structured_json") or {})
        structured.update(
            {
                "parent_path": parent_path,
                "hierarchy_nodes": item.get("hierarchy_nodes") or structured.get("hierarchy_nodes") or [],
                "is_leaf": True,
                "leaf_key": leaf_key,
                "level": copied["level"],
                "min_score": copied.get("min_score"),
                "max_score": copied.get("max_score"),
                "score_raw": score_raw,
            }
        )
        copied["structured_json"] = structured
        prepared.append(copied)
    return prepared


def rollup_score_tree(nodes: list[dict]) -> None:
    """Only roll up complete groups. An explicit zero counts, a pending item does not."""
    from app.services.score_policy import public_result

    for node in nodes:
        children = node.get("children") or []
        if children:
            rollup_score_tree(children)
            node["min_score"] = f"{sum(_min_bound(child) for child in children):.2f}"
            node["max_score"] = f"{sum(_number(child.get('max_score')) for child in children):.2f}"
            values = [child.get("suggested_score") for child in children]
            node["suggested_score"] = (
                f"{sum(_number(value) for value in values):.2f}"
                if all(value not in (None, "") for value in values) else None
            )
            title = node.get("title") or node.get("item_name") or "评分规则"
            node["label"] = f"{title}（最低{node['min_score']}，最高{node['max_score']}）"
            continue
        result = node.get("ai_score_result") or node
        node["suggested_score"] = public_result(result).get("suggested_score")


def _min_bound(node: dict) -> float:
    if node.get("min_score") not in (None, ""):
        return _number(node.get("min_score"))
    return _number(node.get("max_score"))


def _number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _decimal(value: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return Decimal("0")
