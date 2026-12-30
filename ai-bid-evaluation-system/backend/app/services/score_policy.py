"""The only place where model output becomes a countable score."""
from decimal import Decimal, InvalidOperation

FAILED = frozenset({"failed", "error", "parse_failed", "model_failed", "invalid_score"})
PENDING = frozenset({"pending", "need_review", "pending_review", "success_no_evidence", "no_evidence"})
# Legacy no-evidence records used 0 as a database placeholder. Only new, explicit zeros count.
NO_EVIDENCE_ZERO = "no_evidence_zero"


def finite_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def validate_prediction(payload, lower, upper, allowed=None):
    """Model suggestions are continuous within the range. Manual grading retains its bands."""
    if not isinstance(payload, dict):
        raise ValueError("模型未返回评分对象")
    score = finite_decimal(payload.get("suggested_score"))
    if score is None:
        raise ValueError("模型未提供有效的建议分")
    if not lower <= score <= upper:
        raise ValueError(f"建议分超出范围，必须在 {lower} 至 {upper} 分之间")
    if score != score.quantize(Decimal("0.1")):
        raise ValueError("建议分最多保留一位小数，请根据证据重新确定分值")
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
