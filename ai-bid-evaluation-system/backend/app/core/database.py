from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.config import settings


engine = create_engine(
    settings.database_url,
    connect_args={"unix_socket": settings.DB_UNIX_SOCKET} if settings.DB_UNIX_SOCKET else {},
    pool_pre_ping=True,
    pool_recycle=3600,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_uploaded_files_parse_status_column() -> None:
    inspector = inspect(engine)
    if "uploaded_files" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "uploaded_files", "parse_status"):
            connection.execute(
                text(
                    "ALTER TABLE uploaded_files "
                    "ADD COLUMN parse_status VARCHAR(20) NOT NULL DEFAULT 'not_parsed' "
                    "COMMENT 'not_parsed / parsing / success / failed'"
                )
            )


def ensure_document_chunks_embedding_columns() -> None:
    inspector = inspect(engine)
    if "document_chunks" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "document_chunks", "embedding_status"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN embedding_status VARCHAR(20) NOT NULL DEFAULT 'not_indexed'"
                )
            )
        if not _column_exists(connection, "document_chunks", "embedding_error"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN embedding_error TEXT NULL"
                )
            )


def ensure_document_chunks_outline_columns() -> None:
    inspector = inspect(engine)
    if "document_chunks" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "document_chunks", "section_title"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN section_title VARCHAR(500) NULL"
                )
            )
        if not _column_exists(connection, "document_chunks", "section_path"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN section_path VARCHAR(1000) NULL"
                )
            )
        if not _column_exists(connection, "document_chunks", "chunk_part_index"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN chunk_part_index INT NOT NULL DEFAULT 1"
                )
            )
        if not _column_exists(connection, "document_chunks", "chunk_part_total"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN chunk_part_total INT NOT NULL DEFAULT 1"
                )
            )
        if not _column_exists(connection, "document_chunks", "chunk_level_rule"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "ADD COLUMN chunk_level_rule VARCHAR(100) NULL"
                )
            )


def ensure_document_chunks_content_columns() -> None:
    """大文档切片 content/metadata 可能超过 MySQL TEXT(64KB) 上限，升级为 LONGTEXT。"""
    inspector = inspect(engine)
    if "document_chunks" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if _column_exists(connection, "document_chunks", "content"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "MODIFY COLUMN content LONGTEXT NOT NULL"
                )
            )
        if _column_exists(connection, "document_chunks", "metadata_json"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "MODIFY COLUMN metadata_json LONGTEXT NULL"
                )
            )
        if _column_exists(connection, "document_chunks", "embedding_error"):
            connection.execute(
                text(
                    "ALTER TABLE document_chunks "
                    "MODIFY COLUMN embedding_error LONGTEXT NULL"
                )
            )


def ensure_chunk_strategy_confirmations_columns() -> None:
    """切片策略确认 JSON 可能超过 MySQL TEXT(64KB) 上限，升级为 LONGTEXT。"""
    inspector = inspect(engine)
    if "chunk_strategy_confirmations" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if _column_exists(connection, "chunk_strategy_confirmations", "estimated_chunk_count_json"):
            connection.execute(
                text(
                    "ALTER TABLE chunk_strategy_confirmations "
                    "MODIFY COLUMN estimated_chunk_count_json LONGTEXT NOT NULL"
                )
            )
        if _column_exists(connection, "chunk_strategy_confirmations", "level_rules_json"):
            connection.execute(
                text(
                    "ALTER TABLE chunk_strategy_confirmations "
                    "MODIFY COLUMN level_rules_json LONGTEXT NOT NULL"
                )
            )
        if _column_exists(connection, "chunk_strategy_confirmations", "applies_to_file_ids_json"):
            connection.execute(
                text(
                    "ALTER TABLE chunk_strategy_confirmations "
                    "MODIFY COLUMN applies_to_file_ids_json LONGTEXT NOT NULL"
                )
            )


def _mysql_column_type(connection, table_name: str, column_name: str) -> str | None:
    result = connection.execute(
        text(
            "SELECT DATA_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = :table_name AND COLUMN_NAME = :column_name"
        ),
        {"table_name": table_name, "column_name": column_name},
    )
    row = result.first()
    if not row:
        return None
    return str(row[0] or "").lower()


def ensure_evaluation_history_runs_longtext_columns() -> None:
    """历史结果快照可远超 MySQL TEXT(64KB)，升级大字段为 LONGTEXT。"""
    inspector = inspect(engine)
    if "evaluation_history_runs" not in inspector.get_table_names():
        return

    upgrades = {
        "results_snapshot_json": "LONGTEXT NULL COMMENT '评分结果预览完整快照'",
        "steps_json": "LONGTEXT NOT NULL",
        "context_snapshot_json": "LONGTEXT NULL",
    }
    with engine.begin() as connection:
        for column_name, ddl in upgrades.items():
            if not _column_exists(connection, "evaluation_history_runs", column_name):
                continue
            data_type = _mysql_column_type(connection, "evaluation_history_runs", column_name)
            if data_type == "longtext":
                continue
            connection.execute(
                text(
                    f"ALTER TABLE evaluation_history_runs "
                    f"MODIFY COLUMN `{column_name}` {ddl}"
                )
            )


def ensure_evaluation_history_runs_run_instance_column() -> None:
    """为历史快照增加 run_instance_id，支持同一任务多次独立执行各自落历史。"""
    inspector = inspect(engine)
    if "evaluation_history_runs" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "evaluation_history_runs", "run_instance_id"):
            connection.execute(
                text(
                    "ALTER TABLE evaluation_history_runs "
                    "ADD COLUMN run_instance_id VARCHAR(64) NULL "
                    "COMMENT '单次评标执行身份；同一任务多次重跑各自不同' "
                    "AFTER source_evaluation_task_id"
                )
            )
        if not _index_exists(connection, "evaluation_history_runs", "ix_evaluation_history_runs_run_instance_id"):
            try:
                connection.execute(
                    text(
                        "CREATE INDEX ix_evaluation_history_runs_run_instance_id "
                        "ON evaluation_history_runs (run_instance_id)"
                    )
                )
            except Exception:
                raise
        if not _index_exists(
            connection,
            "evaluation_history_runs",
            "uq_evaluation_history_project_run_instance",
        ):
            try:
                # MySQL UNIQUE 允许多个 NULL，兼容旧数据。
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX uq_evaluation_history_project_run_instance "
                        "ON evaluation_history_runs (project_id, run_instance_id)"
                    )
                )
            except Exception:
                raise


def ensure_evaluation_history_runs_runtime_columns() -> None:
    """扩展历史行：接受即创建、运行阶段、lease、产物路径（幂等）。"""
    inspector = inspect(engine)
    if "evaluation_history_runs" not in inspector.get_table_names():
        return

    columns = {
        "started_at": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN started_at DATETIME NULL COMMENT '执行开始时间' AFTER status"
        ),
        "current_step_key": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN current_step_key VARCHAR(64) NULL AFTER finished_at"
        ),
        "current_step_name": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN current_step_name VARCHAR(128) NULL AFTER current_step_key"
        ),
        "phase_message": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN phase_message VARCHAR(255) NULL AFTER current_step_name"
        ),
        "step_progress_json": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN step_progress_json TEXT NULL AFTER phase_message"
        ),
        "error_step_key": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN error_step_key VARCHAR(64) NULL AFTER step_progress_json"
        ),
        "error_message": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN error_message TEXT NULL AFTER error_step_key"
        ),
        "pending_action": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN pending_action VARCHAR(100) NULL AFTER error_message"
        ),
        "worker_id": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN worker_id VARCHAR(64) NULL AFTER pending_action"
        ),
        "lease_expires_at": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN lease_expires_at DATETIME NULL AFTER worker_id"
        ),
        "last_heartbeat_at": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN last_heartbeat_at DATETIME NULL AFTER lease_expires_at"
        ),
        "artifact_root_relpath": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN artifact_root_relpath VARCHAR(512) NULL AFTER last_heartbeat_at"
        ),
        "frozen_model_selection_json": (
            "ALTER TABLE evaluation_history_runs "
            "ADD COLUMN frozen_model_selection_json TEXT NULL "
            "COMMENT '启动时冻结的模型配置' AFTER artifact_root_relpath"
        ),
    }
    with engine.begin() as connection:
        for column_name, ddl in columns.items():
            if _column_exists(connection, "evaluation_history_runs", column_name):
                continue
            connection.execute(text(ddl))
        # Allow unfinished runs: finished_at nullable.
        try:
            connection.execute(
                text(
                    "ALTER TABLE evaluation_history_runs "
                    "MODIFY COLUMN finished_at DATETIME NULL"
                )
            )
        except Exception:
            raise
        for index_name, ddl in (
            (
                "ix_evaluation_history_runs_status",
                "CREATE INDEX ix_evaluation_history_runs_status ON evaluation_history_runs (status)",
            ),
            (
                "ix_evaluation_history_runs_worker_id",
                "CREATE INDEX ix_evaluation_history_runs_worker_id ON evaluation_history_runs (worker_id)",
            ),
            (
                "ix_evaluation_history_runs_lease_expires_at",
                "CREATE INDEX ix_evaluation_history_runs_lease_expires_at "
                "ON evaluation_history_runs (lease_expires_at)",
            ),
        ):
            if _index_exists(connection, "evaluation_history_runs", index_name):
                continue
            try:
                connection.execute(text(ddl))
            except Exception:
                raise


def ensure_evaluation_run_artifacts_table() -> None:
    """Ensure immutable run artifact index table exists."""
    from app.models.evaluation_history_run import EvaluationRunArtifact

    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "evaluation_run_artifacts" not in tables:
        EvaluationRunArtifact.__table__.create(bind=engine, checkfirst=True)
        return

    with engine.begin() as connection:
        alter_map = {
            "project_id": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN project_id INT NOT NULL"
            ),
            "history_run_id": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN history_run_id INT NOT NULL"
            ),
            "run_instance_id": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN run_instance_id VARCHAR(64) NOT NULL"
            ),
            "step_key": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN step_key VARCHAR(64) NOT NULL"
            ),
            "artifact_type": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN artifact_type VARCHAR(64) NOT NULL"
            ),
            "name": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN name VARCHAR(255) NOT NULL DEFAULT 'default'"
            ),
            "rel_path": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN rel_path VARCHAR(1024) NOT NULL"
            ),
            "content_hash": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN content_hash VARCHAR(64) NULL"
            ),
            "byte_size": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN byte_size INT NULL"
            ),
            "meta_json": (
                "ALTER TABLE evaluation_run_artifacts "
                "ADD COLUMN meta_json LONGTEXT NULL"
            ),
        }
        for column_name, ddl in alter_map.items():
            if _column_exists(connection, "evaluation_run_artifacts", column_name):
                continue
            try:
                connection.execute(text(ddl))
            except Exception:
                raise
        if not _index_exists(connection, "evaluation_run_artifacts", "uq_evaluation_run_artifact"):
            try:
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX uq_evaluation_run_artifact "
                        "ON evaluation_run_artifacts "
                        "(history_run_id, step_key, artifact_type, name)"
                    )
                )
            except Exception:
                raise


def ensure_history_manual_scores_table() -> None:
    """确保历史人工评分表存在（不修改 AI 快照）。"""
    from app.models.history_manual_score import HistoryManualScore

    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "history_manual_scores" not in tables:
        HistoryManualScore.__table__.create(bind=engine, checkfirst=True)
        return

    with engine.begin() as connection:
        columns = {
            "project_id": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN project_id INT NOT NULL"
            ),
            "history_run_id": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN history_run_id INT NOT NULL"
            ),
            "score_item_id": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN score_item_id INT NOT NULL"
            ),
            "tender_file_id": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN tender_file_id INT NULL"
            ),
            "final_score": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN final_score DECIMAL(10,2) NULL"
            ),
            "review_status": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN review_status VARCHAR(20) NOT NULL DEFAULT 'confirmed'"
            ),
            "reviewer_comment": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN reviewer_comment TEXT NULL"
            ),
            "evidence_verify_status": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN evidence_verify_status VARCHAR(30) NOT NULL DEFAULT 'unchecked' "
                "COMMENT 'unchecked/supported/insufficient'"
            ),
            "risk_verify_status": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN risk_verify_status VARCHAR(30) NOT NULL DEFAULT 'unchecked' "
                "COMMENT 'unchecked/ignored/confirmed'"
            ),
            "version": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN version INT NOT NULL DEFAULT 1"
            ),
            "create_time": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ),
            "update_time": (
                "ALTER TABLE history_manual_scores "
                "ADD COLUMN update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP "
                "ON UPDATE CURRENT_TIMESTAMP"
            ),
        }
        for column_name, ddl in columns.items():
            if not _column_exists(connection, "history_manual_scores", column_name):
                connection.execute(text(ddl))

        for index_name, ddl in (
            (
                "ix_history_manual_scores_project_id",
                "CREATE INDEX ix_history_manual_scores_project_id ON history_manual_scores (project_id)",
            ),
            (
                "ix_history_manual_scores_history_run_id",
                "CREATE INDEX ix_history_manual_scores_history_run_id ON history_manual_scores (history_run_id)",
            ),
            (
                "ix_history_manual_scores_score_item_id",
                "CREATE INDEX ix_history_manual_scores_score_item_id ON history_manual_scores (score_item_id)",
            ),
            (
                "ix_history_manual_scores_tender_file_id",
                "CREATE INDEX ix_history_manual_scores_tender_file_id ON history_manual_scores (tender_file_id)",
            ),
            (
                "uq_history_manual_run_score_item",
                "CREATE UNIQUE INDEX uq_history_manual_run_score_item "
                "ON history_manual_scores (history_run_id, score_item_id)",
            ),
        ):
            if not _index_exists(connection, "history_manual_scores", index_name):
                try:
                    connection.execute(text(ddl))
                except Exception:
                    raise


def ensure_history_improvement_suggestions_table() -> None:
    """确保历史补强建议表存在（独立 overlay，不修改 AI 快照）。"""
    from app.models.history_improvement_suggestion import HistoryImprovementSuggestion

    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "history_improvement_suggestions" not in tables:
        HistoryImprovementSuggestion.__table__.create(bind=engine, checkfirst=True)
        return

    with engine.begin() as connection:
        columns = {
            "project_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN project_id INT NOT NULL"
            ),
            "history_run_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN history_run_id INT NOT NULL"
            ),
            "score_item_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN score_item_id INT NOT NULL"
            ),
            "tender_file_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN tender_file_id INT NULL"
            ),
            "request_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN request_id VARCHAR(64) NOT NULL"
            ),
            "status": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN status VARCHAR(30) NOT NULL DEFAULT 'idle' "
                "COMMENT 'idle/generating/completed/failed'"
            ),
            "selected_model_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN selected_model_id VARCHAR(64) NOT NULL"
            ),
            "actual_model_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN actual_model_id VARCHAR(64) NULL"
            ),
            "actual_request_model": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN actual_request_model VARCHAR(128) NULL"
            ),
            "actual_api_target": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN actual_api_target VARCHAR(255) NULL"
            ),
            "scoring_model_id": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN scoring_model_id VARCHAR(64) NULL"
            ),
            "scoring_model_label": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN scoring_model_label VARCHAR(128) NULL"
            ),
            "suggestion_json": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN suggestion_json LONGTEXT NULL"
            ),
            "input_evidence_json": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN input_evidence_json LONGTEXT NULL"
            ),
            "analysis_basis_json": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN analysis_basis_json TEXT NULL"
            ),
            "prompt_version": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN prompt_version VARCHAR(32) NOT NULL DEFAULT 'improvement_v1'"
            ),
            "error_message": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN error_message TEXT NULL"
            ),
            "error_category": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN error_category VARCHAR(64) NULL "
                "COMMENT 'timeout/connection/api_error/empty/parse/validation/data/db/max_retries/unknown'"
            ),
            "failure_diagnosis_json": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN failure_diagnosis_json LONGTEXT NULL "
                "COMMENT '结构化失败诊断（含各次尝试与脱敏响应摘要）'"
            ),
            "retry_count": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN retry_count INT NOT NULL DEFAULT 0 "
                "COMMENT '已重试次数（含失败后再次生成）'"
            ),
            "generated_at": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN generated_at DATETIME NULL"
            ),
            "create_time": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ),
            "update_time": (
                "ALTER TABLE history_improvement_suggestions "
                "ADD COLUMN update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP "
                "ON UPDATE CURRENT_TIMESTAMP"
            ),
        }
        for column_name, ddl in columns.items():
            if not _column_exists(connection, "history_improvement_suggestions", column_name):
                connection.execute(text(ddl))

        for index_name, ddl in (
            (
                "ix_history_improvement_suggestions_project_id",
                "CREATE INDEX ix_history_improvement_suggestions_project_id "
                "ON history_improvement_suggestions (project_id)",
            ),
            (
                "ix_history_improvement_suggestions_history_run_id",
                "CREATE INDEX ix_history_improvement_suggestions_history_run_id "
                "ON history_improvement_suggestions (history_run_id)",
            ),
            (
                "ix_history_improvement_suggestions_score_item_id",
                "CREATE INDEX ix_history_improvement_suggestions_score_item_id "
                "ON history_improvement_suggestions (score_item_id)",
            ),
            (
                "ix_history_improvement_suggestions_tender_file_id",
                "CREATE INDEX ix_history_improvement_suggestions_tender_file_id "
                "ON history_improvement_suggestions (tender_file_id)",
            ),
            (
                "ix_history_improvement_suggestions_request_id",
                "CREATE INDEX ix_history_improvement_suggestions_request_id "
                "ON history_improvement_suggestions (request_id)",
            ),
            (
                "uq_history_improvement_run_score_item",
                "CREATE UNIQUE INDEX uq_history_improvement_run_score_item "
                "ON history_improvement_suggestions (history_run_id, score_item_id)",
            ),
        ):
            if not _index_exists(connection, "history_improvement_suggestions", index_name):
                try:
                    connection.execute(text(ddl))
                except Exception:
                    raise


def ensure_evaluation_task_file_columns() -> None:
    inspector = inspect(engine)
    if "evaluation_tasks" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE evaluation_tasks "
                "MODIFY COLUMN status VARCHAR(30) NOT NULL DEFAULT 'pending' "
                "COMMENT 'pending/running/awaiting_confirmation/completed/failed'"
            )
        )
        if not _column_exists(connection, "evaluation_tasks", "tender_file_id"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN tender_file_id INT NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "bid_file_id"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN bid_file_id INT NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "context_json"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN context_json TEXT NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "selected_tender_file_ids"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN selected_tender_file_ids TEXT NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "selected_bid_file_ids"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN selected_bid_file_ids TEXT NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "selection_hash"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN selection_hash VARCHAR(64) NULL")
            )
        if not _column_exists(connection, "evaluation_tasks", "pending_action"):
            connection.execute(
                text("ALTER TABLE evaluation_tasks ADD COLUMN pending_action VARCHAR(100) NULL")
            )


def ensure_evaluation_task_selection_index() -> None:
    """允许多文件组合任务：移除 project_id 唯一约束，添加 (project_id, selection_hash) 唯一索引。"""
    inspector = inspect(engine)
    if "evaluation_tasks" not in inspector.get_table_names():
        return

    from app.services.evaluation_workflow_service import evaluation_workflow_service

    with engine.begin() as connection:
        indexes = connection.execute(text("SHOW INDEX FROM evaluation_tasks")).fetchall()
        for row in indexes:
            key_name = row[2]
            column_name = row[4]
            non_unique = row[1]
            if column_name == "project_id" and non_unique == 0 and key_name != "PRIMARY":
                if key_name != "uq_evaluation_tasks_project_selection":
                    try:
                        connection.execute(text(f"ALTER TABLE evaluation_tasks DROP INDEX `{key_name}`"))
                    except Exception:
                        raise

        if not _index_exists(connection, "evaluation_tasks", "uq_evaluation_tasks_project_selection"):
            try:
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX uq_evaluation_tasks_project_selection "
                        "ON evaluation_tasks (project_id, selection_hash)"
                    )
                )
            except Exception:
                raise

    db = SessionLocal()
    try:
        from app.models.evaluation_task import EvaluationTask

        tasks = db.query(EvaluationTask).filter(EvaluationTask.selection_hash.is_(None)).all()
        for task in tasks:
            tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
            if tender_ids and bid_ids:
                task.selection_hash = evaluation_workflow_service.compute_selection_hash(
                    task.project_id, tender_ids, bid_ids
                )
                evaluation_workflow_service._persist_selected_file_ids(task, tender_ids, bid_ids)
        if tasks:
            db.commit()
    finally:
        db.close()


def _index_exists(connection, table_name: str, index_name: str) -> bool:
    result = connection.execute(
        text(f"SHOW INDEX FROM `{table_name}` WHERE Key_name = :index_name"),
        {"index_name": index_name},
    )
    return result.first() is not None


def ensure_evidence_candidates_reranker_columns() -> None:
    inspector = inspect(engine)
    if "evidence_candidates" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "evidence_candidates", "vector_score"):
            connection.execute(
                text(
                    "ALTER TABLE evidence_candidates "
                    "ADD COLUMN vector_score DECIMAL(10, 4) NULL"
                )
            )
        if not _column_exists(connection, "evidence_candidates", "rerank_score"):
            connection.execute(
                text(
                    "ALTER TABLE evidence_candidates "
                    "ADD COLUMN rerank_score DECIMAL(10, 4) NULL"
                )
            )
        if not _column_exists(connection, "evidence_candidates", "search_method"):
            connection.execute(
                text(
                    "ALTER TABLE evidence_candidates "
                    "ADD COLUMN search_method VARCHAR(50) NULL"
                )
            )
        if not _column_exists(connection, "evidence_candidates", "confidence_level"):
            connection.execute(
                text(
                    "ALTER TABLE evidence_candidates "
                    "ADD COLUMN confidence_level VARCHAR(20) NULL"
                )
            )
        if not _column_exists(connection, "evidence_candidates", "is_valid_evidence"):
            connection.execute(
                text(
                    "ALTER TABLE evidence_candidates "
                    "ADD COLUMN is_valid_evidence TINYINT(1) NOT NULL DEFAULT 0"
                )
            )


_RESULT_SELECTION_TABLES = (
    "ai_score_results",
    "evidence_candidates",
    "score_items",
    "score_rule_nodes",
)


def ensure_document_outline_profiles_columns() -> None:
    """大文档大纲 JSON 可能超过 MySQL TEXT(64KB) 上限，升级为 LONGTEXT。"""
    inspector = inspect(engine)
    if "document_outline_profiles" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if _column_exists(connection, "document_outline_profiles", "outline_tree_json"):
            connection.execute(
                text(
                    "ALTER TABLE document_outline_profiles "
                    "MODIFY COLUMN outline_tree_json LONGTEXT NOT NULL"
                )
            )
        if _column_exists(connection, "document_outline_profiles", "recognized_schema_json"):
            connection.execute(
                text(
                    "ALTER TABLE document_outline_profiles "
                    "MODIFY COLUMN recognized_schema_json LONGTEXT NOT NULL"
                )
            )
        if _column_exists(connection, "document_outline_profiles", "error_message"):
            connection.execute(
                text(
                    "ALTER TABLE document_outline_profiles "
                    "MODIFY COLUMN error_message LONGTEXT NULL"
                )
            )
        per_file_strategy_columns = {
            "level_rules_json": "LONGTEXT NULL",
            "selected_chunk_level": "INT NULL",
            "preview_result_json": "LONGTEXT NULL",
            "outline_rules_confirmed": "TINYINT(1) NOT NULL DEFAULT 0",
            "chunk_strategy_confirmed": "TINYINT(1) NOT NULL DEFAULT 0",
            "strategy_confirmed_at": "DATETIME NULL",
        }
        for column_name, ddl in per_file_strategy_columns.items():
            if not _column_exists(connection, "document_outline_profiles", column_name):
                connection.execute(
                    text(
                        f"ALTER TABLE document_outline_profiles ADD COLUMN {column_name} {ddl}"
                    )
                )


def ensure_ai_score_results_error_detail_column() -> None:
    inspector = inspect(engine)
    if "ai_score_results" not in inspector.get_table_names():
        return
    with engine.begin() as connection:
        if not _column_exists(connection, "ai_score_results", "error_detail_json"):
            connection.execute(
                text("ALTER TABLE ai_score_results ADD COLUMN error_detail_json TEXT NULL")
            )
        if not _column_exists(connection, "ai_score_results", "score_status"):
            connection.execute(
                text("ALTER TABLE ai_score_results ADD COLUMN score_status VARCHAR(32) NOT NULL DEFAULT 'success'")
            )
        if not _column_exists(connection, "ai_score_results", "need_manual_review"):
            connection.execute(
                text("ALTER TABLE ai_score_results ADD COLUMN need_manual_review TINYINT(1) NOT NULL DEFAULT 0")
            )


def ensure_structured_score_rules_columns() -> None:
    inspector = inspect(engine)
    if "structured_score_rules" not in inspector.get_table_names():
        return
    with engine.begin() as connection:
        required_columns = {
            "source_file_type": "VARCHAR(32) NULL",
            "source_sheet": "VARCHAR(255) NULL",
            "source_row_index": "INT NULL",
            "source_cell_range": "VARCHAR(255) NULL",
            "raw_headers_json": "TEXT NULL",
            "raw_row_json": "TEXT NULL",
            "raw_merge_ranges_json": "TEXT NULL",
            "sub_category": "VARCHAR(255) NULL",
            "score_mode": "VARCHAR(100) NULL",
            "evidence_required": "TEXT NULL",
            "is_objective": "TINYINT(1) NOT NULL DEFAULT 0",
            "mapping_confidence": "DECIMAL(5,4) NULL",
            "mapping_status": "VARCHAR(30) NOT NULL DEFAULT 'auto_mapped'",
            "header_mapping_json": "TEXT NULL",
        }
        for column_name, ddl in required_columns.items():
            if not _column_exists(connection, "structured_score_rules", column_name):
                connection.execute(
                    text(f"ALTER TABLE structured_score_rules ADD COLUMN {column_name} {ddl}")
                )

        # 历史字段兼容回填：避免旧数据丢失
        if _column_exists(connection, "structured_score_rules", "sheet_name"):
            # 旧字段兼容：放宽为空，避免插入时因未显式赋值而失败
            connection.execute(
                text("ALTER TABLE structured_score_rules MODIFY COLUMN sheet_name VARCHAR(255) NULL")
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET source_sheet = COALESCE(source_sheet, sheet_name) "
                    "WHERE source_sheet IS NULL"
                )
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET sheet_name = COALESCE(sheet_name, source_sheet)"
                )
            )
        if _column_exists(connection, "structured_score_rules", "row_index"):
            connection.execute(
                text("ALTER TABLE structured_score_rules MODIFY COLUMN row_index INT NULL")
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET source_row_index = COALESCE(source_row_index, row_index) "
                    "WHERE source_row_index IS NULL"
                )
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET row_index = COALESCE(row_index, source_row_index)"
                )
            )
        if _column_exists(connection, "structured_score_rules", "score_type"):
            connection.execute(
                text("ALTER TABLE structured_score_rules MODIFY COLUMN score_type VARCHAR(100) NULL")
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET score_mode = COALESCE(score_mode, score_type) "
                    "WHERE score_mode IS NULL"
                )
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET score_type = COALESCE(score_type, score_mode)"
                )
            )
        if _column_exists(connection, "structured_score_rules", "objective"):
            connection.execute(
                text("ALTER TABLE structured_score_rules MODIFY COLUMN objective TINYINT(1) NULL")
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET is_objective = objective "
                    "WHERE is_objective IS NULL OR is_objective = 0"
                )
            )
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET objective = COALESCE(objective, is_objective)"
                )
            )
        if _column_exists(connection, "structured_score_rules", "source_cells_json"):
            connection.execute(
                text(
                    "UPDATE structured_score_rules "
                    "SET raw_row_json = COALESCE(raw_row_json, source_cells_json) "
                    "WHERE raw_row_json IS NULL"
                )
            )
        connection.execute(
            text(
                "UPDATE structured_score_rules "
                "SET source_file_type = COALESCE(source_file_type, 'excel'), "
                "mapping_status = COALESCE(mapping_status, 'auto_mapped')"
            )
        )


def ensure_score_items_archive_columns() -> None:
    """Add is_archived/archived_at and migrate legacy preserved:* selection_hash markers.

    Idempotent. Does not widen selection_hash: archive state is a separate column so the
    stable sha256 fingerprint stays within VARCHAR(64).
    """
    inspector = inspect(engine)
    if "score_items" not in inspector.get_table_names():
        return

    with engine.begin() as connection:
        if not _column_exists(connection, "score_items", "is_archived"):
            connection.execute(
                text(
                    "ALTER TABLE score_items "
                    "ADD COLUMN is_archived TINYINT(1) NOT NULL DEFAULT 0 "
                    "COMMENT '1=历史引用保留的归档评分项，不参与当前规则查询'"
                )
            )
        if not _column_exists(connection, "score_items", "archived_at"):
            connection.execute(
                text(
                    "ALTER TABLE score_items "
                    "ADD COLUMN archived_at DATETIME NULL "
                    "COMMENT '归档时间（UTC）'"
                )
            )
        if not _index_exists(connection, "score_items", "ix_score_items_is_archived"):
            connection.execute(
                text(
                    "CREATE INDEX ix_score_items_is_archived ON score_items (is_archived)"
                )
            )

        # Migrate legacy preserved:{hash}:item:{id} rows written by the pre-is_archived scheme.
        # Peel nested wrappers; restore original hash; mark archived.
        import re

        legacy_re = re.compile(r"^preserved:(.+):item:(\d+)$")
        legacy_rows = connection.execute(
            text(
                "SELECT id, selection_hash FROM score_items "
                "WHERE selection_hash LIKE 'preserved:%'"
            )
        ).fetchall()
        for row in legacy_rows:
            item_id = int(row[0])
            current = str(row[1] or "")
            for _ in range(32):
                match = legacy_re.match(current)
                if not match:
                    break
                current = match.group(1)
            restored = current or "none"
            if len(restored) > 64:
                raise RuntimeError(f"score_items.id={item_id} 的历史 selection_hash 超过 64 字符，需检查原始数据")
            connection.execute(
                text(
                    "UPDATE score_items "
                    "SET selection_hash = :selection_hash, "
                    "is_archived = 1, "
                    "archived_at = COALESCE(archived_at, UTC_TIMESTAMP()) "
                    "WHERE id = :item_id"
                ),
                {"selection_hash": restored, "item_id": item_id},
            )


def ensure_result_selection_columns() -> None:
    """为评标结果表增加 selection_hash / evaluation_task_id，并尝试从已完成任务回填。"""
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table_name in _RESULT_SELECTION_TABLES:
            if table_name not in inspector.get_table_names():
                continue
            if not _column_exists(connection, table_name, "selection_hash"):
                connection.execute(
                    text(f"ALTER TABLE `{table_name}` ADD COLUMN selection_hash VARCHAR(64) NULL")
                )
            if not _column_exists(connection, table_name, "evaluation_task_id"):
                connection.execute(
                    text(f"ALTER TABLE `{table_name}` ADD COLUMN evaluation_task_id INT NULL")
                )

    db = SessionLocal()
    try:
        from app.models.ai_score_result import AIScoreResult
        from app.models.evaluation_task import EvaluationTask
        from app.models.evidence_candidate import EvidenceCandidate
        from app.models.score_item import ScoreItem
        from app.models.score_rule_node import ScoreRuleNode
        from app.services.evaluation_workflow_service import evaluation_workflow_service

        tasks = (
            db.query(EvaluationTask)
            .filter(
                EvaluationTask.selection_hash.isnot(None),
                EvaluationTask.status == "completed",
            )
            .order_by(EvaluationTask.update_time.desc())
            .all()
        )
        for task in tasks:
            tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
            if not tender_ids:
                continue
            selection_hash = task.selection_hash
            task_id = task.id
            project_id = task.project_id

            score_item_ids = [
                row[0]
                for row in db.query(ScoreItem.id)
                .filter(
                    ScoreItem.project_id == project_id,
                    ScoreItem.file_id.in_(tender_ids),
                    ScoreItem.selection_hash.is_(None),
                    ScoreItem.live_clause(),
                )
                .all()
            ]
            if score_item_ids:
                db.query(ScoreItem).filter(ScoreItem.id.in_(score_item_ids)).update(
                    {"selection_hash": selection_hash, "evaluation_task_id": task_id},
                    synchronize_session=False,
                )
                db.query(ScoreRuleNode).filter(
                    ScoreRuleNode.project_id == project_id,
                    ScoreRuleNode.file_id.in_(tender_ids),
                    ScoreRuleNode.selection_hash.is_(None),
                ).update(
                    {"selection_hash": selection_hash, "evaluation_task_id": task_id},
                    synchronize_session=False,
                )
                db.query(AIScoreResult).filter(
                    AIScoreResult.score_item_id.in_(score_item_ids),
                    AIScoreResult.selection_hash.is_(None),
                ).update(
                    {"selection_hash": selection_hash, "evaluation_task_id": task_id},
                    synchronize_session=False,
                )
                db.query(EvidenceCandidate).filter(
                    EvidenceCandidate.score_item_id.in_(score_item_ids),
                    EvidenceCandidate.selection_hash.is_(None),
                ).update(
                    {"selection_hash": selection_hash, "evaluation_task_id": task_id},
                    synchronize_session=False,
                )
        db.commit()
    finally:
        db.close()


def _column_exists(connection, table_name: str, column_name: str) -> bool:
    result = connection.execute(
        text(f"SHOW COLUMNS FROM `{table_name}` LIKE :column_name"),
        {"column_name": column_name},
    )
    return result.first() is not None
