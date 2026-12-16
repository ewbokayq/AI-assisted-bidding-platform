from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text, func

from app.core.database import Base


class StructuredScoreRule(Base):
    __tablename__ = "structured_score_rules"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=True, index=True)
    selection_hash = Column(String(64), nullable=True, index=True)
    # 兼容旧库：仍保留 sheet_name 列，并与 source_sheet 同步写入
    legacy_sheet_name = Column("sheet_name", String(255), nullable=True)
    legacy_row_index = Column("row_index", Integer, nullable=True)
    legacy_score_type = Column("score_type", String(100), nullable=True)
    legacy_objective = Column("objective", Boolean, nullable=True)
    legacy_source_cells_json = Column("source_cells_json", Text, nullable=True)
    legacy_is_corrected = Column("is_corrected", Boolean, nullable=True)
    source_file_type = Column(String(32), nullable=True)
    source_sheet = Column(String(255), nullable=True)
    source_row_index = Column(Integer, nullable=True)
    source_cell_range = Column(String(255), nullable=True)
    raw_headers_json = Column(Text, nullable=True)
    raw_row_json = Column(Text, nullable=True)
    raw_merge_ranges_json = Column(Text, nullable=True)
    item_name = Column(String(500), nullable=False)
    category = Column(String(255), nullable=True)
    sub_category = Column(String(255), nullable=True)
    max_score = Column(Numeric(10, 2), nullable=False, default=0)
    score_mode = Column(String(100), nullable=True)
    rule_text = Column(Text, nullable=True)
    evidence_required = Column(Text, nullable=True)
    is_objective = Column(Boolean, nullable=False, default=False)
    structured_json = Column(Text, nullable=True)
    mapping_confidence = Column(Numeric(5, 4), nullable=True)
    mapping_status = Column(String(30), nullable=False, default="auto_mapped")
    header_mapping_json = Column(Text, nullable=True)
    correction_note = Column(Text, nullable=True)
    created_at = Column("create_time", DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(
        "update_time",
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
