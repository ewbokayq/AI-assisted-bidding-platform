from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.score_policy import classify


class AIScoreResultOut(BaseModel):
    id: int
    project_id: int
    score_item_id: int
    category: str
    item_name: str
    max_score: Decimal
    suggested_score: Decimal | None
    score_reason: str | None
    evidence_summary: str | None
    risk_warning: str | None
    evidence_ids: str | None
    raw_ai_response: str | None
    error_detail_json: str | None = None
    score_status: str = "success"
    need_manual_review: bool = False
    review_status: str
    final_score: Decimal | None
    reviewer_comment: str | None
    create_time: datetime
    update_time: datetime
    # Aspect partitioning: stable file id + display name from tender Excel filename stem.
    tender_file_id: int | None = None
    aspect_id: str | None = None
    aspect_name: str | None = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def hide_placeholder(self):
        if classify({"score_status": self.score_status, "suggested_score": self.suggested_score})[0] != "scored":
            self.suggested_score = None
            self.need_manual_review = True
        return self


class AIScoreConfirmRequest(BaseModel):
    final_score: Decimal | None = None
    review_status: str = Field(default="confirmed", pattern="^(pending|confirmed|adjusted)$")
    reviewer_comment: str | None = None
