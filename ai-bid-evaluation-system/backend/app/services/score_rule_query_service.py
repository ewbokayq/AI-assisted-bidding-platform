import logging

from sqlalchemy.orm import Session

from app.services.score_rule_tree_builder import build_rule_tree, build_tree_from_score_items
from app.models.evaluation_task import EvaluationTask
from app.models.score_item import ScoreItem
from app.models.score_rule_node import ScoreRuleNode
from app.services.evaluation_workflow_service import evaluation_workflow_service


logger = logging.getLogger(__name__)


class ScoreRuleQueryService:
    def load_score_rule_tree(
        self,
        db: Session,
        *,
        project_id: int | None = None,
        evaluation_task_id: int | None = None,
        selection_hash: str | None = None,
        file_id: int | None = None,
        dedupe: bool = True,
    ) -> list[dict]:
        resolved_project_id, resolved_hash, resolved_task_id = self._resolve_scope(
            db,
            project_id=project_id,
            evaluation_task_id=evaluation_task_id,
            selection_hash=selection_hash,
        )
        logger.info(
            "查询评分规则树：project_id=%s evaluation_task_id=%s selection_hash=%s file_id=%s resolved_task_id=%s resolved_hash=%s",
            resolved_project_id,
            evaluation_task_id,
            selection_hash,
            file_id,
            resolved_task_id,
            (resolved_hash or "")[:16] if resolved_hash else None,
        )

        nodes = self._query_rule_nodes(
            db,
            project_id=resolved_project_id,
            evaluation_task_id=resolved_task_id,
            selection_hash=resolved_hash,
            file_id=file_id,
        )
        if nodes:
            if dedupe:
                nodes = self._dedupe_rule_nodes(nodes)
            return build_rule_tree(nodes)

        items = self._query_score_items(
            db,
            project_id=resolved_project_id,
            evaluation_task_id=resolved_task_id,
            selection_hash=resolved_hash,
            file_id=file_id,
        )
        if dedupe:
            items = self._dedupe_score_items(items)
        return build_tree_from_score_items(items)

    def _resolve_scope(
        self,
        db: Session,
        *,
        project_id: int | None,
        evaluation_task_id: int | None,
        selection_hash: str | None,
    ) -> tuple[int | None, str | None, int | None]:
        if evaluation_task_id:
            task = db.query(EvaluationTask).filter(EvaluationTask.id == evaluation_task_id).first()
            if not task:
                raise ValueError("评标任务不存在")
            resolved_hash = task.selection_hash
            if not resolved_hash:
                tender_ids, bid_ids = evaluation_workflow_service._read_selected_file_ids(task)
                if tender_ids and bid_ids:
                    resolved_hash = evaluation_workflow_service.compute_selection_hash(
                        task.project_id,
                        tender_ids,
                        bid_ids,
                    )
            return task.project_id, resolved_hash, task.id

        resolved_hash = selection_hash
        resolved_project_id = project_id

        if resolved_project_id and not resolved_hash:
            task = (
                db.query(EvaluationTask)
                .filter(
                    EvaluationTask.project_id == resolved_project_id,
                    EvaluationTask.status == "completed",
                    EvaluationTask.selection_hash.isnot(None),
                )
                .order_by(EvaluationTask.update_time.desc())
                .first()
            )
            if task:
                resolved_hash = task.selection_hash
                return resolved_project_id, resolved_hash, task.id

        return resolved_project_id, resolved_hash, None

    def _query_rule_nodes(
        self,
        db: Session,
        *,
        project_id: int | None,
        evaluation_task_id: int | None,
        selection_hash: str | None,
        file_id: int | None,
    ) -> list[ScoreRuleNode]:
        if not project_id and not evaluation_task_id:
            return []

        query = db.query(ScoreRuleNode)
        if evaluation_task_id:
            query = query.filter(ScoreRuleNode.evaluation_task_id == evaluation_task_id)
        elif selection_hash and project_id:
            query = query.filter(
                ScoreRuleNode.project_id == project_id,
                ScoreRuleNode.selection_hash == selection_hash,
            )
        elif project_id:
            query = query.filter(
                ScoreRuleNode.project_id == project_id,
                ScoreRuleNode.selection_hash.is_(None),
            )
        else:
            return []

        if file_id:
            query = query.filter(ScoreRuleNode.file_id == file_id)

        return query.order_by(
            ScoreRuleNode.file_id.asc(),
            ScoreRuleNode.level.asc(),
            ScoreRuleNode.id.asc(),
        ).all()

    def _query_score_items(
        self,
        db: Session,
        *,
        project_id: int | None,
        evaluation_task_id: int | None,
        selection_hash: str | None,
        file_id: int | None,
    ) -> list[ScoreItem]:
        if not project_id and not evaluation_task_id:
            return []

        query = db.query(ScoreItem).filter(ScoreItem.live_clause())
        if evaluation_task_id:
            query = query.filter(ScoreItem.evaluation_task_id == evaluation_task_id)
        elif selection_hash and project_id:
            query = query.filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash == selection_hash,
            )
        elif project_id:
            query = query.filter(
                ScoreItem.project_id == project_id,
                ScoreItem.selection_hash.is_(None),
            )
        else:
            return []

        if file_id:
            query = query.filter(ScoreItem.file_id == file_id)

        return query.order_by(ScoreItem.file_id.asc(), ScoreItem.item_index.asc()).all()

    def _dedupe_rule_nodes(self, nodes: list[ScoreRuleNode]) -> list[ScoreRuleNode]:
        return nodes

    def _dedupe_score_items(self, items: list[ScoreItem]) -> list[ScoreItem]:
        return items

    def _node_dedupe_key(self, node: ScoreRuleNode) -> tuple:
        if node.node_type == "category":
            return (
                node.file_id,
                "category",
                (node.category or "").strip(),
                (node.title or "").strip(),
            )
        return (
            node.file_id,
            (node.category or "").strip(),
            (node.title or "").strip(),
            str(node.max_score or 0),
            (node.score_rule or "").strip(),
            node.source_page_start,
            node.source_page_end,
        )


score_rule_query_service = ScoreRuleQueryService()
