from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.mysql import LONGTEXT

from app.core.database import Base


class EvaluationHistoryRun(Base):
    """One evaluation execution record (from accept through completion).

    Created when the server accepts a one-click evaluation request — not only
    after AI scoring. Intermediate artifacts are versioned under run_instance_id;
    results_snapshot_json is filled after scores exist.

    Idempotency key: (project_id, run_instance_id).
    Task rows (evaluation_tasks) remain one-per file combo and may be reused.
    """

    __tablename__ = "evaluation_history_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "display_no", name="uq_evaluation_history_project_display_no"),
        UniqueConstraint(
            "project_id",
            "run_instance_id",
            name="uq_evaluation_history_project_run_instance",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    source_evaluation_task_id = Column(
        Integer,
        ForeignKey("evaluation_tasks.id"),
        nullable=True,
        index=True,
        comment="对应的 evaluation_tasks.id（任务行可能被后续同组合重跑覆盖）",
    )
    run_instance_id = Column(
        String(64),
        nullable=True,
        index=True,
        comment="单次评标执行身份；同一任务多次重跑各自不同，用于历史幂等",
    )
    selection_hash = Column(String(64), nullable=True, index=True)
    display_no = Column(
        Integer,
        nullable=False,
        comment="项目内历史执行序号（全局递增）；文件组合编号由 selection_hash 分组计算",
    )
    # queued|running|awaiting_confirmation|completed|partial_failed|failed|interrupted|cancelled
    status = Column(String(30), nullable=False, default="queued", index=True)
    started_at = Column(DateTime, nullable=True, index=True)
    finished_at = Column(DateTime, nullable=True, index=True)

    current_step_key = Column(String(64), nullable=True)
    current_step_name = Column(String(128), nullable=True)
    phase_message = Column(String(255), nullable=True)
    step_progress_json = Column(Text, nullable=True)
    error_step_key = Column(String(64), nullable=True)
    error_message = Column(Text, nullable=True)
    pending_action = Column(String(100), nullable=True)

    worker_id = Column(String(64), nullable=True, index=True)
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    last_heartbeat_at = Column(DateTime, nullable=True)

    artifact_root_relpath = Column(String(512), nullable=True)
    frozen_model_selection_json = Column(Text, nullable=True, comment="启动时冻结的模型配置")

    tender_file_ids_json = Column(Text, nullable=False, default="[]")
    bid_file_ids_json = Column(Text, nullable=False, default="[]")
    tender_filenames_json = Column(Text, nullable=False, default="[]")
    bid_filenames_json = Column(Text, nullable=False, default="[]")

    model_selection_json = Column(Text, nullable=True, comment="模型选择快照")
    steps_json = Column(LONGTEXT, nullable=False, default="[]")
    progress_percent = Column(Integer, nullable=False, default=0)
    context_snapshot_json = Column(LONGTEXT, nullable=True)
    aspect_scores_json = Column(Text, nullable=False, default="[]")
    results_snapshot_json = Column(
        LONGTEXT,
        nullable=True,
        comment="评分结果预览快照（含规则树/结果/证据）；需 LONGTEXT，不可用 TEXT(64KB)",
    )
    summary_json = Column(Text, nullable=True)

    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class EvaluationRunArtifact(Base):
    """Immutable artifact index for one history run step output."""

    __tablename__ = "evaluation_run_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "history_run_id",
            "step_key",
            "artifact_type",
            "name",
            name="uq_evaluation_run_artifact",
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
    run_instance_id = Column(String(64), nullable=False, index=True)
    step_key = Column(String(64), nullable=False, index=True)
    artifact_type = Column(String(64), nullable=False, index=True)
    name = Column(String(255), nullable=False, default="default")
    rel_path = Column(String(1024), nullable=False)
    content_hash = Column(String(64), nullable=True)
    byte_size = Column(Integer, nullable=True)
    meta_json = Column(LONGTEXT, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
