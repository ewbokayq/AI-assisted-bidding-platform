from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ParsedDocumentOut(BaseModel):
    id: int
    project_id: int
    file_id: int
    parse_status: str
    markdown_path: str | None
    json_path: str | None
    text_path: str | None
    content_preview: str | None
    error_message: str | None
    parse_time: datetime | None
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
