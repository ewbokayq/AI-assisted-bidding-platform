from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)

from app.core.database import Base


class HistoryImprovementSuggestion(Base):
    """AI bid-document improvement suggestion overlay for a history score item.

    Bound to (history_run_id, score_item_id). Does not mutate AI score snapshots
    or human review overlays.
    """

    __tablename__ = "history_improvement_suggestions"
    __table_args__ = (
        UniqueConstraint(
            "history_run_id",
            "score_item_id",
            name="uq_history_improvement_run_score_item",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    history_run_id = Column(
        Integer,
        ForeignKey("evaluation_history_runs.id"),
        nullable=False,
        index=True,
    )
    score_item_id = Column(Integer, ForeignKey("score_items.id"), nullable=False, index=True)
    tender_file_id = Column(Integer, nullable=True, index=True)

    request_id = Column(String(64), nullable=False, index=True)
    status = Column(
        String(30),
        nullable=False,
        default="idle",
        comment="idle/generating/completed/failed",
    )

    selected_model_id = Column(String(64), nullable=False)
    actual_model_id = Column(String(64), nullable=True)
    actual_request_model = Column(String(128), nullable=True)
    actual_api_target = Column(String(255), nullable=True)
    scoring_model_id = Column(String(64), nullable=True)
    scoring_model_label = Column(String(128), nullable=True)

    suggestion_json = Column(Text, nullable=True)
    input_evidence_json = Column(Text, nullable=True)
    analysis_basis_json = Column(Text, nullable=True)
    prompt_version = Column(String(32), nullable=False, default="improvement_v1")
    error_message = Column(Text, nullable=True)
    error_category = Column(
        String(64),
        nullable=True,
        comment="timeout/connection/api_error/empty/parse/validation/data/db/max_retries/unknown",
    )
    failure_diagnosis_json = Column(
        Text,
        nullable=True,
        comment="结构化失败诊断：阶段/规则/字段/各次尝试/脱敏后的模型响应摘要",
    )
    retry_count = Column(Integer, nullable=False, default=0, comment="已重试次数（含失败后再次生成）")

    generated_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
