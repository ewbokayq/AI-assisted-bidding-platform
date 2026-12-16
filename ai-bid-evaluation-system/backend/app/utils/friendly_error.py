FRIENDLY_WORKFLOW_ERROR = "当前流程状态异常，请点击重置流程状态后重新执行。"

_DB_ERROR_PATTERNS = (
    "duplicate entry",
    "foreign key constraint",
    "staledataerror",
    "integrityerror",
    "uq_evaluation_tasks",
    "cannot add or update a child row",
    "cannot delete or update a parent row",
)


def is_database_or_state_error(text: str) -> bool:
    lowered = (text or "").lower()
    return any(pattern in lowered for pattern in _DB_ERROR_PATTERNS)


def to_friendly_message(
    error: Exception | str,
    *,
    default: str | None = None,
) -> tuple[str, str]:
    """返回 (用户友好提示, 技术详情)。"""
    detail = str(error or "").strip()
    if not detail:
        return default or "操作失败，请稍后重试", ""
    # Project deletion is independent of evaluation workflow health.
    lowered = detail.lower()
    if any(
        token in detail
        for token in ("删除项目", "项目删除", "残留文件", "评标任务正在停止")
    ) or "delete project" in lowered:
        return detail, detail
    if is_database_or_state_error(detail):
        return FRIENDLY_WORKFLOW_ERROR, detail
    if default:
        return default, detail
    return detail, detail
