from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.ai_score_result import AIScoreResult
from app.models.score_item import ScoreItem
from app.schemas.ai_score_result import AIScoreConfirmRequest, AIScoreResultOut
from app.services.ai_scoring_service import ai_scoring_service
from app.services.tender_aspect_policy import aspect_id_from_tender_file_id
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/ai-scoring", tags=["ai-scoring"])


@router.post("/score/project/{project_id}")
def score_project(project_id: int, db: Session = Depends(get_db)):
    try:
        result = ai_scoring_service.score_project(db, project_id)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(f"AI评分失败：{exc}", code=500, status_code=500)

    items = [_serialize_result(db, item) for item in result["items"]]
    return success_response(
        {
            "total": len(items),
            "items": items,
            "failed_items": result["failed_items"],
            "success_count": result["success_count"],
            "failed_count": result["failed_count"],
            "pending_count": result["pending_count"],
            "no_evidence_count": result["no_evidence_count"],
        },
        message=(
            "success"
            if not result["failed_items"]
            else f"部分失败，需人工处理：成功 {result.get('success_count', 0)} 项，失败 {result.get('failed_count', 0)} 项"
        ),
    )


@router.post("/score/item/{score_item_id}")
def score_item(score_item_id: int, db: Session = Depends(get_db)):
    try:
        result = ai_scoring_service.score_item(db, score_item_id)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    except Exception as exc:
        return error_response(f"AI评分失败：{exc}", code=500, status_code=500)
    return success_response(_serialize_result(db, result))


@router.get("/project/{project_id}")
def get_project_score_results(project_id: int, db: Session = Depends(get_db)):
    results = (
        db.query(AIScoreResult)
        .filter(AIScoreResult.project_id == project_id)
        .order_by(AIScoreResult.id.asc())
        .all()
    )
    return success_response([_serialize_result(db, item) for item in results])


@router.put("/result/{result_id}/confirm")
def confirm_score_result(result_id: int, payload: AIScoreConfirmRequest, db: Session = Depends(get_db)):
    try:
        result = ai_scoring_service.confirm_result(
            db=db,
            result_id=result_id,
            final_score=payload.final_score,
            review_status=payload.review_status,
            reviewer_comment=payload.reviewer_comment,
        )
    except ValueError as exc:
        status_code = 404 if str(exc) == "AI评分结果不存在" else 400
        return error_response(str(exc), code=status_code, status_code=status_code)
    return success_response(_serialize_result(db, result))


def _serialize_result(db: Session, result: AIScoreResult) -> dict:
    data = AIScoreResultOut.model_validate(result).model_dump(mode="json")
    score_item = db.query(ScoreItem).filter(ScoreItem.id == result.score_item_id).first()
    tender_file_id = score_item.file_id if score_item else None
    data["tender_file_id"] = tender_file_id
    data["aspect_id"] = aspect_id_from_tender_file_id(tender_file_id) if tender_file_id else None
    data["aspect_name"] = result.category
    return data
