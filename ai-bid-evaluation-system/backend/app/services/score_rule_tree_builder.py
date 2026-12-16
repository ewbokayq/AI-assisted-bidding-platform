import re
from decimal import Decimal

from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.schemas.score_item import ScoreItemOut
from app.schemas.score_rule_node import ScoreRuleNodeOut
from app.services.tender_aspect_policy import aspect_id_from_tender_file_id


def build_rule_tree(nodes: list[ScoreRuleNode]) -> list[dict]:
    node_map = {}
    roots = []
    for node in nodes:
        data = ScoreRuleNodeOut.model_validate(node).model_dump(mode="json")
        data["source_file_id"] = node.file_id
        data["tender_file_id"] = node.file_id
        data["aspect_id"] = aspect_id_from_tender_file_id(node.file_id)
        data["children"] = []
        _attach_bounds(data)
        data["label"] = format_node_label(data)
        node_map[node.id] = data

    for node in nodes:
        data = node_map[node.id]
        if node.parent_id and node.parent_id in node_map:
            node_map[node.parent_id]["children"].append(data)
        else:
            roots.append(data)

    for root in roots:
        _refresh_aspect_labels(root)
    return roots


def build_tree_from_score_items(items: list[ScoreItem]) -> list[dict]:
    """Fallback tree: one top-level aspect per tender file_id (never merge by name alone)."""
    aspects: dict[int, dict] = {}
    for item in items:
        file_id = item.file_id
        aspect_name = item.category or "其他"
        if file_id not in aspects:
            aspects[file_id] = {
                "id": aspect_id_from_tender_file_id(file_id),
                "node_type": "category",
                "category": aspect_name,
                "title": aspect_name,
                "file_id": file_id,
                "source_file_id": file_id,
                "tender_file_id": file_id,
                "aspect_id": aspect_id_from_tender_file_id(file_id),
                "max_score": Decimal("0"),
                "children": [],
                "label": aspect_name,
            }
        child = ScoreItemOut.model_validate(item).model_dump(mode="json")
        child.update(
            {
                "node_type": "item",
                "title": item.item_name,
                "source_file_id": item.file_id,
                "tender_file_id": item.file_id,
                "aspect_id": aspect_id_from_tender_file_id(item.file_id),
                "children": [],
                "label": format_node_label(
                    {
                        "title": item.item_name,
                        "max_score": str(item.max_score),
                        "node_type": "item",
                    }
                ),
            }
        )
        aspects[file_id]["children"].append(child)
        aspects[file_id]["max_score"] += Decimal(str(item.max_score or 0))

    roots = list(aspects.values())
    for root in roots:
        root["max_score"] = f"{Decimal(root['max_score']):.2f}"
        _refresh_aspect_labels(root)
    return roots


def format_node_label(node: dict) -> str:
    title = node.get("title") or node.get("item_name") or "评分规则"
    min_score = node.get("min_score")
    max_score = node.get("max_score")
    if min_score not in (None, "") and max_score not in (None, ""):
        return f"{title}（最低{min_score}，最高{max_score}）"
    if node.get("node_type") == "category":
        if max_score and str(max_score) not in {"0", "0.00", "0.0"}:
            return f"{title}（满分{max_score}分）"
        return title
    if not max_score or str(max_score) in {"0", "0.00"}:
        return title
    return f"{title}（{max_score}分）"


def _attach_bounds(data: dict) -> None:
    matched = re.search(
        r"score_min=(-?\d+(?:\.\d+)?);score_max=(-?\d+(?:\.\d+)?)",
        data.get("source_text") or "",
    )
    if not matched:
        return
    data["min_score"] = matched.group(1)
    data["max_score"] = matched.group(2)


def _refresh_aspect_labels(node: dict) -> None:
    node["label"] = format_node_label(node)
    for child in node.get("children") or []:
        _refresh_aspect_labels(child)
