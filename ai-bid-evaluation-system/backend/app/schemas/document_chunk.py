from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentChunkOut(BaseModel):
    id: int
    project_id: int
    file_id: int
    version_key: str | None = None
    chunk_index: int
    title: str
    title_path: str
    level: int
    content: str
    page_start: int | None
    page_end: int | None
    content_length: int
    chunk_type: str
    section_title: str | None = None
    section_path: str | None = None
    chunk_part_index: int | None = 1
    chunk_part_total: int | None = 1
    chunk_level_rule: str | None = None
    metadata_json: str | None
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
