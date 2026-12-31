from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class EvaluationModelSelection(BaseModel):
    selected: dict[str, str | None] = Field(default_factory=dict)
    sources: dict[str, str] = Field(default_factory=dict)
    manual_overrides: dict[str, str] = Field(default_factory=dict)


class EvaluationRunRequest(BaseModel):
    client_request_id: UUID | None = Field(None, description="本次启动的请求标识，网络重试时保持不变")
    tender_file_ids: list[int] | None = Field(None, description="本次评标使用的招标文件 ID 列表")
    bid_file_ids: list[int] | None = Field(None, description="本次评标使用的投标文件 ID 列表")
    tender_file_id: int | None = Field(None, description="兼容旧版单招标文件 ID")
    bid_file_id: int | None = Field(None, description="兼容旧版单投标文件 ID")
    rerun_all: bool = Field(False, description="是否重新执行全部步骤")
    model_selection: EvaluationModelSelection | dict[str, Any] | None = Field(
        None,
        description="本次评标勾选的模型配置（按类别单选）",
    )

    @model_validator(mode="after")
    def normalize_file_ids(self):
        tender_ids = list(self.tender_file_ids or [])
        bid_ids = list(self.bid_file_ids or [])
        if self.tender_file_id is not None:
            tender_ids.append(self.tender_file_id)
        if self.bid_file_id is not None:
            bid_ids.append(self.bid_file_id)
        tender_ids = list(dict.fromkeys(tender_ids))
        bid_ids = list(dict.fromkeys(bid_ids))
        if not tender_ids:
            raise ValueError("请至少选择1个招标文件")
        if not bid_ids:
            raise ValueError("请至少选择1个投标文件")
        self.tender_file_ids = tender_ids
        self.bid_file_ids = bid_ids
        return self
