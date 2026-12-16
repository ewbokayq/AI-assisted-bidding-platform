from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.mysql import LONGTEXT

from app.core.database import Base


class ChunkStrategyConfirmation(Base):
    __tablename__ = "chunk_strategy_confirmations"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=False, index=True)
    selection_hash = Column(String(64), nullable=False, index=True)
    applies_to_file_ids_json = Column(LONGTEXT, nullable=False)
    level_rules_json = Column(LONGTEXT, nullable=False)
    selected_chunk_level = Column(Integer, nullable=False, default=1)
    estimated_chunk_count_json = Column(LONGTEXT, nullable=False)
    status = Column(String(20), nullable=False, default="draft", comment="draft/confirmed/superseded")
    confirmed_by = Column(String(100), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
