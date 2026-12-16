from pydantic import BaseModel, Field


class OutlineEstimateRequest(BaseModel):
    level_rules: list[dict] = Field(default_factory=list)
    selected_chunk_level: int = Field(1, ge=1)
    applies_to_file_ids: list[int] | None = None


class OutlineConfirmRequest(BaseModel):
    level_rules: list[dict] = Field(default_factory=list)
    selected_chunk_level: int = Field(1, ge=1)
    applies_to_file_ids: list[int] | None = None
    confirmed_by: str | None = None


class OutlineRebuildRequest(BaseModel):
    level_rules: list[dict] = Field(default_factory=list)
    applies_to_file_ids: list[int] | None = None


class OutlineFileRulesRequest(BaseModel):
    level_rules: list[dict] = Field(default_factory=list)


class OutlineFileChunkStrategyRequest(BaseModel):
    level_rules: list[dict] = Field(default_factory=list)
    selected_chunk_level: int = Field(1, ge=1)


class OutlineConfirmAllRequest(BaseModel):
    confirmed_by: str | None = None
