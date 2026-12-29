"""Compare our submission and a winner against one common tender."""
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy.orm import Session, load_only

from app.core.database import get_db
from app.models import EvaluationHistoryRun as Run
from app.schemas.evaluation import EvaluationModelSelection
from app.services.comparison_service import submit_comparison
from app.utils.response import success_response
from app.workflow.lifecycle import COMPARISON_PREFIX

router = APIRouter(prefix="/api/projects/{project_id}/comparisons", tags=["comparisons"])
FileGroup = Annotated[list[PositiveInt], Field(min_length=1)]


class ComparisonRequest(BaseModel):
    tender: FileGroup
    ours: FileGroup
    winner: FileGroup
    model_selection: EvaluationModelSelection | None = None


def _runs(db, project_id):
    return db.query(Run).filter(Run.project_id == project_id, Run.selection_hash.startswith(COMPARISON_PREFIX))


def _brief(run):
    return {
        "id": run.id, "status": run.status, "started_at": run.started_at,
        "progress": run.progress_percent, "message": run.error_message or run.phase_message,
        **json.loads(run.summary_json),
    }


@router.post("")
def start(project_id: int, body: ComparisonRequest, db: Session = Depends(get_db)):
    try:
        run = submit_comparison(db, project_id, **body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return success_response(_brief(run))


@router.get("")
def history(project_id: int, db: Session = Depends(get_db)):
    runs = _runs(db, project_id).options(load_only(
        Run.id, Run.status, Run.started_at, Run.progress_percent, Run.error_message, Run.phase_message, Run.summary_json,
    )).order_by(Run.id.desc())
    return success_response([_brief(run) for run in runs])


@router.get("/{run_id}")
def detail(project_id: int, run_id: int, db: Session = Depends(get_db)):
    run = _runs(db, project_id).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(404, "对标记录不存在")
    return success_response({**_brief(run), **json.loads(run.results_snapshot_json or "{}")})


@router.get("/{run_id}/excel")
def export(project_id: int, run_id: int, db: Session = Depends(get_db)):
    from io import BytesIO

    from fastapi.responses import Response
    from xlsxwriter import Workbook

    record = detail(project_id, run_id, db)["data"]
    if not record.get("rows") or record["status"] not in {"completed", "partial_failed", "failed"}:
        raise HTTPException(409, "暂无可导出的对标明细")
    output = BytesIO()
    names = {f["id"]: f["name"] for group in record["files"].values() for f in group}

    def location(hit):
        if not hit:
            return "未核实"
        page = hit.get("page_start")
        end = hit.get("page_end")
        pages = (f"第{page}–{end}页" if end and end != page else f"第{page}页") if page else ""
        return " ".join(filter(None, [names[hit["file_id"]], pages, hit.get("title_path")]))

    # All document and model text is literal, including leading '=' and URLs.
    with Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as book:
        header = book.add_format({"bold": True, "bg_color": "#172B44", "font_color": "white"})
        body = book.add_format({"text_wrap": True, "valign": "top"})
        overview = book.add_worksheet("综合评审")
        overview.set_column(0, 0, 17)
        overview.set_column(1, 1, 94)
        info = [("对标记录", f"#{run_id} · {record['model']} · {record['message']}")]
        for key, label in (("tender", "招标文件"), ("ours", "我方标书"), ("winner", "中标方标书")):
            info.append((label, "、".join(f["name"] for f in record["files"][key])))
        info.extend([("综合评审", record.get("summary", "尚未完成")), ("提取提示", "\n".join(record["warnings"]) or "无"),
                     ("核查说明", "AI 分析仅供复盘。待核实不等于没有响应，分析不代表实际得分或中标原因。")])
        for n, (title, value) in enumerate(info):
            overview.write(n, 0, title, header)
            overview.write(n, 1, value, body)
            overview.set_row(n, 220 if title == "综合评审" else 50)
        sheet = book.add_worksheet("逐项对标")
        sheet.freeze_panes(1, 2)
        sheet.set_column(0, 13, 32)
        sheet.set_column(0, 0, 8)
        sheet.write_row(0, 0, ["序号", "评分项", "满分", "招标来源", "规则与要求", "我方来源", "我方原文",
                               "我方分析", "中标方来源", "中标方原文", "中标方分析", "对标结论", "差距", "行动建议"], header)
        for n, row in enumerate(record["rows"], 1):
            cells = [n, row["name"], row["max_score"], location(row), row["source"] or row["rule"]]
            for role in ("ours", "winner"):
                hit = row[role] or {}
                cells.extend([location(hit), hit.get("quote"), hit.get("assessment")])
            sheet.write_row(n, 0, cells + [row["verdict"], row["gap"], row["action"]], body)
            sheet.set_row(n, 126)
        sheet.autofilter(0, 0, len(record["rows"]), 13)
    return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="comparison-{run_id}.xlsx"', "Cache-Control": "no-store"})
