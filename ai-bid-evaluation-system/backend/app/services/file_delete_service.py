import logging
import shutil
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.attachment_pdf_service import attachment_pdf_service
from app.models.ai_score_result import AIScoreResult
from app.models.chunk_strategy_confirmation import ChunkStrategyConfirmation
from app.models.document_chunk import DocumentChunk
from app.models.document_outline_profile import DocumentOutlineProfile
from app.models.evaluation_task import EvaluationTask
from app.models.evaluation_history_run import EvaluationHistoryRun
from app.models.evidence_candidate import EvidenceCandidate
from app.models.parsed_document import ParsedDocument
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.models.structured_score_rule import StructuredScoreRule
from app.models.uploaded_file import UploadedFile
from app.services.vector_store_service import vector_store_service


logger = logging.getLogger(__name__)


class FileInUse(ValueError):
    pass


class FileDeleteService:
    def _tasks_containing_file(self, db: Session, project_id: int, file_id: int) -> list[EvaluationTask]:
        from app.services.evaluation_workflow_service import evaluation_workflow_service

        return evaluation_workflow_service.get_tasks_containing_file(db, project_id, file_id)

    def _selection_hashes_for_tasks(self, tasks: list[EvaluationTask]) -> list[str]:
        hashes: list[str] = []
        for task in tasks:
            if task.selection_hash and task.selection_hash not in hashes:
                hashes.append(task.selection_hash)
        return hashes

    def _collect_score_item_ids(self, db: Session, file_id: int, chunk_ids: list[int]) -> list[int]:
        conditions = [ScoreItem.file_id == file_id]
        if chunk_ids:
            conditions.append(ScoreItem.source_chunk_id.in_(chunk_ids))
        rows = db.query(ScoreItem.id).filter(or_(*conditions)).all()
        return [row[0] for row in rows]

    def _score_item_filter(self, file_id: int, chunk_ids: list[int]):
        conditions = [ScoreItem.file_id == file_id]
        if chunk_ids:
            conditions.append(ScoreItem.source_chunk_id.in_(chunk_ids))
        return or_(*conditions)

    def _rule_node_ids_for_file(self, db: Session, file_id: int) -> list[int]:
        rows = db.query(ScoreRuleNode.id).filter(ScoreRuleNode.file_id == file_id).all()
        return [row[0] for row in rows]

    def _nullify_and_delete_rule_nodes(self, db: Session, node_ids: list[int]) -> int:
        if not node_ids:
            return 0
        (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.parent_id.in_(node_ids))
            .update({ScoreRuleNode.parent_id: None}, synchronize_session=False)
        )
        (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.id.in_(node_ids))
            .update({ScoreRuleNode.parent_id: None}, synchronize_session=False)
        )
        deleted = (
            db.query(ScoreRuleNode)
            .filter(ScoreRuleNode.id.in_(node_ids))
            .delete(synchronize_session=False)
        )
        db.flush()
        return deleted

    def _purge_file_rule_nodes(self, db: Session, file_id: int) -> int:
        node_ids = self._rule_node_ids_for_file(db, file_id)
        if not node_ids:
            return 0
        deleted = self._nullify_and_delete_rule_nodes(db, node_ids)
        logger.info(
            "已清理 score_rule_nodes：file_id=%s deleted=%s",
            file_id,
            deleted,
        )
        return deleted

    def _delete_rule_nodes_by_selection_hash(self, db: Session, project_id: int, selection_hash: str) -> int:
        node_ids = [
            row[0]
            for row in db.query(ScoreRuleNode.id)
            .filter(
                ScoreRuleNode.project_id == project_id,
                ScoreRuleNode.selection_hash == selection_hash,
            )
            .all()
        ]
        return self._nullify_and_delete_rule_nodes(db, node_ids)

    def _delete_rule_nodes_by_task_ids(self, db: Session, task_ids: list[int]) -> int:
        if not task_ids:
            return 0
        node_ids = [
            row[0]
            for row in db.query(ScoreRuleNode.id)
            .filter(ScoreRuleNode.evaluation_task_id.in_(task_ids))
            .all()
        ]
        return self._nullify_and_delete_rule_nodes(db, node_ids)

    def _count_file_references(self, db: Session, file_id: int, chunk_ids: list[int]) -> dict:
        score_rule_nodes_count = db.query(ScoreRuleNode).filter(ScoreRuleNode.file_id == file_id).count()
        score_items_count = db.query(ScoreItem).filter(ScoreItem.file_id == file_id).count()
        if chunk_ids:
            score_items_count += (
                db.query(ScoreItem)
                .filter(
                    ScoreItem.file_id != file_id,
                    ScoreItem.source_chunk_id.in_(chunk_ids),
                )
                .count()
            )
        document_chunks_count = db.query(DocumentChunk).filter(DocumentChunk.file_id == file_id).count()
        evidence_by_bid = db.query(EvidenceCandidate).filter(EvidenceCandidate.bid_file_id == file_id).count()
        evidence_by_chunk = 0
        if chunk_ids:
            evidence_by_chunk = (
                db.query(EvidenceCandidate)
                .filter(EvidenceCandidate.chunk_id.in_(chunk_ids))
                .count()
            )
        structured_rules_count = (
            db.query(StructuredScoreRule).filter(StructuredScoreRule.file_id == file_id).count()
        )
        parsed_documents_count = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).count()
        return {
            "score_rule_nodes": score_rule_nodes_count,
            "score_items": score_items_count,
            "document_chunks": document_chunks_count,
            "evidence_candidates": evidence_by_bid + evidence_by_chunk,
            "structured_score_rules": structured_rules_count,
            "parsed_documents": parsed_documents_count,
        }

    def _ensure_file_references_cleared(self, db: Session, file_id: int, chunk_ids: list[int]) -> None:
        refs = self._count_file_references(db, file_id, chunk_ids)
        logger.info(
            "删除 uploaded_files 前引用检查：file_id=%s score_rule_nodes=%s score_items=%s "
            "document_chunks=%s evidence_candidates=%s structured_score_rules=%s parsed_documents=%s",
            file_id,
            refs["score_rule_nodes"],
            refs["score_items"],
            refs["document_chunks"],
            refs["evidence_candidates"],
            refs["structured_score_rules"],
            refs["parsed_documents"],
        )
        blocking = {key: value for key, value in refs.items() if value > 0}
        if not blocking:
            return

        logger.warning(
            "删除 uploaded_files 前仍有引用，尝试补清理：file_id=%s blocking=%s",
            file_id,
            blocking,
        )
        self._purge_file_rule_nodes(db, file_id)
        db.query(ScoreItem).filter(ScoreItem.file_id == file_id).delete(synchronize_session=False)
        if chunk_ids:
            db.query(ScoreItem).filter(ScoreItem.source_chunk_id.in_(chunk_ids)).delete(synchronize_session=False)
        db.query(StructuredScoreRule).filter(StructuredScoreRule.file_id == file_id).delete(synchronize_session=False)
        db.query(EvidenceCandidate).filter(EvidenceCandidate.bid_file_id == file_id).delete(synchronize_session=False)
        if chunk_ids:
            db.query(EvidenceCandidate).filter(EvidenceCandidate.chunk_id.in_(chunk_ids)).delete(
                synchronize_session=False
            )
        db.query(DocumentChunk).filter(DocumentChunk.file_id == file_id).delete(synchronize_session=False)
        db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).delete(synchronize_session=False)
        db.flush()

        refs = self._count_file_references(db, file_id, chunk_ids)
        blocking = {key: value for key, value in refs.items() if value > 0}
        if blocking:
            raise ValueError(f"仍存在文件引用未清理：{blocking}")

    def _delete_downstream_of_score_item_ids(self, db: Session, score_item_ids: list[int]) -> dict:
        if not score_item_ids:
            return {"ai_scores_deleted": 0, "evidence_deleted": 0}
        ai_scores_deleted = (
            db.query(AIScoreResult)
            .filter(AIScoreResult.score_item_id.in_(score_item_ids))
            .delete(synchronize_session=False)
        )
        evidence_deleted = (
            db.query(EvidenceCandidate)
            .filter(EvidenceCandidate.score_item_id.in_(score_item_ids))
            .delete(synchronize_session=False)
        )
        return {
            "ai_scores_deleted": ai_scores_deleted,
            "evidence_deleted": evidence_deleted,
        }

    def _purge_file_score_items(self, db: Session, file_id: int, chunk_ids: list[int]) -> dict:
        score_item_ids = self._collect_score_item_ids(db, file_id, chunk_ids)
        downstream = self._delete_downstream_of_score_item_ids(db, score_item_ids)
        score_items_deleted = (
            db.query(ScoreItem)
            .filter(self._score_item_filter(file_id, chunk_ids))
            .delete(synchronize_session=False)
        )
        return {
            "score_item_ids": score_item_ids,
            "ai_scores_deleted": downstream["ai_scores_deleted"],
            "evidence_deleted": downstream["evidence_deleted"],
            "score_items_deleted": score_items_deleted,
        }

    def _cleanup_selection_hash_data(self, db: Session, project_id: int, selection_hash: str) -> dict:
        score_item_ids = [
            row[0]
            for row in db.query(ScoreItem.id)
            .filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
                ScoreItem.live_clause(),
            )
            .all()
        ]
        downstream = self._delete_downstream_of_score_item_ids(db, score_item_ids)

        ai_scores_deleted = (
            db.query(AIScoreResult)
            .filter(AIScoreResult.selection_hash == selection_hash)
            .delete(synchronize_session=False)
        )
        evidence_deleted = (
            db.query(EvidenceCandidate)
            .filter(EvidenceCandidate.selection_hash == selection_hash)
            .delete(synchronize_session=False)
        )
        rule_nodes_deleted = self._delete_rule_nodes_by_selection_hash(db, project_id, selection_hash)
        # Hard-delete live rows only. Archived history rows keep file_id FKs intact.
        score_items_deleted = (
            db.query(ScoreItem)
            .filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
                ScoreItem.live_clause(),
            )
            .delete(synchronize_session=False)
        )
        structured_rules_deleted = (
            db.query(StructuredScoreRule)
            .filter(
                StructuredScoreRule.project_id == project_id,
                StructuredScoreRule.selection_hash == selection_hash,
            )
            .delete(synchronize_session=False)
        )
        return {
            "ai_scores_deleted": ai_scores_deleted + downstream["ai_scores_deleted"],
            "evidence_deleted": evidence_deleted + downstream["evidence_deleted"],
            "score_items_deleted": score_items_deleted,
            "rule_nodes_deleted": rule_nodes_deleted,
            "structured_rules_deleted": structured_rules_deleted,
        }

    def _cleanup_task_bound_data(self, db: Session, task_ids: list[int]) -> dict:
        if not task_ids:
            return {
                "ai_scores_deleted": 0,
                "evidence_deleted": 0,
                "score_items_deleted": 0,
                "rule_nodes_deleted": 0,
                "structured_rules_deleted": 0,
                "outline_profiles_deleted": 0,
                "chunk_confirmations_deleted": 0,
            }

        score_item_ids = [
            row[0]
            for row in db.query(ScoreItem.id)
            .filter(ScoreItem.evaluation_task_id.in_(task_ids))
            .all()
        ]
        downstream = self._delete_downstream_of_score_item_ids(db, score_item_ids)

        ai_scores_deleted = (
            db.query(AIScoreResult)
            .filter(AIScoreResult.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        evidence_deleted = (
            db.query(EvidenceCandidate)
            .filter(EvidenceCandidate.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        rule_nodes_deleted = self._delete_rule_nodes_by_task_ids(db, task_ids)
        score_items_deleted = (
            db.query(ScoreItem)
            .filter(ScoreItem.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        structured_rules_deleted = (
            db.query(StructuredScoreRule)
            .filter(StructuredScoreRule.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        outline_profiles_deleted = (
            db.query(DocumentOutlineProfile)
            .filter(DocumentOutlineProfile.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        chunk_confirmations_deleted = (
            db.query(ChunkStrategyConfirmation)
            .filter(ChunkStrategyConfirmation.evaluation_task_id.in_(task_ids))
            .delete(synchronize_session=False)
        )
        db.flush()
        return {
            "ai_scores_deleted": ai_scores_deleted + downstream["ai_scores_deleted"],
            "evidence_deleted": evidence_deleted + downstream["evidence_deleted"],
            "score_items_deleted": score_items_deleted,
            "rule_nodes_deleted": rule_nodes_deleted,
            "structured_rules_deleted": structured_rules_deleted,
            "outline_profiles_deleted": outline_profiles_deleted,
            "chunk_confirmations_deleted": chunk_confirmations_deleted,
        }

    def _cleanup_selection_hash_confirmations(
        self,
        db: Session,
        project_id: int,
        selection_hashes: list[str],
    ) -> int:
        if not selection_hashes:
            return 0
        deleted = (
            db.query(ChunkStrategyConfirmation)
            .filter(
                ChunkStrategyConfirmation.project_id == project_id,
                ChunkStrategyConfirmation.selection_hash.in_(selection_hashes),
            )
            .delete(synchronize_session=False)
        )
        if deleted:
            db.flush()
        return deleted

    def _purge_file_outline_profiles(self, db: Session, file_id: int) -> int:
        deleted = (
            db.query(DocumentOutlineProfile)
            .filter(DocumentOutlineProfile.file_id == file_id)
            .delete(synchronize_session=False)
        )
        if deleted:
            db.flush()
        return deleted

    def delete_uploaded_file(self, db: Session, file_id: int) -> dict:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")

        project_id = uploaded_file.project_id
        is_tender = uploaded_file.file_type == "tender"
        chunk_ids = [
            row[0] for row in db.query(DocumentChunk.id).filter(DocumentChunk.file_id == file_id).all()
        ]
        score_item_ids = self._collect_score_item_ids(db, file_id, chunk_ids)

        from app.services.evaluation_workflow_service import evaluation_workflow_service

        matched_tasks = self._tasks_containing_file(db, project_id, file_id)
        affected_hashes = self._selection_hashes_for_tasks(matched_tasks)
        report_paths = evaluation_workflow_service.collect_report_paths_from_tasks(matched_tasks)
        task_ids = [task.id for task in matched_tasks]
        if any(task.status in {"running", "awaiting_confirmation"} for task in matched_tasks):
            raise FileInUse("文件仍参与评标，请先结束或取消任务")
        if task_ids and db.query(EvaluationHistoryRun.id).filter(
            EvaluationHistoryRun.source_evaluation_task_id.in_(task_ids)
        ).first():
            raise FileInUse("文件已关联评标历史，为保留报告与复核记录，不能单独删除")

        logger.info(
            "开始删除文件：file_id=%s filename=%s project_id=%s file_type=%s related_task_ids=%s "
            "chunk_ids_count=%s score_item_ids_count=%s affected_hashes=%s",
            file_id,
            uploaded_file.original_filename,
            project_id,
            uploaded_file.file_type,
            task_ids,
            len(chunk_ids),
            len(score_item_ids),
            affected_hashes,
        )

        result = {
            "file_id": file_id,
            "filename": uploaded_file.original_filename,
            "related_task_ids": task_ids,
            "deleted_tasks": 0,
            "deleted_chunks": 0,
            "deleted_evidences": 0,
            "deleted_scores": 0,
            "deleted_structured_rules": 0,
            "deleted_score_items": 0,
            "deleted_rule_nodes": 0,
            "deleted_parsed_documents": 0,
            "deleted_outline_profiles": 0,
            "deleted_chunk_confirmations": 0,
            "deleted_vectors": 0,
            "deleted_reports": 0,
            "physical_file_deleted": False,
            "deleted_upload_paths": [],
        }

        try:
            for selection_hash in affected_hashes:
                cleanup = self._cleanup_selection_hash_data(db, project_id, selection_hash)
                result["deleted_scores"] += cleanup["ai_scores_deleted"]
                result["deleted_evidences"] += cleanup["evidence_deleted"]
                result["deleted_rule_nodes"] += cleanup["rule_nodes_deleted"]
                result["deleted_score_items"] += cleanup["score_items_deleted"]
                result["deleted_structured_rules"] += cleanup["structured_rules_deleted"]

            result["deleted_chunk_confirmations"] += self._cleanup_selection_hash_confirmations(
                db,
                project_id,
                affected_hashes,
            )

            if not is_tender:
                evidence_query = db.query(EvidenceCandidate).filter(EvidenceCandidate.bid_file_id == file_id)
                if affected_hashes:
                    evidence_query = evidence_query.filter(
                        EvidenceCandidate.selection_hash.in_(affected_hashes)
                    )
                result["deleted_evidences"] += evidence_query.delete(synchronize_session=False)

            if chunk_ids:
                result["deleted_evidences"] += (
                    db.query(EvidenceCandidate)
                    .filter(EvidenceCandidate.chunk_id.in_(chunk_ids))
                    .delete(synchronize_session=False)
                )

            score_purge = self._purge_file_score_items(db, file_id, chunk_ids)
            result["deleted_scores"] += score_purge["ai_scores_deleted"]
            result["deleted_evidences"] += score_purge["evidence_deleted"]
            result["deleted_score_items"] += score_purge["score_items_deleted"]

            result["deleted_rule_nodes"] += self._purge_file_rule_nodes(db, file_id)

            result["deleted_structured_rules"] += (
                db.query(StructuredScoreRule)
                .filter(StructuredScoreRule.file_id == file_id)
                .delete(synchronize_session=False)
            )

            task_cleanup = self._cleanup_task_bound_data(db, task_ids)
            result["deleted_scores"] += task_cleanup["ai_scores_deleted"]
            result["deleted_evidences"] += task_cleanup["evidence_deleted"]
            result["deleted_rule_nodes"] += task_cleanup["rule_nodes_deleted"]
            result["deleted_score_items"] += task_cleanup["score_items_deleted"]
            result["deleted_structured_rules"] += task_cleanup["structured_rules_deleted"]
            result["deleted_outline_profiles"] += task_cleanup["outline_profiles_deleted"]
            result["deleted_chunk_confirmations"] += task_cleanup["chunk_confirmations_deleted"]

            logger.info(
                "任务关联数据已清理：file_id=%s related_task_ids=%s "
                "chunk_strategy_confirmations=%s outline_profiles=%s "
                "evidence_candidates=%s ai_score_results=%s evaluation_tasks_pending=%s",
                file_id,
                task_ids,
                result["deleted_chunk_confirmations"],
                result["deleted_outline_profiles"],
                result["deleted_evidences"],
                result["deleted_scores"],
                len(task_ids),
            )

            result["deleted_rule_nodes"] += self._purge_file_rule_nodes(db, file_id)

            result["deleted_chunks"] = (
                db.query(DocumentChunk).filter(DocumentChunk.file_id == file_id).delete(synchronize_session=False)
            )
            result["deleted_parsed_documents"] = (
                db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).delete(synchronize_session=False)
            )

            result["deleted_outline_profiles"] += self._purge_file_outline_profiles(db, file_id)

            result["deleted_tasks"] = evaluation_workflow_service.remove_tasks_for_file_deletion(
                db,
                project_id,
                file_id,
            )

            self._ensure_file_references_cleared(db, file_id, chunk_ids)

            db.delete(uploaded_file)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception(
                "删除文件失败：file_id=%s project_id=%s error=%s",
                file_id,
                project_id,
                exc,
            )
            raise ValueError(f"删除文件失败：{exc}") from exc

        # Never publish irreversible storage changes before the database commits.
        result["deleted_reports"] = self._remove_report_files(report_paths)
        try:
            result["deleted_vectors"] = vector_store_service.delete_by_file_id(project_id, file_id)
        except Exception:
            logger.exception("数据库已提交，向量清理待重试 project_id=%s file_id=%s", project_id, file_id)
            result["vector_cleanup_pending"] = True
        upload_path = Path(uploaded_file.file_path)
        parsed_dir = settings.parsed_results_root_path / str(project_id) / str(file_id)
        result["deleted_upload_paths"] = [
            str(upload_path),
            str(parsed_dir),
        ]
        result["physical_file_deleted"] = self._remove_physical_files(uploaded_file, project_id, file_id)
        attachment_pdf_service.remove_file_cache(project_id, file_id)

        logger.info(
            "文件删除完成：file_id=%s filename=%s project_id=%s related_task_ids=%s "
            "deleted_chunk_confirmations=%s deleted_outline_profiles=%s "
            "deleted_evidences=%s deleted_scores=%s deleted_score_items=%s "
            "deleted_rule_nodes=%s deleted_chunks=%s deleted_parsed_documents=%s "
            "deleted_tasks=%s deleted_vectors=%s deleted_upload_paths=%s physical_file_deleted=%s",
            file_id,
            uploaded_file.original_filename,
            project_id,
            task_ids,
            result["deleted_chunk_confirmations"],
            result["deleted_outline_profiles"],
            result["deleted_evidences"],
            result["deleted_scores"],
            result["deleted_score_items"],
            result["deleted_rule_nodes"],
            result["deleted_chunks"],
            result["deleted_parsed_documents"],
            result["deleted_tasks"],
            result["deleted_vectors"],
            result["deleted_upload_paths"],
            result["physical_file_deleted"],
        )
        return result

    def _remove_report_files(self, report_paths: list[Path]) -> int:
        deleted = 0
        for report_path in report_paths:
            if not report_path.exists():
                continue
            try:
                report_path.unlink()
                deleted += 1
            except OSError as exc:
                logger.warning("删除报告文件失败：%s error=%s", report_path, exc)
        return deleted

    def _remove_physical_files(self, uploaded_file: UploadedFile, project_id: int, file_id: int) -> bool:
        deleted_any = False
        file_path = Path(uploaded_file.file_path)
        if file_path.exists():
            try:
                file_path.unlink()
                deleted_any = True
            except OSError as exc:
                logger.warning("删除上传文件失败：%s error=%s", file_path, exc)

        parsed_dir = settings.parsed_results_root_path / str(project_id) / str(file_id)
        if parsed_dir.exists():
            try:
                shutil.rmtree(parsed_dir)
                deleted_any = True
            except OSError as exc:
                logger.warning("删除解析目录失败：%s error=%s", parsed_dir, exc)
        return deleted_any


file_delete_service = FileDeleteService()
