from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    tender_unit: str = Field(..., min_length=1, max_length=255)
    remark: Optional[str] = None


class ProjectOut(BaseModel):
    id: int
    project_name: str
    tender_unit: str
    remark: Optional[str] = None
    create_time: datetime
    update_time: datetime

    model_config = ConfigDict(from_attributes=True)
