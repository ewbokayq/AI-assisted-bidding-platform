from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)

from app.core.database import Base


class HistoryManualScore(Base):
    """Manual review overlay bound to a specific history_run_id.

    Keeps AI snapshot immutable while allowing persistent human scores per run.
    """

    __tablename__ = "history_manual_scores"
    __table_args__ = (
        UniqueConstraint(
            "history_run_id",
            "score_item_id",
            name="uq_history_manual_run_score_item",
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

    final_score = Column(Numeric(10, 2), nullable=True)
    review_status = Column(String(20), nullable=False, default="confirmed")
    reviewer_comment = Column(Text, nullable=True)
    evidence_verify_status = Column(
        String(30),
        nullable=False,
        default="unchecked",
        comment="unchecked/supported/insufficient",
    )
    risk_verify_status = Column(
        String(30),
        nullable=False,
        default="unchecked",
        comment="unchecked/ignored/confirmed",
    )
    version = Column(Integer, nullable=False, default=1)

    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
