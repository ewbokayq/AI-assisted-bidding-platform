from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class StructuredScoreRuleOut(BaseModel):
    id: int
    project_id: int
    file_id: int
    evaluation_task_id: int | None
    selection_hash: str | None
    source_file_type: str | None
    source_sheet: str | None
    source_row_index: int | None
    source_cell_range: str | None
    raw_headers_json: str | None
    raw_row_json: str | None
    raw_merge_ranges_json: str | None
    item_name: str
    category: str | None
    sub_category: str | None
    max_score: Decimal
    score_mode: str | None
    rule_text: str | None
    evidence_required: str | None
    is_objective: bool
    structured_json: str | None
    mapping_confidence: Decimal | None
    mapping_status: str
    header_mapping_json: str | None
    correction_note: str | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class StructuredScoreRuleUpdateIn(BaseModel):
    item_name: str | None = None
    category: str | None = None
    sub_category: str | None = None
    score_mode: str | None = None
    is_objective: bool | None = None
    max_score: Decimal | None = None
    rule_text: str | None = None
    evidence_required: str | None = None
    structured_json: str | None = None
    mapping_status: str | None = None
    correction_note: str | None = None
