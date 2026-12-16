from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class EvidenceCandidateOut(BaseModel):
    id: int
    project_id: int
    score_item_id: int
    bid_file_id: int
    chunk_id: int
    chunk_title_path: str | None
    page_start: int | None
    page_end: int | None
    evidence_text: str | None
    match_score: Decimal
    vector_score: Decimal | None
    rerank_score: Decimal | None
    search_method: str | None
    match_reason: str | None
    confidence_level: str | None = None
    is_valid_evidence: bool = False
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
