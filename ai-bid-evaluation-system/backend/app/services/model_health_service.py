"""Periodic real health checks for evaluation models."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any

import httpx

from app.core.config import settings
from app.utils.secret_redaction import redact_sensitive
from app.services.model_registry import (
    CATEGORY_DOCUMENT_PARSE,
    CATEGORY_EMBEDDING,
    CATEGORY_LLM,
    CATEGORY_RERANKER,
    MODEL_SPECS,
    ModelSpec,
    get_model,
)


logger = logging.getLogger(__name__)


class ModelHealthService:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._failure_counts: dict[str, int] = {}
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._started = False

    def start_background(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="model-health-checker",
                daemon=True,
            )
            self._thread.start()
            logger.info(
                "模型健康检测后台已启动 interval=%ss timeout=%ss",
                settings.MODEL_HEALTH_CHECK_INTERVAL_SECONDS,
                settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
            )

    def stop_background(self) -> None:
        self._stop_event.set()

    def get_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {key: dict(value) for key, value in self._states.items()}

    def get_one(self, model_id: str) -> dict[str, Any] | None:
        with self._lock:
            state = self._states.get(model_id)
            return dict(state) if state else None

    def ensure_initial_states(self) -> None:
        with self._lock:
            for model_id, spec in MODEL_SPECS.items():
                if model_id in self._states:
                    continue
                self._states[model_id] = {
                    "model_id": model_id,
                    "display_name": spec.display_name,
                    "category": spec.category,
                    "status": "unverified",
                    "reason": "检测中" if spec.key_configured() or spec.category != CATEGORY_LLM else "未验证",
                    "detail": "",
                    "checked_at": None,
                }

    def recheck(self, model_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
        targets = model_ids or list(MODEL_SPECS.keys())
        for model_id in targets:
            spec = get_model(model_id)
            if not spec:
                continue
            with self._lock:
                current = self._states.get(model_id) or {}
                self._states[model_id] = {
                    **current,
                    "model_id": model_id,
                    "display_name": spec.display_name,
                    "category": spec.category,
                    "status": "checking",
                    "reason": "检测中",
                    "detail": "",
                }
            self._check_one(spec)
        return self.get_all()

    def _loop(self) -> None:
        self.ensure_initial_states()
        # First pass immediately so UI is not stuck on unverified forever.
        try:
            self.recheck()
        except Exception:
            logger.exception("模型健康首次检测失败")
        interval = max(15, int(settings.MODEL_HEALTH_CHECK_INTERVAL_SECONDS or 60))
        while not self._stop_event.wait(interval):
            try:
                self.recheck()
            except Exception:
                logger.exception("模型健康周期检测失败")

    def _check_one(self, spec: ModelSpec) -> None:
        started = time.perf_counter()
        try:
            if spec.category == CATEGORY_LLM:
                result = self._check_llm(spec)
            elif spec.category == CATEGORY_EMBEDDING:
                result = self._check_embedding(spec)
            elif spec.category == CATEGORY_RERANKER:
                result = self._check_reranker(spec)
            elif spec.category == CATEGORY_DOCUMENT_PARSE:
                result = self._check_mineru(spec)
            else:
                result = ("unhealthy", "未知模型类别", "")
        except Exception as exc:
            result = ("unhealthy", "健康检测异常", str(exc)[:300])

        status, reason, detail = result
        elapsed = time.perf_counter() - started
        threshold = max(1, int(settings.MODEL_HEALTH_FAILURE_THRESHOLD or 2))
        with self._lock:
            if status == "healthy":
                self._failure_counts[spec.id] = 0
                final_status = "healthy"
                final_reason = reason or "正常"
            else:
                count = self._failure_counts.get(spec.id, 0) + 1
                self._failure_counts[spec.id] = count
                if count >= threshold:
                    final_status = "unhealthy"
                    final_reason = reason or "接口异常"
                else:
                    # Keep previous healthy briefly during transient failures.
                    previous = self._states.get(spec.id) or {}
                    if previous.get("status") == "healthy":
                        final_status = "healthy"
                        final_reason = f"短暂异常（{count}/{threshold}）：{reason}"
                    else:
                        final_status = "unhealthy"
                        final_reason = reason or "接口异常"

            self._states[spec.id] = {
                "model_id": spec.id,
                "display_name": spec.display_name,
                "category": spec.category,
                "status": final_status,
                "reason": redact_sensitive(final_reason),
                "detail": redact_sensitive(detail),
                "checked_at": datetime.now().isoformat(),
                "elapsed_ms": int(elapsed * 1000),
            }
        logger.info(
            "模型健康检测完成 model=%s status=%s reason=%s elapsed=%.2fs",
            spec.id,
            final_status,
            final_reason,
            elapsed,
        )

    def _auth_header(self, spec: ModelSpec) -> dict[str, str]:
        key = spec.api_key()
        if not key:
            raise RuntimeError("未配置 API Key")
        scheme = spec.auth_scheme()
        value = f"Bearer {key}" if scheme == "bearer" else key
        return {"Authorization": value, "Content-Type": "application/json"}

    def _check_llm(self, spec: ModelSpec) -> tuple[str, str, str]:
        if not spec.api_url():
            return "unhealthy", "未配置接口地址", ""
        if not spec.api_key():
            return "unhealthy", "未配置 API Key", ""
        try:
            settings._reject_external_llm_url(spec.api_url())
        except ValueError as exc:
            return "unhealthy", "接口地址不合法", str(exc)

        timeout = min(
            spec.timeout() or settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
            settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
        )
        payload = {
            "model": spec.request_model,
            "messages": [
                {"role": "system", "content": "你是连通性测试助手。"},
                {"role": "user", "content": "请只回复：ok"},
            ],
            "max_tokens": 16,
            "temperature": 0,
            "stream": False,
        }
        # Include prompt for gateways that require it (DeepSeek/Qwen docs).
        payload["prompt"] = "请只回复：ok"
        try:
            with httpx.Client(
                trust_env=False,
                follow_redirects=False,
                timeout=timeout,
            ) as client:
                response = client.post(
                    spec.api_url(),
                    headers=self._auth_header(spec),
                    json=payload,
                )
        except httpx.TimeoutException:
            return "unhealthy", "连接超时", ""
        except httpx.HTTPError as exc:
            return "unhealthy", "服务不可达", type(exc).__name__

        if response.status_code in {401, 403}:
            return "unhealthy", "Authorization鉴权失败", f"HTTP {response.status_code}"
        if response.status_code >= 400:
            return "unhealthy", "HTTP错误", f"HTTP {response.status_code}"

        try:
            body = response.json()
        except ValueError:
            return "unhealthy", "接口返回格式异常", "non_json"

        from app.services.llm_client import extract_text_from_llm_payload

        text = extract_text_from_llm_payload(body)
        if not text:
            return "unhealthy", "返回内容为空", ""
        return "healthy", "正常", text[:80]

    def _check_embedding(self, spec: ModelSpec) -> tuple[str, str, str]:
        if settings.EMBEDDING_PROVIDER.strip().lower() == "local":
            return "healthy", "正常（本地模型）", "local"
        if not spec.api_url():
            return "unhealthy", "未配置接口地址", ""
        if not spec.api_key():
            return "unhealthy", "未配置 API Key", ""
        if settings.EMBEDDING_RESPONSE_FORMAT != "openai_data_indexed":
            # Avoid false healthy while production indexing is gated.
            return "unverified", "响应格式未验证", settings.EMBEDDING_RESPONSE_FORMAT

        from app.services.company_model_http import post_json

        timeout = min(
            spec.timeout() or settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
            settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
        )
        try:
            _, data = post_json(
                spec.api_url(),
                {"model": spec.request_model, "input": ["health-check"]},
                key=spec.api_key(),
                scheme=spec.auth_scheme(),
                timeout=timeout,
            )
            from app.services.embedding_service import EmbeddingService

            vectors = EmbeddingService.parse_company_embeddings(data, 1)
            if not vectors or not vectors[0]:
                return "unhealthy", "返回内容为空", ""
            dim = len(vectors[0])
            if dim <= 0:
                return "unhealthy", "接口返回格式异常", "empty_vector"
            return "healthy", "正常", f"dim={dim}"
        except Exception as exc:
            message = str(exc)
            if "HTTP 401" in message or "HTTP 403" in message:
                return "unhealthy", "Authorization鉴权失败", message[:200]
            if "网络" in message or "HTTPError" in message:
                return "unhealthy", "服务不可达", message[:200]
            if "超时" in message or "Timeout" in message:
                return "unhealthy", "连接超时", message[:200]
            return "unhealthy", "HTTP错误", message[:200]

    def _check_reranker(self, spec: ModelSpec) -> tuple[str, str, str]:
        if settings.RERANKER_PROVIDER.strip().lower() == "local":
            return "healthy", "正常（本地模型）", "local"
        if not spec.api_url():
            return "unhealthy", "未配置接口地址", ""
        if not spec.api_key():
            return "unhealthy", "未配置 API Key", ""

        from app.services.company_model_http import post_json

        timeout = min(
            spec.timeout() or settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
            settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
        )
        payload = {
            "model": spec.request_model,
            "query": "健康检测",
            "documents": ["这是一条用于健康检测的候选文本"],
        }
        try:
            _, data = post_json(
                spec.api_url(),
                payload,
                key=spec.api_key(),
                scheme=spec.auth_scheme(),
                timeout=timeout,
            )
            if not isinstance(data, dict):
                return "unhealthy", "接口返回格式异常", "not_object"
            # Accept common company / OpenAI-like shapes without requiring a full rerank.
            if any(key in data for key in ("results", "data", "scores", "id", "model")):
                return "healthy", "正常", "structure_ok"
            return "unhealthy", "接口返回格式异常", "missing_fields"
        except Exception as exc:
            message = str(exc)
            if "HTTP 401" in message or "HTTP 403" in message:
                return "unhealthy", "Authorization鉴权失败", message[:200]
            if "网络" in message:
                return "unhealthy", "服务不可达", message[:200]
            if "超时" in message or "Timeout" in message:
                return "unhealthy", "连接超时", message[:200]
            # Known business 400s still mean the service is reachable; mark unhealthy with reason.
            if "HTTP 400" in message:
                return "unhealthy", "HTTP错误", message[:200]
            return "unhealthy", "HTTP错误", message[:200]

    def _check_mineru(self, spec: ModelSpec) -> tuple[str, str, str]:
        if not spec.api_url():
            return "unhealthy", "未配置接口地址", ""
        if not spec.api_key():
            return "unhealthy", "未配置 API Key", ""
        # Lightweight reachability: authenticated POST without file should not hang forever.
        # A 4xx from the gateway still proves the service is reachable and auth is accepted/rejected.
        timeout = min(
            settings.MODEL_HEALTH_CHECK_TIMEOUT_SECONDS,
            20,
        )
        try:
            settings._reject_external_llm_url(spec.api_url())
            with httpx.Client(
                trust_env=False,
                follow_redirects=False,
                timeout=timeout,
            ) as client:
                response = client.post(
                    spec.api_url(),
                    headers=self._auth_header(spec),
                    files={"files": ("health.txt", b"health-check", "text/plain")},
                )
        except httpx.TimeoutException:
            return "unhealthy", "连接超时", ""
        except httpx.HTTPError as exc:
            return "unhealthy", "服务不可达", type(exc).__name__

        if response.status_code in {401, 403}:
            return "unhealthy", "Authorization鉴权失败", f"HTTP {response.status_code}"
        if response.status_code in {200, 400, 415, 422}:
            # Reachable; 200 may even parse tiny uploads depending on gateway.
            return "healthy", "正常", f"HTTP {response.status_code}"
        if response.status_code >= 500:
            return "unhealthy", "HTTP错误", f"HTTP {response.status_code}"
        return "unhealthy", "HTTP错误", f"HTTP {response.status_code}"


model_health_service = ModelHealthService()
