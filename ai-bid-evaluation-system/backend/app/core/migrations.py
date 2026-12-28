"""Single, ordered entry point for safe startup schema migrations."""
import logging

from sqlalchemy import inspect, text

import app.models  # noqa: F401 - register all tables
from app.core.database import Base, engine
from app.core import database as legacy

logger = logging.getLogger(__name__)
LOCK_NAME = "ai_bid_schema_migrations_v1"


def ensure_chunk_version():
    """Existing chunks stay readable as the unversioned legacy set."""
    table = "document_chunks"
    with engine.begin() as conn:
        if "version_key" not in {c["name"] for c in inspect(conn).get_columns(table)}:
            conn.execute(text("ALTER TABLE document_chunks ADD COLUMN version_key VARCHAR(64) NULL"))
        if "ix_document_chunks_version_key" not in {i["name"] for i in inspect(conn).get_indexes(table)}:
            conn.execute(text("CREATE INDEX ix_document_chunks_version_key ON document_chunks (version_key)"))


MIGRATIONS = (
    legacy.ensure_uploaded_files_parse_status_column,
    legacy.ensure_evaluation_task_file_columns,
    legacy.ensure_evaluation_task_selection_index,
    legacy.ensure_score_items_archive_columns,  # required by result backfill ORM query
    legacy.ensure_result_selection_columns,
    legacy.ensure_structured_score_rules_columns,
    legacy.ensure_document_chunks_embedding_columns,
    legacy.ensure_document_chunks_outline_columns,
    legacy.ensure_document_chunks_content_columns,
    ensure_chunk_version,
    legacy.ensure_document_outline_profiles_columns,
    legacy.ensure_chunk_strategy_confirmations_columns,
    legacy.ensure_evaluation_history_runs_longtext_columns,
    legacy.ensure_evaluation_history_runs_run_instance_column,
    legacy.ensure_evaluation_history_runs_runtime_columns,
    legacy.ensure_evaluation_run_artifacts_table,
    legacy.ensure_history_manual_scores_table,
    legacy.ensure_history_improvement_suggestions_table,
    legacy.ensure_evidence_candidates_reranker_columns,
    legacy.ensure_ai_score_results_error_detail_column,
)


def verify_schema() -> None:
    inspector = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            raise RuntimeError(f"数据库迁移后缺少表 {table.name}")
        actual = {column["name"] for column in inspector.get_columns(table.name)}
        missing = {column.name for column in table.columns} - actual
        if missing:
            raise RuntimeError(f"数据库迁移后 {table.name} 缺少字段: {', '.join(sorted(missing))}")
    if "ix_document_chunks_version_key" not in {i["name"] for i in inspector.get_indexes("document_chunks")}:
        raise RuntimeError("数据库迁移后缺少切片版本索引")
    indexes = {index["name"] for index in inspector.get_indexes("score_items")}
    if "ix_score_items_is_archived" not in indexes:
        raise RuntimeError("数据库迁移后缺少索引 score_items.ix_score_items_is_archived")


def run_startup_migrations() -> None:
    # MySQL advisory lock is connection-scoped and remains held while legacy
    # migration functions open their own connections. DDL commits implicitly.
    with engine.connect() as lock_connection:
        acquired = lock_connection.execute(text("SELECT GET_LOCK(:name, 120)"), {"name": LOCK_NAME}).scalar()
        if acquired != 1:
            raise RuntimeError("数据库迁移锁获取失败；其他实例可能正在迁移")
        try:
            Base.metadata.create_all(bind=engine)
            for migration in MIGRATIONS:
                logger.info("执行数据库迁移: %s", migration.__name__)
                try:
                    migration()
                except Exception as exc:
                    logger.exception("数据库迁移失败: %s", migration.__name__)
                    from app.utils.secret_redaction import redact_sensitive

                    raise RuntimeError(
                        redact_sensitive(f"数据库迁移失败: {migration.__name__}: {type(exc).__name__}")
                    ) from exc
            verify_schema()
            logger.info("数据库迁移及结构核验完成")
        finally:
            lock_connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": LOCK_NAME})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_startup_migrations()
