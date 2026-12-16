import logging
import math
import time

from app.core.config import settings
from app.services.company_model_http import post_json

logger = logging.getLogger(__name__)


class EmbeddingService:
    def __init__(self):
        self.provider = settings.EMBEDDING_PROVIDER.strip().lower()
        self.model_source = settings.embedding_model_source
        self.device = settings.EMBEDDING_DEVICE
        self.api_url = settings.EMBEDDING_API_URL.strip()
        self.api_timeout = settings.EMBEDDING_API_TIMEOUT
        self.model = None

    def _load_model(self):
        if self.model is not None:
            return self.model

        try:
            from sentence_transformers import SentenceTransformer
        except Exception as exc:
            raise RuntimeError(f"Embedding 依赖加载失败，请确认已安装 sentence-transformers：{exc}") from exc

        try:
            self.model = SentenceTransformer(
                self.model_source,
                device=self.device,
                trust_remote_code=True,
            )
            return self.model
        except Exception as exc:
            raise RuntimeError(f"Embedding 模型加载失败：{self.model_source}，错误：{exc}") from exc

    def encode_text(self, text: str) -> list[float]:
        vectors = self.encode_texts(text)
        return vectors[0] if vectors else []

    def encode_texts(self, texts: list[str] | str) -> list[list[float]]:
        if isinstance(texts, str):
            texts = [texts]

        valid_texts = [text.strip() for text in texts if isinstance(text, str) and text.strip()]
        if not valid_texts:
            return []

        if self.provider == "remote":
            return self._encode_texts_remote(valid_texts)
        if self.provider == "company_api":
            return self._encode_texts_company(valid_texts)
        if self.provider != "local":
            raise RuntimeError("未知 Embedding provider")

        model = self._load_model()
        try:
            embeddings = model.encode(
                valid_texts,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            raise RuntimeError(f"Embedding 生成失败：{exc}") from exc
        return embeddings.tolist()

    def _encode_texts_company(self, texts: list[str]) -> list[list[float]]:
        if settings.EMBEDDING_RESPONSE_FORMAT != "openai_data_indexed":
            raise RuntimeError("Embedding 响应格式尚未在真实接口验证；禁止建立新索引")
        _, data = post_json(
            self.api_url, {"model": settings.EMBEDDING_MODEL_NAME, "input": texts},
            key=settings.EMBEDDING_API_KEY, scheme=settings.EMBEDDING_AUTH_SCHEME,
            timeout=self.api_timeout,
        )
        return self.parse_company_embeddings(data, len(texts))

    @staticmethod
    def parse_company_embeddings(data: dict, expected: int) -> list[list[float]]:
        rows = data.get("data")
        if not isinstance(rows, list) or len(rows) != expected:
            raise RuntimeError("Embedding 响应 data 数量与输入不一致")
        vectors: list[list[float] | None] = [None] * expected
        dimension = None
        for row in rows:
            if not isinstance(row, dict) or type(row.get("index")) is not int:
                raise RuntimeError("Embedding 响应缺少明确的 index；不能确认批量顺序")
            index = row["index"]
            values = row.get("embedding")
            if index < 0 or index >= expected or vectors[index] is not None or not isinstance(values, list) or not values:
                raise RuntimeError("Embedding 响应索引或向量无效")
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
                raise RuntimeError("Embedding 向量包含非有限数值")
            dimension = dimension or len(values)
            if len(values) != dimension:
                raise RuntimeError("Embedding 向量维度不一致")
            vectors[index] = [float(value) for value in values]
        if any(vector is None for vector in vectors):
            raise RuntimeError("Embedding 响应存在缺失索引")
        return vectors

    def _encode_texts_remote(self, texts: list[str]) -> list[list[float]]:
        if not self.api_url:
            raise RuntimeError("远程 Embedding API 未配置，请设置 EMBEDDING_API_URL")

        try:
            import requests
        except Exception as exc:
            raise RuntimeError(f"远程 Embedding 依赖加载失败，请确认已安装 requests：{exc}") from exc

        payload = {
            "input": texts,
            "input_type": "document",
            "dimension": 1024,
            "normalize": True,
        }
        request_kwargs = {"json": payload}
        if self.api_timeout is not None:
            request_kwargs["timeout"] = self.api_timeout
        started_at = time.perf_counter()
        try:
            response = requests.post(self.api_url, **request_kwargs)
            response.raise_for_status()
            data = response.json()
            logger.info(
                "远程 Embedding 调用成功 elapsed=%.3fs status=%s timeout=%s",
                time.perf_counter() - started_at,
                response.status_code,
                self.api_timeout,
            )
        except Exception as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            logger.warning(
                "远程 Embedding 调用失败 elapsed=%.3fs status=%s timeout=%s error_type=%s",
                time.perf_counter() - started_at,
                status_code,
                self.api_timeout,
                type(exc).__name__,
            )
            raise RuntimeError(f"远程 Embedding API 调用失败：{type(exc).__name__}") from exc

        embeddings = self._extract_embeddings(data)
        if len(embeddings) != len(texts):
            raise RuntimeError(f"远程 Embedding 返回数量不一致：期望 {len(texts)}，实际 {len(embeddings)}")
        return embeddings

    def _extract_embeddings(self, data) -> list[list[float]]:
        if isinstance(data, dict):
            if isinstance(data.get("data"), list):
                values = []
                for item in data["data"]:
                    if isinstance(item, dict) and isinstance(item.get("embedding"), list):
                        values.append([float(value) for value in item["embedding"]])
                    elif isinstance(item, list):
                        values.append([float(value) for value in item])
                if values:
                    return values
            for key in ("embeddings", "vectors"):
                if isinstance(data.get(key), list):
                    return [[float(value) for value in item] for item in data[key]]
            if isinstance(data.get("embedding"), list):
                return [[float(value) for value in data["embedding"]]]
        if isinstance(data, list):
            return [[float(value) for value in item] for item in data]
        raise RuntimeError("远程 Embedding API 返回格式无法识别")


embedding_service = EmbeddingService()
