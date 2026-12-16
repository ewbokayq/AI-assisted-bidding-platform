from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.evidence import _serialize_candidate
from app.core.database import get_db
from app.models.project import Project
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile
from app.services.evidence_rerank_service import evidence_rerank_service
from app.services.vector_index_service import vector_index_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/vector", tags=["vector"])


@router.post("/index/project/{project_id}")
def index_project_bid_chunks(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    bid_files = db.query(UploadedFile).filter(UploadedFile.project_id == project_id, UploadedFile.file_type == "bid").all()
    if not bid_files:
        return error_response("请先上传投标文件", code=400, status_code=400)

    try:
        indexed_count = vector_index_service.index_project_bid_chunks(db, project_id)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(str(exc), code=500, status_code=500)

    return success_response({"project_id": project_id, "indexed_count": indexed_count})


@router.post("/search/score-item/{score_item_id}")
def search_score_item_vector(score_item_id: int, db: Session = Depends(get_db)):
    score_item = db.query(ScoreItem).filter(ScoreItem.id == score_item_id).first()
    if not score_item:
        return error_response("评分项不存在", code=404, status_code=404)

    bid_files = (
        db.query(UploadedFile)
        .filter(UploadedFile.project_id == score_item.project_id, UploadedFile.file_type == "bid")
        .all()
    )
    if not bid_files:
        return error_response("请先上传投标文件", code=400, status_code=400)

    try:
        results = evidence_rerank_service.search_score_item_evidence(
            db,
            score_item,
            [item.id for item in bid_files],
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(str(exc), code=500, status_code=500)
    return success_response(results)


@router.post("/search/project/{project_id}")
def search_project_vector(project_id: int, use_reranker: bool = True, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    score_items = (
        db.query(ScoreItem)
        .filter(ScoreItem.project_id == project_id, ScoreItem.live_clause())
        .order_by(ScoreItem.item_index.asc())
        .all()
    )
    if not score_items:
        return error_response("请先提取评分项", code=400, status_code=400)

    bid_files = db.query(UploadedFile).filter(UploadedFile.project_id == project_id, UploadedFile.file_type == "bid").all()
    if not bid_files:
        return error_response("请先上传投标文件", code=400, status_code=400)

    if not use_reranker:
        return error_response("请使用 Reranker 精排检索（use_reranker=true）", code=400, status_code=400)

    bid_file_ids = [item.id for item in bid_files]
    try:
        saved, stats = evidence_rerank_service.run_project_rerank(db, project_id, score_items, bid_file_ids)
    except ValueError as exc:
        db.rollback()
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        db.rollback()
        return error_response(str(exc), code=500, status_code=500)

    message = "success" if saved else "未找到明显匹配证据"
    return success_response(
        {
            "total": stats["total"],
            "valid_count": stats["valid"],
            "items": [_serialize_candidate(db, item) for item in saved],
        },
        message=message,
    )
