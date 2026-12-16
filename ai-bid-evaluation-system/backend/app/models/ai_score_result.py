from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text, func

from app.core.database import Base


class AIScoreResult(Base):
    __tablename__ = "ai_score_results"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=True, index=True)
    selection_hash = Column(String(64), nullable=True, index=True)
    score_item_id = Column(Integer, ForeignKey("score_items.id"), nullable=False, index=True)
    category = Column(String(100), nullable=False)
    item_name = Column(String(255), nullable=False)
    max_score = Column(Numeric(10, 2), nullable=False, default=0)
    suggested_score = Column(Numeric(10, 2), nullable=False, default=0)
    score_reason = Column(Text, nullable=True)
    evidence_summary = Column(Text, nullable=True)
    risk_warning = Column(Text, nullable=True)
    evidence_ids = Column(Text, nullable=True)
    raw_ai_response = Column(Text, nullable=True)
    error_detail_json = Column(Text, nullable=True)
    score_status = Column(String(32), nullable=False, default="success")
    need_manual_review = Column(Boolean, nullable=False, default=False)
    review_status = Column(String(20), nullable=False, default="pending")
    final_score = Column(Numeric(10, 2), nullable=True)
    reviewer_comment = Column(Text, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
