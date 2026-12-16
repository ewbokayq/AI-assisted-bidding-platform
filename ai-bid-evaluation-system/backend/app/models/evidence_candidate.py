from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text, func

from app.core.database import Base


class EvidenceCandidate(Base):
    __tablename__ = "evidence_candidates"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=True, index=True)
    selection_hash = Column(String(64), nullable=True, index=True)
    score_item_id = Column(Integer, ForeignKey("score_items.id"), nullable=False, index=True)
    bid_file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    chunk_id = Column(Integer, ForeignKey("document_chunks.id"), nullable=False, index=True)
    chunk_title_path = Column(String(1000), nullable=True)
    page_start = Column(Integer, nullable=True)
    page_end = Column(Integer, nullable=True)
    evidence_text = Column(Text, nullable=True)
    match_score = Column(Numeric(10, 4), nullable=False, default=0)
    vector_score = Column(Numeric(10, 4), nullable=True)
    rerank_score = Column(Numeric(10, 4), nullable=True)
    search_method = Column(String(50), nullable=True)
    match_reason = Column(Text, nullable=True)
    confidence_level = Column(String(20), nullable=True, comment="strong / medium / low")
    is_valid_evidence = Column(Boolean, nullable=False, default=False, comment="是否可作为AI评分有效证据")
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
