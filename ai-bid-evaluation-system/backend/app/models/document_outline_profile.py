from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.mysql import LONGTEXT

from app.core.database import Base


class DocumentOutlineProfile(Base):
    __tablename__ = "document_outline_profiles"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=False, index=True)
    selection_hash = Column(String(64), nullable=False, index=True)
    source_json_path = Column(String(500), nullable=True)
    outline_version = Column(String(50), nullable=False, default="v1")
    recognition_status = Column(String(20), nullable=False, default="success")
    error_message = Column(LONGTEXT, nullable=True)
    recognized_schema_json = Column(LONGTEXT, nullable=False)
    outline_tree_json = Column(LONGTEXT, nullable=False)
    default_chunk_level = Column(Integer, nullable=False, default=1)
    recommended_chunk_count = Column(Integer, nullable=False, default=0)
    level_rules_json = Column(LONGTEXT, nullable=True)
    selected_chunk_level = Column(Integer, nullable=True)
    preview_result_json = Column(LONGTEXT, nullable=True)
    outline_rules_confirmed = Column(Boolean, nullable=False, default=False)
    chunk_strategy_confirmed = Column(Boolean, nullable=False, default=False)
    strategy_confirmed_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
