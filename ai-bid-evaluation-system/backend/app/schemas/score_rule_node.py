from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ScoreRuleNodeOut(BaseModel):
    id: int
    project_id: int
    file_id: int
    parent_id: int | None
    level: int
    node_type: str
    category: str | None
    title: str
    max_score: Decimal
    score_rule: str | None
    evidence_required: str | None
    source_text: str | None
    source_page_start: int | None
    source_page_end: int | None
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
