from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.uploaded_file import UploadedFile
from app.schemas.structured_score_rule import StructuredScoreRuleOut, StructuredScoreRuleUpdateIn
from app.services.structured_score_rule_service import structured_score_rule_service
from app.utils.response import error_response, success_response

router = APIRouter(prefix="/api/structured-rules", tags=["structured-rules"])


@router.post("/extract/{file_id}")
def extract_structured_rules(
    file_id: int,
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    evaluation_task_id: int | None = Query(None, description="评标任务ID"),
    db: Session = Depends(get_db),
):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)
    try:
        rows = structured_score_rule_service.extract_file_rules(
            db,
            uploaded_file.project_id,
            file_id,
            selection_hash=selection_hash,
            evaluation_task_id=evaluation_task_id,
        )
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    data = [StructuredScoreRuleOut.model_validate(row).model_dump(mode="json") for row in rows]
    return success_response({"total": len(data), "rules": data})


@router.get("/file/{file_id}")
def get_file_structured_rules(
    file_id: int,
    selection_hash: str | None = Query(None, description="文件组合哈希"),
    evaluation_task_id: int | None = Query(None, description="评标任务ID"),
    db: Session = Depends(get_db),
):
    uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not uploaded_file:
        return error_response("文件不存在", code=404, status_code=404)
    rows = structured_score_rule_service.list_file_rules(
        db,
        file_id,
        selection_hash=selection_hash,
        evaluation_task_id=evaluation_task_id,
    )
    data = [StructuredScoreRuleOut.model_validate(row).model_dump(mode="json") for row in rows]
    return success_response(data)


@router.get("/{rule_id}")
def get_structured_rule(rule_id: int, db: Session = Depends(get_db)):
    row = structured_score_rule_service.get_rule(db, rule_id)
    if not row:
        return error_response("结构化评分规则不存在", code=404, status_code=404)
    return success_response(StructuredScoreRuleOut.model_validate(row).model_dump(mode="json"))


@router.put("/{rule_id}")
def update_structured_rule(rule_id: int, payload: StructuredScoreRuleUpdateIn, db: Session = Depends(get_db)):
    try:
        row = structured_score_rule_service.update_rule(rule_id=rule_id, db=db, payload=payload.model_dump())
    except ValueError as exc:
        return error_response(str(exc), code=400, status_code=400)
    return success_response(StructuredScoreRuleOut.model_validate(row).model_dump(mode="json"))
