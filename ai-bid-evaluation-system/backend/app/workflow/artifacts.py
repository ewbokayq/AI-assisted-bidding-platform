"""Freeze step results independently from workflow scheduling."""
import logging
from pathlib import Path

from app.services.chunk_versions import chunk_filter, index_scope, read_version
from app.services.vector_store_service import vector_store_service

logger = logging.getLogger(__name__)


def freeze_step_artifacts(db, task, step_key, *, context, steps, selected_ids, chunk_mode) -> None:
    """Persist immutable step artifacts for the current history run."""
    try:
        from app.services.evaluation_artifact_store import evaluation_artifact_store
        from app.services.evaluation_history_service import evaluation_history_service

        history_run_id = context.get("history_run_id")
        if not history_run_id:
            return
        run = evaluation_history_service.get_run(db, task.project_id, int(history_run_id))
        if not run or not run.run_instance_id:
            return

        step = next((item for item in steps if item.get("key") == step_key), None)
        result = (step or {}).get("result") if isinstance((step or {}).get("result"), dict) else {}

        if step_key == "parse_files":
            from app.models.parsed_document import ParsedDocument
            from app.models.uploaded_file import UploadedFile

            file_ids = list(dict.fromkeys([*(context.get("tender_file_ids") or []), *(context.get("bid_file_ids") or [])]))
            if not file_ids:
                tender_ids, bid_ids = selected_ids
                file_ids = [*tender_ids, *bid_ids]
            docs = (
                db.query(ParsedDocument)
                .filter(ParsedDocument.file_id.in_(file_ids))
                .all()
                if file_ids
                else []
            )
            summary = []
            file_map = {f.id: f for f in db.query(UploadedFile).filter(UploadedFile.id.in_(file_ids))}
            for doc in docs:
                uploaded = file_map.get(doc.file_id)
                summary.append(
                    {
                        "file_id": doc.file_id,
                        "file_name": uploaded.original_filename if uploaded else None,
                        "parse_status": doc.parse_status,
                        "parser": getattr(doc, "parser", None),
                        "json_path": doc.json_path,
                        "markdown_path": getattr(doc, "markdown_path", None),
                        "error_message": doc.error_message,
                    }
                )
                if doc.json_path:
                    parent = Path(doc.json_path).parent
                    evaluation_artifact_store.copy_tree(
                        db,
                        history_run=run,
                        step_key=step_key,
                        artifact_type="parse_bundle",
                        name=f"file_{doc.file_id}",
                        source_dir=parent,
                        dest_subdir=f"parse/{doc.file_id}",
                        meta={"file_id": doc.file_id, "parse_status": doc.parse_status},
                    )
            evaluation_artifact_store.write_json(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="parse_summary",
                name="summary",
                payload={"files": summary, "result": result},
            )
        elif step_key in {"recognize_outline", "confirm_outline_strategy"}:
            from app.services.document_outline_service import document_outline_service

            profiles = document_outline_service.list_profiles_by_task(db, task.id)
            file_ids = [profile.file_id for profile in profiles]
            from app.models.uploaded_file import UploadedFile

            file_map = {
                item.id: item
                for item in (
                    db.query(UploadedFile).filter(UploadedFile.id.in_(file_ids)).all() if file_ids else []
                )
            }
            serialized = [
                document_outline_service.serialize_profile(
                    profile, uploaded_file=file_map.get(profile.file_id)
                )
                for profile in profiles
            ]
            artifact_type = "outline_auto" if step_key == "recognize_outline" else "outline_confirmed"
            evaluation_artifact_store.write_json(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type=artifact_type,
                name="outline",
                payload={
                    "profiles": serialized,
                    "title_format_options": document_outline_service.title_format_options(),
                    "result": result,
                },
                subdir="outline",
            )
        elif step_key == "generate_chunks":
            from app.models.document_chunk import DocumentChunk

            tender_ids, bid_ids = selected_ids
            file_ids = [*tender_ids, *bid_ids]
            rows = []
            if file_ids:
                chunks = (
                    db.query(DocumentChunk)
                    .filter(chunk_filter(db, file_ids, task.selection_hash))
                    .order_by(DocumentChunk.file_id.asc(), DocumentChunk.chunk_index.asc())
                    .all()
                )
                for chunk in chunks:
                    rows.append(
                        {
                            "id": chunk.id,
                            "file_id": chunk.file_id,
                            "chunk_index": chunk.chunk_index,
                            "content": chunk.content,
                            "title_path": chunk.title_path,
                            "page_start": chunk.page_start,
                            "page_end": chunk.page_end,
                            "chunk_mode": chunk_mode(task, chunk.file_id),
                            "version_key": read_version(chunk.metadata_json),
                        }
                    )
            evaluation_artifact_store.write_jsonl(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="chunks_bundle",
                name="chunks",
                rows=rows,
                meta={"result": result},
                subdir="chunks",
            )
        elif step_key == "extract_score_rules":
            from app.services.score_rule_query_service import score_rule_query_service

            tree = score_rule_query_service.load_score_rule_tree(
                db,
                project_id=task.project_id,
                selection_hash=task.selection_hash,
                evaluation_task_id=task.id,
            )
            evaluation_artifact_store.write_json(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="score_rules",
                name="score_rules",
                payload={"score_tree": tree, "result": result},
            )
        elif step_key == "vector_index":
            evaluation_artifact_store.write_json(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="vector_meta",
                name="vector_meta",
                payload={
                    "result": result,
                    "collection": vector_store_service.collection_name(
                        task.project_id, selection_hash=index_scope(db, task.selection_hash)
                    ),
                    "model_selection": context.get("model_selection"),
                },
            )
        elif step_key == "reranker_search":
            # Freeze the full live candidate set for THIS run_instance_id before
            # any later same-hash re-run replaces evidence_candidates.
            from app.models.evidence_candidate import EvidenceCandidate
            from app.services.review_workbench_service import review_workbench_service

            candidates = (
                db.query(EvidenceCandidate)
                .filter(
                    EvidenceCandidate.project_id == task.project_id,
                    EvidenceCandidate.selection_hash == task.selection_hash,
                )
                .order_by(
                    EvidenceCandidate.score_item_id.asc(),
                    EvidenceCandidate.rerank_score.desc(),
                    EvidenceCandidate.match_score.desc(),
                    EvidenceCandidate.id.asc(),
                )
                .all()
            )
            rows = review_workbench_service.serialize_evidences(db, candidates)
            model_selection = context.get("model_selection") if isinstance(context.get("model_selection"), dict) else {}
            reranker_model = (
                (model_selection.get("effective") or {}).get("reranker")
                or (model_selection.get("selected") or {}).get("reranker")
            )
            evaluation_artifact_store.write_jsonl(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="rerank_evidence",
                name="evidence",
                rows=rows,
                meta={
                    "result": result,
                    "selection_hash": task.selection_hash,
                    "evaluation_task_id": task.id,
                    "run_instance_id": run.run_instance_id,
                    "reranker_model": reranker_model,
                    "evidence_count": len(rows),
                    "valid_count": sum(1 for row in rows if row.get("is_valid_evidence")),
                },
                subdir="rerank",
            )
        elif step_key == "ai_score":
            from app.services.review_workbench_service import review_workbench_service

            tender_ids, bid_ids = selected_ids
            workbench = review_workbench_service.get_project_workbench(
                db,
                task.project_id,
                tender_file_ids=tender_ids,
                bid_file_ids=bid_ids,
                light=False,
                allow_incomplete_task=True,
            )
            evaluation_artifact_store.write_json(
                db,
                history_run=run,
                step_key=step_key,
                artifact_type="ai_scores",
                name="ai_scores",
                payload=workbench or {},
            )
        elif step_key == "generate_report":
            excel_path = context.get("excel_path")
            word_path = context.get("word_path")
            if excel_path:
                evaluation_artifact_store.copy_file(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="report_excel",
                    name="excel",
                    source_file=Path(excel_path),
                    dest_subdir="reports",
                    meta={"excel_name": context.get("excel_name")},
                )
            if word_path:
                evaluation_artifact_store.copy_file(
                    db,
                    history_run=run,
                    step_key=step_key,
                    artifact_type="report_word",
                    name="word",
                    source_file=Path(word_path),
                    dest_subdir="reports",
                    meta={"word_name": context.get("word_name")},
                )
        db.commit()
    except Exception:
        logger.exception(
            "冻结步骤产物失败 task_id=%s step_key=%s",
            getattr(task, "id", None),
            step_key,
        )
        try:
            db.rollback()
        except Exception:
            pass
