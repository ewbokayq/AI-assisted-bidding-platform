from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func

from app.core.database import Base


class EvaluationTask(Base):
    __tablename__ = "evaluation_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "selection_hash", name="uq_evaluation_tasks_project_selection"),
    )

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="pending", comment="pending/running/awaiting_confirmation/completed/failed")
    current_step = Column(String(50), nullable=True)
    pending_action = Column(String(100), nullable=True, comment="当前等待的用户动作，如 confirm_outline_strategy")
    steps_json = Column(Text, nullable=False)
    error_message = Column(Text, nullable=True)
    tender_file_id = Column(Integer, nullable=True, comment="兼容：首个招标文件 ID")
    bid_file_id = Column(Integer, nullable=True, comment="兼容：首个投标文件 ID")
    selected_tender_file_ids = Column(Text, nullable=True, comment="JSON 数组：选中的招标文件 ID")
    selected_bid_file_ids = Column(Text, nullable=True, comment="JSON 数组：选中的投标文件 ID")
    selection_hash = Column(String(64), nullable=True, comment="本次评标文件组合哈希")
    context_json = Column(Text, nullable=True, comment="流程上下文 JSON")
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
