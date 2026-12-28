import os
import ipaddress
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urlparse

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_ROOT = Path(__file__).resolve().parents[2]

PLACEHOLDER_API_KEYS = {"your_api_key", "your_jwt_token"}
FORBIDDEN_EXTERNAL_LLM_MARKERS = (
    "api.deepseek.com",
    "openai.com",
    "api.openai.com",
    "anthropic.com",
    "openrouter.ai",
    "dashscope.aliyuncs.com",
    "api.moonshot.cn",
)
DEFAULT_INTRANET_LLM_MODEL = "GLM-5.3-Flash"


class Settings(BaseSettings):
    APP_ENV: str = "development"
    BACKEND_HOST: str = "0.0.0.0"
    BACKEND_PORT: int = 8000
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str = "your_password"
    DB_NAME: str = "ai_bid_evaluation"

    LLM_PROVIDER: str = "company_intranet"
    INTRANET_LLM_API_URL: str = ""
    INTRANET_LLM_MODEL: str = DEFAULT_INTRANET_LLM_MODEL
    INTRANET_LLM_API_KEY: str = ""
    INTRANET_LLM_TIMEOUT: int | None = 180
    INTRANET_LLM_MAX_TOKENS: int = 5120
    INTRANET_LLM_TEMPERATURE: float = 0.5
    INTRANET_LLM_TOP_P: float = 0.95
    INTRANET_LLM_FREQUENCY_PENALTY: float = 1.0
    INTRANET_LLM_PRESENCE_PENALTY: float = 1.03
    INTRANET_LLM_MAX_RETRIES: int = 2
    INTRANET_LLM_AUTH_SCHEME: str = "bearer"

    # DeepSeek-v4。地址和密钥只从环境变量读取，源码不提供默认地址。
    DEEPSEEK4_API_URL: str = ""
    DEEPSEEK4_API_KEY: str = ""
    DEEPSEEK4_AUTH_SCHEME: str = "bearer"
    DEEPSEEK4_TIMEOUT: int | None = 180
    DEEPSEEK4_MAX_TOKENS: int = 5120
    DEEPSEEK4_TEMPERATURE: float = 0.5
    DEEPSEEK4_TOP_P: float = 0.95

    # Qwen3.5-27B。地址和密钥只从环境变量读取。
    QWEN35_27B_API_URL: str = ""
    QWEN35_27B_API_KEY: str = ""
    QWEN35_27B_AUTH_SCHEME: str = "bearer"
    QWEN35_27B_TIMEOUT: int | None = 180
    QWEN35_27B_MAX_TOKENS: int = 5120
    QWEN35_27B_TEMPERATURE: float = 0.5
    QWEN35_27B_TOP_P: float = 0.95
    QWEN35_27B_FREQUENCY_PENALTY: float = 1.0
    QWEN35_27B_PRESENCE_PENALTY: float = 1.03

    MODEL_HEALTH_CHECK_INTERVAL_SECONDS: int = 60
    MODEL_HEALTH_CHECK_TIMEOUT_SECONDS: int = 15
    MODEL_HEALTH_FAILURE_THRESHOLD: int = 2

    EMBEDDING_PROVIDER: str = "company_api"
    EMBEDDING_MODEL_NAME: str = "Qwen3-VL-Embedding-8B"
    EMBEDDING_MODEL_PATH: str = ""
    EMBEDDING_DEVICE: str = "cpu"
    EMBEDDING_API_URL: str = ""
    EMBEDDING_API_TIMEOUT: int | None = 60
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_AUTH_SCHEME: str = "bearer"
    EMBEDDING_RESPONSE_FORMAT: str = "unverified"
    EMBEDDING_INDEX_NAMESPACE: str = "qwen3_vl_embedding_8b_v1"
    EMBEDDING_INDEX_ACTIVE: bool = False

    RERANKER_PROVIDER: str = "company_api"
    RERANKER_MODEL_NAME: str = "bge-reranker-v2-m3"
    RERANKER_MODEL_PATH: str = ""
    RERANKER_DEVICE: str = "cpu"
    RERANKER_API_URL: str = ""
    RERANKER_API_TIMEOUT: int | None = 60
    RERANKER_API_KEY: str = ""
    RERANKER_AUTH_SCHEME: str = "bearer"

    MINERU_PROVIDER: str = "company_api"
    MINERU_COMMAND: str = "mineru"
    MINERU_FALLBACK_COMMAND: str = ""
    MINERU_API_URL: str = ""
    MINERU_API_KEY: str = ""
    MINERU_AUTH_SCHEME: str = "bearer"
    ENABLE_COMPANY_MINERU_PARSE: bool = False
    MINERU_MAX_PAGES: int = 500
    MINERU_TIMEOUT_SECONDS: int | None = 3600
    ENABLE_IMAGE_OCR: bool = False
    ENABLE_VLM_PARSE: bool = False
    EVALUATION_STEP_TIMEOUT_PARSE_FILES: int | None = 30 * 60
    EVALUATION_STEP_TIMEOUT_RECOGNIZE_OUTLINE: int | None = 20 * 60
    EVALUATION_STEP_TIMEOUT_CONFIRM_OUTLINE_STRATEGY: int | None = 20 * 60
    EVALUATION_STEP_TIMEOUT_GENERATE_CHUNKS: int | None = 10 * 60
    EVALUATION_STEP_TIMEOUT_EXTRACT_SCORE_RULES: int | None = 10 * 60
    EVALUATION_STEP_TIMEOUT_VECTOR_INDEX: int | None = 30 * 60
    EVALUATION_STEP_TIMEOUT_RERANKER_SEARCH: int | None = 20 * 60
    EVALUATION_STEP_TIMEOUT_AI_SCORE: int | None = 30 * 60
    EVALUATION_STEP_TIMEOUT_GENERATE_REPORT: int | None = 10 * 60
    # May cover dozens of leaf items; None disables hard timeout.
    EVALUATION_STEP_TIMEOUT_IMPROVEMENT_SUGGESTIONS: int | None = 120 * 60
    IMPROVEMENT_SUGGESTION_MAX_WORKERS: int = 2
    EVALUATION_TASK_STALE_TIMEOUT: int | None = 10 * 60
    EVALUATION_TASK_HEARTBEAT_TIMEOUT: int | None = None
    # Prefer interrupted+resume via worker pool; keep True only as hard fallback.
    EVALUATION_MARK_RUNNING_TASKS_FAILED_ON_STARTUP: bool = False
    EVALUATION_EMBEDDED_WORKER: bool = True
    DB_UNIX_SOCKET: str | None = None
    EVALUATION_MAX_CONCURRENT_RUNS: int = 2
    EVALUATION_WORKER_LEASE_SECONDS: int = 120
    EVALUATION_WORKER_HEARTBEAT_SECONDS: int = 30
    EVALUATION_WORKER_POLL_SECONDS: float = 1.0
    EVALUATION_RESOURCE_LIMIT_LLM: int = 2
    EVALUATION_RESOURCE_LIMIT_EMBEDDING: int = 2
    EVALUATION_RESOURCE_LIMIT_RERANKER: int = 2
    EVALUATION_RESOURCE_LIMIT_PARSE: int = 1
    # Short evidence replace transactions only (not whole evaluation).
    EVALUATION_EVIDENCE_WRITE_CONCURRENCY: int = 1
    EVALUATION_DB_DEADLOCK_MAX_RETRIES: int = 3
    EVALUATION_DB_DEADLOCK_BASE_DELAY_SECONDS: float = 0.05

    HF_HOME: str = ""
    UPLOAD_ROOT: str = "./uploads"
    PREVIEW_CACHE_ROOT: str = "./preview_cache"
    LIBREOFFICE_PATH: str = ""
    PREVIEW_CONVERSION_TIMEOUT: int = 120
    PREVIEW_MAX_BYTES: int = 100 * 1024 * 1024
    PREVIEW_MAX_CONVERSIONS: int = 2
    PARSED_RESULTS_ROOT: str = "./parsed_results"
    CHROMA_PERSIST_DIR: str = "./chroma_db"
    EXPORT_ROOT: str = "./exports"
    ARTIFACT_ROOT: str = "./run_artifacts"
    ENABLE_OUTLINE_CONFIRM_STEP: bool = True

    model_config = SettingsConfigDict(env_file=BACKEND_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator(
        "INTRANET_LLM_TIMEOUT",
        "DEEPSEEK4_TIMEOUT",
        "QWEN35_27B_TIMEOUT",
        "EMBEDDING_API_TIMEOUT",
        "RERANKER_API_TIMEOUT",
        "MINERU_TIMEOUT_SECONDS",
        "EVALUATION_STEP_TIMEOUT_PARSE_FILES",
        "EVALUATION_STEP_TIMEOUT_RECOGNIZE_OUTLINE",
        "EVALUATION_STEP_TIMEOUT_CONFIRM_OUTLINE_STRATEGY",
        "EVALUATION_STEP_TIMEOUT_GENERATE_CHUNKS",
        "EVALUATION_STEP_TIMEOUT_EXTRACT_SCORE_RULES",
        "EVALUATION_STEP_TIMEOUT_VECTOR_INDEX",
        "EVALUATION_STEP_TIMEOUT_RERANKER_SEARCH",
        "EVALUATION_STEP_TIMEOUT_AI_SCORE",
        "EVALUATION_STEP_TIMEOUT_GENERATE_REPORT",
        "EVALUATION_STEP_TIMEOUT_IMPROVEMENT_SUGGESTIONS",
        "EVALUATION_TASK_STALE_TIMEOUT",
        "EVALUATION_TASK_HEARTBEAT_TIMEOUT",
        mode="before",
    )
    @classmethod
    def _normalize_timeout_from_env(cls, value):
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip().lower()
            if stripped in {"", "none", "null", "0"}:
                return None
            return int(stripped)
        if isinstance(value, (int, float)):
            if value <= 0:
                return None
            return int(value)
        return value

    @property
    def database_url(self) -> str:
        options = {"charset": "utf8mb4"}
        if self.DB_UNIX_SOCKET:
            options["unix_socket"] = self.DB_UNIX_SOCKET
        return (
            f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?{urlencode(options)}"
        )

    @property
    def backend_root(self) -> Path:
        return BACKEND_ROOT

    @property
    def cors_origins_list(self) -> list[str]:
        return [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.strip().lower() == "production"

    @property
    def is_development(self) -> bool:
        return not self.is_production

    @property
    def embedding_model_source(self) -> str:
        return self.EMBEDDING_MODEL_PATH.strip() or self.EMBEDDING_MODEL_NAME

    @property
    def reranker_model_source(self) -> str:
        return self.RERANKER_MODEL_PATH.strip() or self.RERANKER_MODEL_NAME

    @property
    def intranet_llm_api_key(self) -> str:
        key = self.INTRANET_LLM_API_KEY.strip()
        if key in PLACEHOLDER_API_KEYS:
            return ""
        return key

    @property
    def intranet_llm_key_configured(self) -> bool:
        return bool(self.intranet_llm_api_key)

    @property
    def intranet_llm_api_url(self) -> str:
        raw = self.INTRANET_LLM_API_URL.strip()
        if not raw:
            return ""
        url = self._normalize_intranet_llm_api_url(raw)
        self._reject_external_llm_url(url)
        return url

    @property
    def intranet_llm_model(self) -> str:
        model = self.INTRANET_LLM_MODEL.strip() or DEFAULT_INTRANET_LLM_MODEL
        if model != DEFAULT_INTRANET_LLM_MODEL:
            raise ValueError(
                "INTRANET_LLM_MODEL 必须为 GLM-5.3-Flash。"
            )
        return model

    @property
    def intranet_llm_timeout(self) -> int | None:
        return self.INTRANET_LLM_TIMEOUT

    @property
    def intranet_llm_temperature(self) -> float:
        return self.INTRANET_LLM_TEMPERATURE

    @property
    def intranet_llm_max_retries(self) -> int:
        return max(1, int(self.INTRANET_LLM_MAX_RETRIES or 1))

    @property
    def evaluation_step_timeouts(self) -> dict[str, int | None]:
        return {
            "parse_files": self.EVALUATION_STEP_TIMEOUT_PARSE_FILES,
            "recognize_outline": self.EVALUATION_STEP_TIMEOUT_RECOGNIZE_OUTLINE,
            "confirm_outline_strategy": self.EVALUATION_STEP_TIMEOUT_CONFIRM_OUTLINE_STRATEGY,
            "generate_chunks": self.EVALUATION_STEP_TIMEOUT_GENERATE_CHUNKS,
            "extract_score_rules": self.EVALUATION_STEP_TIMEOUT_EXTRACT_SCORE_RULES,
            "vector_index": self.EVALUATION_STEP_TIMEOUT_VECTOR_INDEX,
            "reranker_search": self.EVALUATION_STEP_TIMEOUT_RERANKER_SEARCH,
            "ai_score": self.EVALUATION_STEP_TIMEOUT_AI_SCORE,
            "generate_report": self.EVALUATION_STEP_TIMEOUT_GENERATE_REPORT,
            "improvement_suggestions": self.EVALUATION_STEP_TIMEOUT_IMPROVEMENT_SUGGESTIONS,
        }

    @property
    def upload_root_path(self) -> Path:
        return self.resolve_backend_path(self.UPLOAD_ROOT)

    @property
    def parsed_results_root_path(self) -> Path:
        return self.resolve_backend_path(self.PARSED_RESULTS_ROOT)

    @property
    def preview_cache_root_path(self) -> Path:
        return self.resolve_backend_path(self.PREVIEW_CACHE_ROOT)

    @property
    def chroma_persist_path(self) -> Path:
        return self.resolve_backend_path(self.CHROMA_PERSIST_DIR)

    @property
    def export_root_path(self) -> Path:
        return self.resolve_backend_path(self.EXPORT_ROOT)

    @property
    def artifact_root_path(self) -> Path:
        return self.resolve_backend_path(self.ARTIFACT_ROOT)

    def resolve_backend_path(self, value: str) -> Path:
        path = Path((value or "").strip())
        if path.is_absolute():
            return path
        return self.backend_root / path

    def llm_runtime_summary(self) -> dict[str, str | bool | None]:
        return {
            "provider": self.LLM_PROVIDER,
            "model": self.intranet_llm_model,
            "api_url": self.intranet_llm_api_url,
            "key_configured": self.intranet_llm_key_configured,
            "timeout": self.intranet_llm_timeout,
            "auth_scheme": self.INTRANET_LLM_AUTH_SCHEME,
        }

    def _reject_external_llm_url(self, url: str) -> None:
        lowered = url.lower()
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if any(marker in lowered or marker in host for marker in FORBIDDEN_EXTERNAL_LLM_MARKERS):
            raise ValueError(
                "禁止使用该外部大模型接口。请通过环境变量 INTRANET_LLM_API_URL 配置自建或内网模型地址。"
            )
        try:
            private_host = ipaddress.ip_address(host).is_private
        except ValueError:
            private_host = host.endswith((".internal", ".corp", ".lan"))
        if parsed.scheme not in {"http", "https"} or not private_host:
            raise ValueError("INTRANET_LLM_API_URL 必须指向私有 IP，或以 .internal、.corp、.lan 结尾的域名。")

    def _normalize_intranet_llm_api_url(self, value: str) -> str:
        url = value.strip().rstrip("/")
        if url.endswith("/chat/completions"):
            return url
        if url.endswith("/v1"):
            return f"{url}/chat/completions"
        return f"{url}/v1/chat/completions"

    def runtime_dir_paths(self) -> list[Path]:
        """Configured directories that may receive runtime data."""
        paths = [
            self.upload_root_path,
            self.parsed_results_root_path,
            self.preview_cache_root_path,
            self.chroma_persist_path,
            self.export_root_path,
            self.artifact_root_path,
        ]
        hf_home = self.HF_HOME.strip()
        if hf_home:
            paths.append(self.resolve_backend_path(hf_home))
        return paths

    def ensure_runtime_dirs(self) -> list[Path]:
        """Create configured runtime directories if missing. Never deletes existing data."""
        created: list[Path] = []
        for path in self.runtime_dir_paths():
            path.mkdir(parents=True, exist_ok=True)
            created.append(path)
        return created

    def apply_runtime_environment(self) -> None:
        if self.HF_HOME.strip():
            os.environ.setdefault("HF_HOME", str(self.resolve_backend_path(self.HF_HOME)))
        self.ensure_runtime_dirs()


@lru_cache
def get_settings() -> Settings:
    configured = Settings()
    configured.apply_runtime_environment()
    return configured


settings = get_settings()
