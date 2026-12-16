import logging
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services.evaluation_workflow_service import evaluation_workflow_service
from app.services.report_export_service import report_export_service
from app.utils.response import error_response


router = APIRouter(prefix="/api/reports", tags=["reports"])
logger = logging.getLogger(__name__)


def _parse_id_list(value: str | None) -> list[int]:
    if not value:
        return []
    ids = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        ids.append(int(part))
    return ids


def _resolve_selection_hash(
    project_id: int,
    selection_hash: str | None,
    tender_file_ids: str | None,
    bid_file_ids: str | None,
) -> str | None:
    if selection_hash:
        return selection_hash
    tender_ids = _parse_id_list(tender_file_ids)
    bid_ids = _parse_id_list(bid_file_ids)
    if tender_ids and bid_ids:
        return evaluation_workflow_service.compute_selection_hash(project_id, tender_ids, bid_ids)
    return None


def _file_response(path: Path, download_name: str) -> FileResponse:
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if path.suffix == ".xlsx"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    encoded_name = quote(download_name)
    return FileResponse(
        path=path,
        media_type=media_type,
        filename=download_name,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )


@router.get("/project/{project_id}/excel")
def export_project_excel(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    history_run_id: int | None = Query(None, description="历史评标执行 ID"),
    db: Session = Depends(get_db),
):
    resolved_hash = None
    if not history_run_id:
        resolved_hash = _resolve_selection_hash(
            project_id,
            selection_hash,
            tender_file_ids,
            bid_file_ids,
        )
        if not resolved_hash:
            return error_response(
                "请先选择招标文件和投标文件后再导出报告",
                code=400,
                status_code=400,
            )
    try:
        output_path = report_export_service.export_excel(
            db,
            project_id,
            selection_hash=resolved_hash,
            history_run_id=history_run_id,
        )
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if message == "项目不存在" else 400
        return error_response(message, code=status_code, status_code=status_code)
    except Exception as exc:
        logger.exception(
            "Excel 导出失败：project_id=%s selection_hash=%s history_run_id=%s",
            project_id,
            resolved_hash,
            history_run_id,
        )
        return error_response(f"Excel 评分表生成失败：{exc}", code=500, status_code=500)

    return _file_response(output_path, output_path.name)


@router.get("/project/{project_id}/word")
def export_project_word(
    project_id: int,
    tender_file_ids: str | None = Query(None, description="逗号分隔的招标文件 ID"),
    bid_file_ids: str | None = Query(None, description="逗号分隔的投标文件 ID"),
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    history_run_id: int | None = Query(None, description="历史评标执行 ID"),
    db: Session = Depends(get_db),
):
    resolved_hash = None
    if not history_run_id:
        resolved_hash = _resolve_selection_hash(
            project_id,
            selection_hash,
            tender_file_ids,
            bid_file_ids,
        )
        if not resolved_hash:
            return error_response(
                "请先选择招标文件和投标文件后再导出报告",
                code=400,
                status_code=400,
            )
    try:
        output_path = report_export_service.export_word(
            db,
            project_id,
            selection_hash=resolved_hash,
            history_run_id=history_run_id,
        )
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if message == "项目不存在" else 400
        return error_response(message, code=status_code, status_code=status_code)
    except Exception as exc:
        logger.exception(
            "Word 导出失败：project_id=%s selection_hash=%s history_run_id=%s",
            project_id,
            resolved_hash,
            history_run_id,
        )
        return error_response(f"Word 评标报告生成失败：{exc}", code=500, status_code=500)

    return _file_response(output_path, output_path.name)
