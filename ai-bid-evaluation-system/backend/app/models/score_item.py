from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text, func

from app.core.database import Base


class ScoreItem(Base):
    __tablename__ = "score_items"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=True, index=True)
    # Stable file-combination fingerprint (sha256 hex). Must NOT encode archive state.
    selection_hash = Column(String(64), nullable=True, index=True)
    # History-preserving soft archive: keep row ID for FKs; exclude from live rule queries.
    is_archived = Column(Boolean, nullable=False, default=False, server_default="0", index=True)
    archived_at = Column(DateTime, nullable=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    item_index = Column(Integer, nullable=False, index=True)
    category = Column(String(100), nullable=False)
    item_name = Column(String(255), nullable=False)
    max_score = Column(Numeric(10, 2), nullable=False, default=0)
    score_rule = Column(Text, nullable=True)
    evidence_required = Column(Text, nullable=True)
    source_chunk_id = Column(Integer, ForeignKey("document_chunks.id"), nullable=True, index=True)
    source_page_start = Column(Integer, nullable=True)
    source_page_end = Column(Integer, nullable=True)
    source_text = Column(Text, nullable=True)
    ai_reason = Column(Text, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    @classmethod
    def live_clause(cls):
        """Filter clause for active (non-archived) score items used by new evaluations."""
        return cls.is_archived.is_(False)
