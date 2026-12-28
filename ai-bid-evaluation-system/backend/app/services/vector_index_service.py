import logging

from sqlalchemy.orm import Session

from app.models.document_chunk import DocumentChunk
from app.services.chunk_versions import chunk_filter, index_scope
from app.models.uploaded_file import UploadedFile
from app.services.embedding_service import embedding_service
from app.services.vector_store_service import vector_store_service


logger = logging.getLogger(__name__)


class VectorIndexService:
    def index_project_bid_chunks(
        self,
        db: Session,
        project_id: int,
        bid_file_id: int | None = None,
        bid_file_ids: list[int] | None = None,
        *,
        selection_hash: str | None = None,
    ) -> int:
        db.expire_all()
        if bid_file_ids:
            resolved_bid_file_ids = list(bid_file_ids)
        elif bid_file_id is not None:
            resolved_bid_file_ids = [bid_file_id]
        else:
            resolved_bid_file_ids = [
                row[0]
                for row in db.query(UploadedFile.id)
                .filter(UploadedFile.project_id == project_id, UploadedFile.file_type == "bid")
                .all()
            ]
        bid_file_ids = resolved_bid_file_ids
        if not bid_file_ids:
            raise ValueError("请先上传投标文件")

        chunks = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.project_id == project_id, chunk_filter(db, bid_file_ids, selection_hash))
            .order_by(DocumentChunk.file_id.asc(), DocumentChunk.chunk_index.asc())
            .all()
        )
        if not chunks:
            raise ValueError("请先生成投标文件切片")

        chunk_ids = [chunk.id for chunk in chunks]
        documents = [f"{chunk.title_path}\n{chunk.content}" for chunk in chunks]
        logger.info(
            "建立向量索引：project_id=%s bid_files=%s chunk_count=%s chunk_ids_sample=%s",
            project_id,
            len(bid_file_ids),
            len(chunk_ids),
            chunk_ids[:5],
        )

        try:
            if embedding_service.provider == "company_api":
                embeddings = [vector for start in range(0, len(documents), 16)
                              for vector in embedding_service.encode_texts(documents[start:start + 16])]
            else:
                embeddings = embedding_service.encode_texts(documents)
            records = [
                self._build_vector_record(chunks[index], documents[index], embeddings[index])
                for index in range(len(chunks))
            ]
            indexed_count = vector_store_service.upsert_chunks(
                project_id, records, selection_hash=index_scope(db, selection_hash)
            )
        except Exception as exc:
            self._mark_embedding_status(db, chunk_ids, status="failed", error=str(exc))
            db.commit()
            raise

        self._mark_embedding_status(db, chunk_ids, status="indexed", error=None)
        db.commit()
        logger.info("向量索引完成：project_id=%s indexed_count=%s", project_id, indexed_count)
        return indexed_count

    def _mark_embedding_status(
        self,
        db: Session,
        chunk_ids: list[int],
        *,
        status: str,
        error: str | None,
    ) -> None:
        if not chunk_ids:
            return
        db.query(DocumentChunk).filter(DocumentChunk.id.in_(chunk_ids)).update(
            {
                DocumentChunk.embedding_status: status,
                DocumentChunk.embedding_error: error,
            },
            synchronize_session=False,
        )

    def _build_vector_record(self, chunk: DocumentChunk, document: str, embedding: list[float]) -> dict:
        return {
            "id": str(chunk.id),
            "embedding": embedding,
            "document": document,
            "metadata": {
                "project_id": chunk.project_id,
                "file_id": chunk.file_id,
                "chunk_id": chunk.id,
                "chunk_index": chunk.chunk_index,
                "title_path": chunk.title_path,
                "page_start": chunk.page_start or 0,
                "page_end": chunk.page_end or 0,
                "chunk_type": chunk.chunk_type,
            },
        }


vector_index_service = VectorIndexService()
