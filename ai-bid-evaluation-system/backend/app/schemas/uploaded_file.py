from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UploadedFileOut(BaseModel):
    id: int
    project_id: int
    file_type: str
    original_filename: str
    saved_filename: str
    file_path: str
    file_size: int
    file_ext: str | None
    parse_status: str
    upload_time: datetime

    model_config = ConfigDict(from_attributes=True)
