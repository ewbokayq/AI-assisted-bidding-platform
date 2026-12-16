"""Central registry for evaluation models (LLM / parse / embedding / reranker)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from app.core.config import PLACEHOLDER_API_KEYS, settings


CATEGORY_LLM = "llm"
CATEGORY_DOCUMENT_PARSE = "document_parse"
CATEGORY_EMBEDDING = "embedding"
CATEGORY_RERANKER = "reranker"

CATEGORY_LABELS = {
    CATEGORY_LLM: "大语言模型（LLM）",
    CATEGORY_DOCUMENT_PARSE: "文档解析",
    CATEGORY_EMBEDDING: "Embedding向量模型",
    CATEGORY_RERANKER: "Reranker精排模型",
}

# Lower number = higher default priority within a category.
DEFAULT_PRIORITY: dict[str, list[str]] = {
    CATEGORY_LLM: ["glm-5.3-flash", "deepseek-4", "qwen3.5-27b"],
    CATEGORY_DOCUMENT_PARSE: ["mineru"],
    CATEGORY_EMBEDDING: ["qwen3-vl-embedding-8b"],
    CATEGORY_RERANKER: ["bge-reranker-v2-m3"],
}

# Display-only aliases for historical snapshots that stored older labels.
DISPLAY_NAME_ALIASES: dict[str, str] = {
    "DeepSeek 4": "DeepSeek-v4",
}


def normalize_display_name(name: str | None) -> str:
    text = str(name or "").strip()
    return DISPLAY_NAME_ALIASES.get(text, text)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    display_name: str
    category: str
    request_model: str
    api_url_getter: Callable[[], str]
    api_key_getter: Callable[[], str]
    auth_scheme_getter: Callable[[], str]
    timeout_getter: Callable[[], int | None]
    default_params: dict[str, Any] = field(default_factory=dict)
    capabilities: tuple[str, ...] = ()
    enabled_getter: Callable[[], bool] | None = None

    def is_enabled(self) -> bool:
        if self.enabled_getter is None:
            return True
        try:
            return bool(self.enabled_getter())
        except Exception:
            return False

    def api_url(self) -> str:
        return (self.api_url_getter() or "").strip()

    def api_key(self) -> str:
        key = (self.api_key_getter() or "").strip()
        if key in PLACEHOLDER_API_KEYS:
            return ""
        return key

    def auth_scheme(self) -> str:
        return (self.auth_scheme_getter() or "bearer").strip().lower()

    def timeout(self) -> int | None:
        return self.timeout_getter()

    def key_configured(self) -> bool:
        return bool(self.api_key())


def _glm_url() -> str:
    return settings.intranet_llm_api_url


def _glm_key() -> str:
    return settings.intranet_llm_api_key


def _glm_auth() -> str:
    return settings.INTRANET_LLM_AUTH_SCHEME


def _glm_timeout() -> int | None:
    return settings.intranet_llm_timeout


def _deepseek_url() -> str:
    raw = (settings.DEEPSEEK4_API_URL or "").strip()
    if not raw:
        return ""
    return settings._normalize_intranet_llm_api_url(raw)


def _deepseek_key() -> str:
    key = (settings.DEEPSEEK4_API_KEY or "").strip()
    if not key:
        # Fallback to shared intranet key when dedicated key is absent.
        key = settings.intranet_llm_api_key
    if key in PLACEHOLDER_API_KEYS:
        return ""
    return key


def _deepseek_auth() -> str:
    return settings.DEEPSEEK4_AUTH_SCHEME


def _deepseek_timeout() -> int | None:
    return settings.DEEPSEEK4_TIMEOUT


def _qwen_url() -> str:
    raw = (settings.QWEN35_27B_API_URL or "").strip()
    if not raw:
        return ""
    return settings._normalize_intranet_llm_api_url(raw)


def _qwen_key() -> str:
    key = (settings.QWEN35_27B_API_KEY or "").strip()
    if not key:
        key = settings.intranet_llm_api_key
    if key in PLACEHOLDER_API_KEYS:
        return ""
    return key


def _qwen_auth() -> str:
    return settings.QWEN35_27B_AUTH_SCHEME


def _qwen_timeout() -> int | None:
    return settings.QWEN35_27B_TIMEOUT


def _mineru_url() -> str:
    return (settings.MINERU_API_URL or "").strip()


def _mineru_key() -> str:
    key = (settings.MINERU_API_KEY or "").strip()
    if key in PLACEHOLDER_API_KEYS:
        return ""
    return key


def _embedding_url() -> str:
    return (settings.EMBEDDING_API_URL or "").strip()


def _embedding_key() -> str:
    key = (settings.EMBEDDING_API_KEY or "").strip()
    if key in PLACEHOLDER_API_KEYS:
        return ""
    return key


def _reranker_url() -> str:
    return (settings.RERANKER_API_URL or "").strip()


def _reranker_key() -> str:
    key = (settings.RERANKER_API_KEY or "").strip()
    if key in PLACEHOLDER_API_KEYS:
        return ""
    return key


MODEL_SPECS: dict[str, ModelSpec] = {
    "glm-5.3-flash": ModelSpec(
        id="glm-5.3-flash",
        display_name="GLM-5.3-Flash",
        category=CATEGORY_LLM,
        request_model="GLM-5.3-Flash",
        api_url_getter=_glm_url,
        api_key_getter=_glm_key,
        auth_scheme_getter=_glm_auth,
        timeout_getter=_glm_timeout,
        default_params={
            "max_tokens": lambda: settings.INTRANET_LLM_MAX_TOKENS,
            "temperature": lambda: settings.INTRANET_LLM_TEMPERATURE,
            "top_p": lambda: settings.INTRANET_LLM_TOP_P,
            "frequency_penalty": lambda: settings.INTRANET_LLM_FREQUENCY_PENALTY,
            "presence_penalty": lambda: settings.INTRANET_LLM_PRESENCE_PENALTY,
            "include_prompt": True,
            "include_penalties": True,
        },
        capabilities=("chat", "json"),
    ),
    "deepseek-4": ModelSpec(
        id="deepseek-4",
        display_name="DeepSeek-v4",
        category=CATEGORY_LLM,
        request_model="maas_model",
        api_url_getter=_deepseek_url,
        api_key_getter=_deepseek_key,
        auth_scheme_getter=_deepseek_auth,
        timeout_getter=_deepseek_timeout,
        default_params={
            "max_tokens": lambda: settings.DEEPSEEK4_MAX_TOKENS,
            "temperature": lambda: settings.DEEPSEEK4_TEMPERATURE,
            "top_p": lambda: settings.DEEPSEEK4_TOP_P,
            "include_prompt": True,
            "include_penalties": False,
        },
        capabilities=("chat", "json"),
    ),
    "qwen3.5-27b": ModelSpec(
        id="qwen3.5-27b",
        display_name="Qwen3.5-27B",
        category=CATEGORY_LLM,
        request_model="Qwen3.5-27B",
        api_url_getter=_qwen_url,
        api_key_getter=_qwen_key,
        auth_scheme_getter=_qwen_auth,
        timeout_getter=_qwen_timeout,
        default_params={
            "max_tokens": lambda: settings.QWEN35_27B_MAX_TOKENS,
            "temperature": lambda: settings.QWEN35_27B_TEMPERATURE,
            "top_p": lambda: settings.QWEN35_27B_TOP_P,
            "frequency_penalty": lambda: settings.QWEN35_27B_FREQUENCY_PENALTY,
            "presence_penalty": lambda: settings.QWEN35_27B_PRESENCE_PENALTY,
            "include_prompt": True,
            "include_penalties": True,
        },
        capabilities=("chat", "json"),
    ),
    "mineru": ModelSpec(
        id="mineru",
        display_name="MinerU",
        category=CATEGORY_DOCUMENT_PARSE,
        request_model="MinerU",
        api_url_getter=_mineru_url,
        api_key_getter=_mineru_key,
        auth_scheme_getter=lambda: settings.MINERU_AUTH_SCHEME,
        timeout_getter=lambda: settings.MINERU_TIMEOUT_SECONDS,
        capabilities=("document_parse",),
        enabled_getter=lambda: True,
    ),
    "qwen3-vl-embedding-8b": ModelSpec(
        id="qwen3-vl-embedding-8b",
        display_name="Qwen3-VL-Embedding-8B",
        category=CATEGORY_EMBEDDING,
        request_model="Qwen3-VL-Embedding-8B",
        api_url_getter=_embedding_url,
        api_key_getter=_embedding_key,
        auth_scheme_getter=lambda: settings.EMBEDDING_AUTH_SCHEME,
        timeout_getter=lambda: settings.EMBEDDING_API_TIMEOUT,
        capabilities=("embedding",),
    ),
    "bge-reranker-v2-m3": ModelSpec(
        id="bge-reranker-v2-m3",
        display_name="bge-reranker-v2-m3",
        category=CATEGORY_RERANKER,
        request_model="bge-reranker-v2-m3",
        api_url_getter=_reranker_url,
        api_key_getter=_reranker_key,
        auth_scheme_getter=lambda: settings.RERANKER_AUTH_SCHEME,
        timeout_getter=lambda: settings.RERANKER_API_TIMEOUT,
        capabilities=("rerank",),
    ),
}


def get_model(model_id: str) -> ModelSpec | None:
    return MODEL_SPECS.get((model_id or "").strip())


def list_models_by_category(category: str | None = None) -> list[ModelSpec]:
    models = [spec for spec in MODEL_SPECS.values() if spec.is_enabled()]
    if category:
        models = [spec for spec in models if spec.category == category]
    return models


def category_priority_ids(category: str) -> list[str]:
    return list(DEFAULT_PRIORITY.get(category, []))


def resolve_param(value: Any) -> Any:
    return value() if callable(value) else value


def build_llm_payload_candidates(
    spec: ModelSpec,
    messages: list[dict],
    *,
    temperature: float | None = None,
) -> list[dict]:
    params = spec.default_params or {}
    max_tokens = int(resolve_param(params.get("max_tokens")) or 5120)
    top_p = float(resolve_param(params.get("top_p")) or 0.95)
    if temperature is None:
        temperature = float(resolve_param(params.get("temperature")) or 0.5)
    include_prompt = bool(resolve_param(params.get("include_prompt", True)))
    include_penalties = bool(resolve_param(params.get("include_penalties", False)))

    user_parts = [str(item.get("content") or "") for item in messages if item.get("role") == "user"]
    prompt = user_parts[-1] if user_parts else "\n".join(
        str(item.get("content") or "") for item in messages
    ).strip()

    documented: dict[str, Any] = {
        "model": spec.request_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p,
        "stream": False,
    }
    if include_prompt:
        documented["prompt"] = prompt or "根据已知信息，简洁和专业地回答问题"
    if include_penalties:
        documented["frequency_penalty"] = float(resolve_param(params.get("frequency_penalty")) or 1.0)
        documented["presence_penalty"] = float(resolve_param(params.get("presence_penalty")) or 1.03)

    without_prompt = dict(documented)
    without_prompt.pop("prompt", None)
    minimal = {
        "model": spec.request_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    return [documented, without_prompt, minimal]
