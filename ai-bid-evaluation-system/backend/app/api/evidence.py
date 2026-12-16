from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.document_chunk import DocumentChunk
from app.models.evidence_candidate import EvidenceCandidate
from app.models.project import Project
from app.models.score_item import ScoreItem
from app.models.uploaded_file import UploadedFile
from app.schemas.evidence_candidate import EvidenceCandidateOut
from app.services.evidence_search_service import evidence_search_service
from app.utils.response import error_response, success_response


router = APIRouter(prefix="/api/evidence", tags=["evidence"])


@router.post("/search/project/{project_id}")
def search_project_evidence(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        return error_response("项目不存在", code=404, status_code=404)

    try:
        candidates = evidence_search_service.search_project(db, project_id)
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    data = [_serialize_candidate(db, item) for item in candidates]
    message = "success" if data else "未找到明显匹配证据"
    return success_response({"total": len(data), "items": data}, message=message)


@router.post("/search/score-item/{score_item_id}")
def search_score_item_evidence(score_item_id: int, db: Session = Depends(get_db)):
    try:
        candidates = evidence_search_service.search_score_item(db, score_item_id)
    except ValueError as exc:
        status_code = 404 if str(exc) == "评分项不存在" else 400
        return error_response(str(exc), code=status_code, status_code=status_code)
    data = [_serialize_candidate(db, item) for item in candidates]
    message = "success" if data else "未找到明显匹配证据"
    return success_response({"total": len(data), "items": data}, message=message)


@router.get("/project/{project_id}")
def get_project_evidence(
    project_id: int,
    selection_hash: str | None = Query(None, description="当前文件组合 selection_hash"),
    evaluation_task_id: int | None = Query(None, description="当前评标任务 ID"),
    db: Session = Depends(get_db),
):
    # 防止历史累计污染：证据结果必须限定到当前文件组合（selection_hash）或当前任务（evaluation_task_id）
    if not selection_hash and not evaluation_task_id:
        return error_response(
            "必须提供 selection_hash 或 evaluation_task_id",
            code=400,
            status_code=400,
        )

    query = db.query(EvidenceCandidate).filter(EvidenceCandidate.project_id == project_id)
    if selection_hash:
        query = query.filter(EvidenceCandidate.selection_hash == selection_hash)
    if evaluation_task_id:
        query = query.filter(EvidenceCandidate.evaluation_task_id == evaluation_task_id)

    candidates = (
        query.order_by(
            EvidenceCandidate.score_item_id.asc(),
            EvidenceCandidate.rerank_score.desc(),
            EvidenceCandidate.match_score.desc(),
        )
        .all()
    )
    return success_response([_serialize_candidate(db, item) for item in candidates])


@router.get("/score-item/{score_item_id}")
def get_score_item_evidence(score_item_id: int, db: Session = Depends(get_db)):
    candidates = (
        db.query(EvidenceCandidate)
        .filter(EvidenceCandidate.score_item_id == score_item_id)
        .order_by(EvidenceCandidate.match_score.desc())
        .all()
    )
    return success_response([_serialize_candidate(db, item) for item in candidates])


@router.delete("/project/{project_id}")
def delete_project_evidence(
    project_id: int,
    selection_hash: str | None = Query(None, description="当前文件组合 selection_hash"),
    evaluation_task_id: int | None = Query(None, description="当前评标任务 ID"),
    db: Session = Depends(get_db),
):
    if not selection_hash and not evaluation_task_id:
        return error_response(
            "必须提供 selection_hash 或 evaluation_task_id",
            code=400,
            status_code=400,
        )

    query = db.query(EvidenceCandidate).filter(EvidenceCandidate.project_id == project_id)
    if selection_hash:
        query = query.filter(EvidenceCandidate.selection_hash == selection_hash)
    if evaluation_task_id:
        query = query.filter(EvidenceCandidate.evaluation_task_id == evaluation_task_id)

    deleted = query.delete()
    db.commit()
    return success_response({"deleted": deleted})


def _serialize_candidate(db: Session, candidate: EvidenceCandidate) -> dict:
    data = EvidenceCandidateOut.model_validate(candidate).model_dump(mode="json")
    data["confidence_level"] = candidate.confidence_level
    data["is_valid_evidence"] = bool(candidate.is_valid_evidence)
    data["confidence_label"] = _confidence_label(candidate.confidence_level)
    score_item = db.query(ScoreItem).filter(ScoreItem.id == candidate.score_item_id).first()
    bid_file = db.query(UploadedFile).filter(UploadedFile.id == candidate.bid_file_id).first()
    evidence_text = _resolve_evidence_text(db, candidate)
    data["evidence_text"] = evidence_text
    data["content_preview"] = evidence_text[:300]
    data["chunk_id"] = candidate.chunk_id
    data["chunk_title_path"] = candidate.chunk_title_path
    data["page_start"] = candidate.page_start
    data["page_end"] = candidate.page_end
    if score_item:
        data["score_item"] = {
            "id": score_item.id,
            "item_index": score_item.item_index,
            "category": score_item.category,
            "item_name": score_item.item_name,
            "max_score": str(score_item.max_score),
            "score_rule": score_item.score_rule,
        }
    if bid_file:
        data["bid_file"] = {
            "id": bid_file.id,
            "original_filename": bid_file.original_filename,
        }
    return data


def _confidence_label(level: str | None) -> str:
    mapping = {"strong": "强相关", "medium": "疑似相关", "low": "低相关"}
    return mapping.get(level or "", level or "-")


def _resolve_evidence_text(db: Session, candidate: EvidenceCandidate) -> str:
    evidence_text = (candidate.evidence_text or "").strip()
    if evidence_text:
        return evidence_text

    chunk = db.query(DocumentChunk).filter(DocumentChunk.id == candidate.chunk_id).first()
    if not chunk:
        return (candidate.chunk_title_path or "").strip()

    content = (chunk.content or "").strip()
    if content:
        return content
    return (chunk.title_path or candidate.chunk_title_path or "").strip()
