import json
import logging
import math
import time

from app.core.config import settings
from app.services.company_model_http import post_json

logger = logging.getLogger(__name__)


class RerankerService:
    def __init__(self):
        self.provider = settings.RERANKER_PROVIDER.strip().lower()
        self.model_source = settings.reranker_model_source
        self.device = settings.RERANKER_DEVICE
        self.api_url = settings.RERANKER_API_URL.strip()
        self.api_timeout = settings.RERANKER_API_TIMEOUT
        self.tokenizer = None
        self.model = None
        self.torch = None

    def _load_model(self):
        if self.tokenizer is not None and self.model is not None and self.torch is not None:
            return self.tokenizer, self.model, self.torch

        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
        except Exception as exc:
            raise RuntimeError(f"Reranker 依赖加载失败，请确认已安装 transformers 和 torch：{exc}") from exc

        try:
            tokenizer = AutoTokenizer.from_pretrained(self.model_source)
            model = AutoModelForSequenceClassification.from_pretrained(self.model_source)
            model.eval()
            model.to(self.device)
        except Exception as exc:
            raise RuntimeError(f"Reranker 模型加载失败：{self.model_source}，错误：{exc}") from exc

        self.tokenizer = tokenizer
        self.model = model
        self.torch = torch
        return self.tokenizer, self.model, self.torch

    def rerank(self, query: str, candidates: list[dict], top_k: int = 10,
               *, score_item_id: int | None = None) -> list[dict]:
        if not candidates:
            return []

        query = (query or "").strip()
        if not query:
            if self.provider == "company_api":
                raise ValueError(f"Reranker query 为空：score_item_id={score_item_id}")
            return candidates[:top_k]

        candidate_texts = [self._build_candidate_text(candidate) for candidate in candidates]
        valid_texts = [text for text in candidate_texts if text]
        if not valid_texts:
            if self.provider == "company_api":
                raise ValueError(f"Reranker 候选文本全部为空：score_item_id={score_item_id} candidates={len(candidates)}")
            return []

        if self.provider == "remote":
            return self._rerank_remote(query, candidates, candidate_texts, top_k)
        if self.provider == "company_api":
            return self._rerank_company(query, candidates, candidate_texts, top_k,
                                        score_item_id=score_item_id)
        if self.provider != "local":
            raise RuntimeError("未知 Reranker provider")

        tokenizer, model, torch = self._load_model()

        try:
            inputs = tokenizer(
                [query] * len(valid_texts),
                text_pair=valid_texts,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            )
            inputs = {key: value.to(self.device) for key, value in inputs.items()}
            with torch.no_grad():
                logits = model(**inputs).logits
            scores = self._logits_to_scores(logits, torch)
        except Exception as exc:
            raise RuntimeError(f"Reranker 精排失败：{exc}") from exc

        reranked = []
        score_index = 0
        for candidate in candidates:
            if not self._build_candidate_text(candidate):
                continue
            item = candidate.copy()
            item["rerank_score"] = float(scores[score_index])
            reranked.append(item)
            score_index += 1

        reranked.sort(key=lambda item: item["rerank_score"], reverse=True)
        return reranked[:top_k]

    def _logits_to_scores(self, logits, torch) -> list[float]:
        if len(logits.shape) == 1:
            values = logits
        elif logits.shape[-1] == 1:
            values = logits.view(-1)
        else:
            values = logits[:, -1]
        return torch.sigmoid(values).detach().cpu().tolist()

    def _rerank_company(self, query: str, candidates: list[dict], candidate_texts: list[str], top_k: int,
                        *, score_item_id: int | None = None) -> list[dict]:
        valid_pairs = [(index, text) for index, text in enumerate(candidate_texts) if text]
        documents = [text for _, text in valid_pairs]
        payload = {"model": settings.RERANKER_MODEL_NAME, "query": query, "documents": documents}
        logger.info(
            "Reranker 请求规模 score_item_id=%s query_chars=%s query_bytes=%s "
            "candidates=%s valid_documents=%s empty_documents=%s max_document_chars=%s "
            "total_document_chars=%s estimated_json_bytes=%s",
            score_item_id, len(query), len(query.encode("utf-8")), len(candidates), len(documents),
            len(candidates) - len(documents), max(map(len, documents), default=0),
            sum(map(len, documents)), len(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
        )
        _, data = post_json(
            self.api_url,
            payload,
            key=settings.RERANKER_API_KEY, scheme=settings.RERANKER_AUTH_SCHEME,
            timeout=self.api_timeout,
        )
        results = data.get("results")
        if not isinstance(results, list) or not results:
            raise RuntimeError("Reranker 响应缺少 results")
        output, seen = [], set()
        for row in results:
            if not isinstance(row, dict) or type(row.get("index")) is not int:
                raise RuntimeError("Reranker 响应 index 无效")
            index, score = row["index"], row.get("relevance_score")
            if index < 0 or index >= len(valid_pairs) or index in seen or type(score) not in (int, float) or not math.isfinite(score):
                raise RuntimeError("Reranker 响应索引或分值无效")
            seen.add(index)
            item = candidates[valid_pairs[index][0]].copy()
            item["rerank_score"] = float(score)
            output.append(item)
        output.sort(key=lambda item: item["rerank_score"], reverse=True)
        return output[:top_k]

    def _build_candidate_text(self, candidate: dict) -> str:
        title_path = (candidate.get("title_path") or "").strip()
        content = (candidate.get("content") or "").strip()
        return "\n".join(item for item in [title_path, content] if item)

    def _rerank_remote(
        self,
        query: str,
        candidates: list[dict],
        candidate_texts: list[str],
        top_k: int,
    ) -> list[dict]:
        if not self.api_url:
            raise RuntimeError("远程 Reranker API 未配置，请设置 RERANKER_API_URL")

        try:
            import requests
        except Exception as exc:
            raise RuntimeError(f"远程 Reranker 依赖加载失败，请确认已安装 requests：{exc}") from exc

        valid_pairs = [
            (index, text)
            for index, text in enumerate(candidate_texts)
            if text
        ]
        documents = [text for _, text in valid_pairs]
        payload = {
            "query": query,
            "documents": documents,
            "top_k": top_k,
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
                "远程 Reranker 调用成功 elapsed=%.3fs status=%s timeout=%s",
                time.perf_counter() - started_at,
                response.status_code,
                self.api_timeout,
            )
        except Exception as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            logger.warning(
                "远程 Reranker 调用失败 elapsed=%.3fs status=%s timeout=%s error_type=%s",
                time.perf_counter() - started_at,
                status_code,
                self.api_timeout,
                type(exc).__name__,
            )
            raise RuntimeError(f"远程 Reranker API 调用失败：{type(exc).__name__}") from exc

        scored_indexes = self._extract_remote_scores(data)
        reranked = []
        for document_index, score in scored_indexes:
            if document_index < 0 or document_index >= len(valid_pairs):
                continue
            candidate_index, _ = valid_pairs[document_index]
            item = candidates[candidate_index].copy()
            item["rerank_score"] = float(score)
            reranked.append(item)

        if not reranked:
            raise RuntimeError("远程 Reranker API 返回格式无法识别或结果为空")

        reranked.sort(key=lambda item: item["rerank_score"], reverse=True)
        return reranked[:top_k]

    def _extract_remote_scores(self, data) -> list[tuple[int, float]]:
        results = data
        if isinstance(data, dict):
            for key in ("results", "data", "items"):
                if isinstance(data.get(key), list):
                    results = data[key]
                    break

        scored: list[tuple[int, float]] = []
        if isinstance(results, list):
            for fallback_index, item in enumerate(results):
                if isinstance(item, dict):
                    index = item.get("index", item.get("document_index", item.get("id", fallback_index)))
                    score = item.get("relevance_score", item.get("score", item.get("rerank_score")))
                    if score is None:
                        continue
                    scored.append((int(index), float(score)))
                elif isinstance(item, (int, float)):
                    scored.append((fallback_index, float(item)))
        return scored


reranker_service = RerankerService()
