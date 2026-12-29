"""Project ownership, compatible with existing installations and their backups."""
from typing import Literal

from sqlalchemy import case, func, select

from app.models import Project, EvaluationHistoryRun
from app.workflow.lifecycle import COMPARISON_PREFIX

ProjectType = Literal["evaluation", "comparison"]
ComparisonRole = Literal["tender", "ours", "winner"]

# The offline installer does not allow schema upgrades. Store a versioned header
# with the project, not in the browser or a second, unbacked-up directory.
# Plain legacy remarks remain unchanged. Escape user input starting with a header.
_COMPARE = "\x1eai-bid:v1:C\x1f"
_ESCAPED = "\x1eai-bid:v1:E\x1f"


def encode_remark(project_type: ProjectType, remark: str | None = None) -> str | None:
    if project_type == "comparison":
        return _COMPARE + (remark or "")
    if remark and remark.startswith((_COMPARE, _ESCAPED)):
        return _ESCAPED + remark
    return remark


def project_type(project: Project) -> ProjectType:
    return "comparison" if (project.remark or "").startswith(_COMPARE) else "evaluation"


def visible_remark(project: Project) -> str | None:
    value = project.remark
    if value and value.startswith((_COMPARE, _ESCAPED)):
        return value[len(_COMPARE):] or None
    return value


# Compare bytes, including control characters, even under MySQL's default
# case/accent-insensitive text collation. Keep SQL search off the header.
_header = func.hex(func.substr(func.coalesce(Project.remark, ""), 1, len(_COMPARE)))
is_comparison = _header == _COMPARE.encode().hex().upper()
searchable_remark = case(
    (is_comparison | (_header == _ESCAPED.encode().hex().upper()), func.substr(Project.remark, len(_COMPARE) + 1)),
    else_=Project.remark,
)
has_comparison_history = (
    select(EvaluationHistoryRun.id)
    .where(EvaluationHistoryRun.project_id == Project.id,
           EvaluationHistoryRun.selection_hash.startswith(COMPARISON_PREFIX)).exists()
)


def comparison_role(saved_filename: str) -> ComparisonRole | None:
    # Only the server generates the storage name. The user's filename is never a role.
    prefix, _, _ = saved_filename.partition("-")
    return prefix if prefix in ("tender", "ours", "winner") else None
