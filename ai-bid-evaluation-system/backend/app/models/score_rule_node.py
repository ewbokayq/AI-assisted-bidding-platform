from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, Text, func

from app.core.database import Base


class ScoreRuleNode(Base):
    __tablename__ = "score_rule_nodes"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    evaluation_task_id = Column(Integer, ForeignKey("evaluation_tasks.id"), nullable=True, index=True)
    selection_hash = Column(String(64), nullable=True, index=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey("score_rule_nodes.id"), nullable=True, index=True)
    level = Column(Integer, nullable=False, default=1)
    node_type = Column(String(20), nullable=False, default="item")
    category = Column(String(100), nullable=True)
    title = Column(String(500), nullable=False)
    max_score = Column(Numeric(10, 2), nullable=False, default=0)
    score_rule = Column(Text, nullable=True)
    evidence_required = Column(Text, nullable=True)
    source_text = Column(Text, nullable=True)
    source_page_start = Column(Integer, nullable=True)
    source_page_end = Column(Integer, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
