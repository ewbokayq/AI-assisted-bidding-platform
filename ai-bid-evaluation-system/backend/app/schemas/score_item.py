from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ScoreItemOut(BaseModel):
    id: int
    project_id: int
    file_id: int
    item_index: int
    category: str
    item_name: str
    max_score: Decimal
    score_rule: str | None
    evidence_required: str | None
    source_chunk_id: int | None
    source_page_start: int | None
    source_page_end: int | None
    source_text: str | None
    ai_reason: str | None
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
