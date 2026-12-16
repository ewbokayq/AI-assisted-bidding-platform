from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile
from app.services.evidence_rerank_service import evidence_rerank_service
from app.services.reranker_service import reranker_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/reranker", tags=["reranker"])


@router.post("/test/score-item/{score_item_id}")
def test_score_item_reranker(score_item_id: int, db: Session = Depends(get_db)):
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
        bid_file_ids = [item.id for item in bid_files]
        vector_results = evidence_rerank_service.recall_score_item_candidates(
            db,
            score_item,
            bid_file_ids,
            top_k=20,
        )
        query = evidence_rerank_service.build_score_item_query(score_item, include_category=False)
        reranked_results = reranker_service.rerank(query, vector_results, top_k=5)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(str(exc), code=500, status_code=500)

    return success_response(
        {
            "score_item_id": score_item_id,
            "query": query,
            "total_recalled": len(vector_results),
            "items": reranked_results,
        }
    )
