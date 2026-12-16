from app.core.config import settings


class VectorStoreService:
    def __init__(self):
        self.persist_dir = settings.chroma_persist_path

    def _client(self):
        try:
            import chromadb
        except Exception as exc:
            raise RuntimeError(f"Chroma 依赖加载失败，请确认已安装 chromadb：{exc}") from exc

        self.persist_dir.mkdir(parents=True, exist_ok=True)
        try:
            return chromadb.PersistentClient(path=str(self.persist_dir))
        except Exception as exc:
            raise RuntimeError(f"Chroma 初始化失败：{exc}") from exc

    def collection_name(
        self,
        project_id: int,
        *,
        company_index: bool | None = None,
        selection_hash: str | None = None,
    ) -> str:
        if company_index is None:
            company_index = settings.EMBEDDING_PROVIDER == "company_api"
        suffix = ""
        if selection_hash:
            # Isolate concurrent file-combo indexes within one project.
            suffix = f"_sel_{str(selection_hash)[:16]}"
        if company_index:
            return f"project_{project_id}_bid_chunks_{settings.EMBEDDING_INDEX_NAMESPACE}{suffix}"
        return f"project_{project_id}_bid_chunks{suffix}"

    def get_collection(
        self,
        project_id: int,
        *,
        company_index: bool | None = None,
        selection_hash: str | None = None,
    ):
        client = self._client()
        collection = client.get_or_create_collection(
            name=self.collection_name(
                project_id, company_index=company_index, selection_hash=selection_hash
            ),
            metadata={"hnsw:space": "cosine", "embedding_model": settings.EMBEDDING_MODEL_NAME},
        )
        if (company_index is True or (company_index is None and settings.EMBEDDING_PROVIDER == "company_api")) \
                and (collection.metadata or {}).get("embedding_model") != settings.EMBEDDING_MODEL_NAME:
            raise RuntimeError("新向量 collection 的模型标识不匹配，禁止混用")
        return collection

    def upsert_chunks(
        self,
        project_id: int,
        records: list[dict],
        *,
        selection_hash: str | None = None,
    ) -> int:
        if not records:
            return 0

        collection = self.get_collection(project_id, selection_hash=selection_hash)
        try:
            collection.upsert(
                ids=[record["id"] for record in records],
                embeddings=[record["embedding"] for record in records],
                documents=[record["document"] for record in records],
                metadatas=[record["metadata"] for record in records],
            )
        except Exception as exc:
            raise RuntimeError(f"Chroma 写入失败：{exc}") from exc
        return len(records)

    def delete_chunk_ids(self, project_id: int, chunk_ids: list[int]) -> int:
        if not chunk_ids:
            return 0
        try:
            collection = self.get_collection(project_id)
        except Exception:
            return 0
        ids = [str(chunk_id) for chunk_id in chunk_ids]
        try:
            if collection.count() == 0:
                return 0
            collection.delete(ids=ids)
        except Exception as exc:
            raise RuntimeError(f"Chroma 删除向量失败：{exc}") from exc
        return len(ids)

    def delete_collection(self, project_id: int) -> bool:
        """Delete the default project collection (legacy single-collection path)."""
        return self.delete_project_collections(project_id) > 0

    def delete_project_collections(self, project_id: int) -> int:
        """Delete all Chroma collections owned by this project (incl. selection_hash variants)."""
        logger = __import__("logging").getLogger(__name__)
        deleted = 0
        try:
            client = self._client()
        except Exception as exc:
            logger.warning(
                "Chroma 初始化失败，跳过项目向量清理：project_id=%s error=%s",
                project_id,
                exc,
            )
            return 0

        prefix = f"project_{project_id}_"
        names: list[str] = []
        try:
            collections = client.list_collections()
            for item in collections:
                name = getattr(item, "name", None) or str(item)
                if name.startswith(prefix):
                    names.append(name)
            # Also try known default names in case list is empty/partial.
            for candidate in (
                self.collection_name(project_id),
                self.collection_name(project_id, company_index=True),
                self.collection_name(project_id, company_index=False),
            ):
                if candidate not in names:
                    names.append(candidate)
        except Exception as exc:
            logger.warning(
                "Chroma list_collections 失败：project_id=%s error=%s",
                project_id,
                exc,
            )
            names = [
                self.collection_name(project_id),
                self.collection_name(project_id, company_index=True),
                self.collection_name(project_id, company_index=False),
            ]

        for name in names:
            if not name.startswith(prefix):
                continue
            try:
                client.delete_collection(name)
                deleted += 1
            except Exception as exc:
                logger.warning(
                    "Chroma 删除项目 collection 失败（将忽略）：project_id=%s name=%s error=%s",
                    project_id,
                    name,
                    exc,
                )
        return deleted

    def delete_by_file_id(self, project_id: int, file_id: int) -> int:
        try:
            collection = self.get_collection(project_id)
        except Exception:
            return 0
        try:
            if collection.count() == 0:
                return 0
            before = collection.count()
            collection.delete(where={"file_id": file_id})
            after = collection.count()
            return max(0, before - after)
        except Exception as exc:
            logger = __import__("logging").getLogger(__name__)
            logger.warning(
                "Chroma 按 file_id 删除向量失败（将忽略）：project_id=%s file_id=%s error=%s",
                project_id,
                file_id,
                exc,
            )
            return 0

    def search(
        self,
        project_id: int,
        query_embedding: list[float],
        top_k: int = 5,
        *,
        selection_hash: str | None = None,
    ) -> list[dict]:
        if settings.EMBEDDING_PROVIDER == "company_api" and not settings.EMBEDDING_INDEX_ACTIVE:
            raise RuntimeError("新 Embedding 索引尚未验证并启用；禁止查询旧 BGE 索引")
        collection = self.get_collection(project_id, selection_hash=selection_hash)
        try:
            count = collection.count()
        except Exception as exc:
            raise RuntimeError(f"Chroma 查询失败：{exc}") from exc
        if count == 0:
            raise ValueError("请先建立向量索引")

        try:
            result = collection.query(
                query_embeddings=[query_embedding],
                n_results=top_k,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:
            raise RuntimeError(f"Chroma 查询失败：{exc}") from exc

        matches = []
        ids = result.get("ids", [[]])[0]
        documents = result.get("documents", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]
        for index, item_id in enumerate(ids):
            distance = distances[index] if index < len(distances) else 1
            matches.append(
                {
                    "id": item_id,
                    "document": documents[index] if index < len(documents) else "",
                    "metadata": metadatas[index] if index < len(metadatas) else {},
                    "similarity_score": max(0.0, min(1.0, 1 - float(distance))),
                }
            )
        return matches


vector_store_service = VectorStoreService()
