"""Read an explicit model decision. Never infer a score from arbitrary numbers in the answer."""
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from app.services.score_policy import validate_prediction


_FIELDS = {
    "suggested_score": ("suggestedScore", "score", "ai_score", "建议分", "AI建议分", "建议得分",
                        "建议评分", "建议分数", "建议分值", "评分", "得分", "最终得分"),
    "score_reason": ("scoreReason", "reason", "rationale", "评分理由", "评分依据", "评分说明",
                     "得分理由", "给分理由", "理由", "依据"),
    "evidence_summary": ("evidenceSummary", "证据摘要"),
    "risk_warning": ("riskWarning", "风险提示"),
    "need_manual_review": ("needManualReview", "需人工复核"),
    "evidence_ids": ("evidenceIds", "证据ID"),
}
_SCORE = re.compile(
    r"(?:建议(?:得分|评分|给分|分值|分数|给出|给|得|分)|最终得分|(?:^|[\n,;。])\s*(?:评分|得分|suggested_score|score))"
    r"\s*(?:为|是|[:=])?\s*([+-]?\d+(?:\.\d+)?)\s*(?:分(?=\s|[,;。!)]|$)|(?=[,;。!\n)]|$))",
    re.I,
)
_REASON = re.compile(r"(?:评分理由|评分依据|评分说明|给分理由|得分理由|理由|依据|score_reason|reason)\s*[:=]\s*", re.I)


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("同一字段重复出现，请只返回一份评分结论")
        result[key] = value
    return result


def _read(text: str, depth=0) -> dict:
    if depth > 3:
        raise ValueError("评分结果嵌套过深")
    text = text.strip().lstrip("\ufeff")
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    if not text or "<think>" in text.lower():
        raise ValueError("未找到最终评分结论")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    if "{" not in text and not text.startswith(('"', '[')):
        return _read_prose(text)
    if not text.startswith(('"', '[')) and '{' in text:
        text = text[text.index('{'):text.rfind('}') + 1]
    try:
        data = json.loads(text, parse_float=Decimal, object_pairs_hook=_unique_fields)
    except json.JSONDecodeError:
        # Only repair punctuation. General-purpose JSON repair can invent missing values.
        text = text.translate(str.maketrans('“”，：', '"",:'))
        text = re.sub(r",\s*([}\]])", r"\1", text)
        data = json.loads(text, parse_float=Decimal, object_pairs_hook=_unique_fields)
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if isinstance(data, str):
        return _read(data, depth + 1)
    if not isinstance(data, dict):
        raise ValueError("请为本条规则输出唯一的评分对象")
    result = {}
    for field, aliases in _FIELDS.items():
        values = [data[key] for key in (field, *aliases) if key in data]
        if len(values) > 1:
            raise ValueError(f"存在多个 {field}，请只保留一个")
        if values:
            result[field] = values[0]
    if "suggested_score" not in result:
        nested = [data[key] for key in ("result", "data", "answer", "评分结果") if key in data]
        if len(nested) == 1:
            value = nested[0]
            return _read(value if isinstance(value, str) else json.dumps(value, default=str), depth + 1)
    return result


def _read_prose(text: str) -> dict:
    text = unicodedata.normalize("NFKC", text).replace("**", "").replace("`", "")
    matches = list(_SCORE.finditer(text))
    if len(matches) != 1:
        raise ValueError("建议分缺失或不唯一")
    match = matches[0]
    if re.match(r"[\s,]*(?:或(?:者)?|至|到|[~-])\s*\d", text[match.end():]):
        raise ValueError("建议分不唯一，请给出一个明确分值")
    rest = (text[:match.start()] + " " + text[match.end():]).strip(" ,。;\n")
    reason = _REASON.split(rest, maxsplit=1)[-1].strip()
    return {"suggested_score": match.group(1), "score_reason": reason}


def parse_decision(raw: str, lower: Decimal, upper: Decimal, valid_ids: set[int]) -> dict:
    try:
        result = _read(raw)
    except (json.JSONDecodeError, RecursionError, TypeError, AttributeError, InvalidOperation) as exc:
        raise ValueError("返回格式无法识别，请输出单个完整的 JSON 评分对象") from exc
    score = result.get("suggested_score")
    if isinstance(score, str):
        score = unicodedata.normalize("NFKC", score).strip().removesuffix("分").strip()
        if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", score):
            raise ValueError("建议分必须是单个有效数字")
        result["suggested_score"] = score
    result["suggested_score"] = validate_prediction(result, lower, upper)
    reason = result.get("score_reason")
    if (not isinstance(reason, str) or len(re.findall(r"[一-鿿a-zA-Z]", reason)) < 4
            or reason.strip(" 。.").lower() in {"符合要求", "符合条件", "建议得分", "未提供理由", "无法判断", "null", "none"}
            or re.fullmatch(r"(?:本项|该项)?(?:满分|最高分|最低分|总分|得分|建议分)(?:为|是)?\s*[\d. ]+分?[。.!]?", reason.strip())):
        raise ValueError("请说明证据中的具体事实、对应的评分条件及给分理由")
    result["score_reason"] = reason.strip()
    for key in ("evidence_summary", "risk_warning"):
        value = result.get(key)
        result[key] = value.strip() if isinstance(value, str) else ""
    cited = result.get("evidence_ids")
    if cited is not None and not isinstance(cited, list):
        cited = [cited]
    refs = set(str(item) for item in (cited or []))
    refs.update(re.findall(r"证据\s*ID\s*[:：#]?\s*(\d+)", reason + " " + result["evidence_summary"], re.I))
    if not refs.issubset({str(item) for item in valid_ids}):
        raise ValueError("引用了未提供的证据 ID，请仅使用本项的候选证据")
    result["need_manual_review"] = str(result.get("need_manual_review", False)).lower() not in {"false", "0", "否"}
    return result
