"""The only place where model output becomes a countable score."""
from decimal import Decimal, InvalidOperation

FAILED = frozenset({"failed", "error", "parse_failed", "model_failed", "invalid_score"})
PENDING = frozenset({"pending", "need_review", "pending_review", "success_no_evidence", "no_evidence"})


def finite_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def validate_prediction(payload, lower, upper, allowed):
    if not isinstance(payload, dict):
        raise ValueError("模型未返回评分对象")
    score = finite_decimal(payload.get("suggested_score"))
    if score is None:
        raise ValueError("模型未提供有效的建议分")
    if not lower <= score <= upper or (allowed and score not in allowed):
        raise ValueError("建议分超出范围或不符合评分档位")
    if score != score.quantize(Decimal("0.01")):
        raise ValueError("建议分超出数据库支持的两位小数精度")
    return score


def classify(result):
    """Also handles historical placeholders in snapshots and old export formats."""
    status = str(result.get("score_status") or "").lower()
    if status in FAILED:
        return "failed", None
    score = finite_decimal(result.get("suggested_score"))
    if status in PENDING or score is None:
        return "pending", None
    return "scored", score


def public_result(result):
    if classify(result)[0] != "scored":
        return {**result, "suggested_score": None, "need_manual_review": True}
    return result
