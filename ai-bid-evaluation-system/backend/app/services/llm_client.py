import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import PLACEHOLDER_API_KEYS, settings
from app.services.model_registry import (
    build_llm_payload_candidates,
    get_model,
    resolve_param,
)
from app.services.model_runtime import (
    get_current_evaluation_task_id,
    get_current_llm_model_id,
    get_current_model_selection,
    get_current_project_id,
    get_current_step_key,
    get_llm_source,
    use_llm_model,
)


logger = logging.getLogger(__name__)

JSON_ONLY_INSTRUCTION = (
    "你必须只输出一个合法 JSON，不要输出 Markdown 代码块，不要输出任何解释文字。"
)
FORBIDDEN_LLM_HOST_MARKERS = (
    "api.deepseek.com",
    "openai.com",
    "api.openai.com",
    "anthropic.com",
    "openrouter.ai",
    "dashscope.aliyuncs.com",
    "api.moonshot.cn",
)
DEFAULT_LLM_MODEL_ID = "glm-5.3-flash"


class IntranetLLMError(RuntimeError):
    """内网大模型调用失败。"""


class IntranetLLMConfigError(ValueError):
    """内网大模型配置错误。"""


def extract_text_from_llm_payload(payload: Any) -> str:
    """兼容 Chat Completions 的 message.content 与文档示例中的 delta.content。"""
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload.strip()
    if not isinstance(payload, dict):
        return str(payload).strip()

    for key in ("output_text", "content", "text", "result", "answer"):
        value = payload.get(key)
        text = _stringify_content(value)
        if text and key != "content":
            return text
        if text and not payload.get("choices"):
            return text

    choices = payload.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            text = _extract_choice_text(choice)
            if text:
                return text

    data = payload.get("data")
    if isinstance(data, dict):
        nested = extract_text_from_llm_payload(data)
        if nested:
            return nested
    return ""


def _extract_choice_text(choice: Any) -> str:
    if not isinstance(choice, dict):
        return _stringify_content(choice)
    for key in ("message", "delta"):
        text = _stringify_content((choice.get(key) or {}).get("content") if isinstance(choice.get(key), dict) else None)
        if not text and isinstance(choice.get(key), dict):
            text = _stringify_content(choice.get(key).get("text"))
        if text:
            return text
    return _stringify_content(choice.get("content") or choice.get("text"))


def _stringify_content(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or "").strip())
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part).strip()
    if isinstance(value, dict):
        return str(value.get("text") or value.get("content") or "").strip()
    return str(value).strip()


class IntranetLLMClient:
    def resolve_model_id(self, model_id: str | None = None) -> str:
        explicit = (model_id or "").strip() or None
        from_context = get_current_llm_model_id()
        resolved = (explicit or from_context or DEFAULT_LLM_MODEL_ID).strip()
        if not explicit and not from_context:
            selection = get_current_model_selection()
            logger.warning(
                "LLM 未解析到任务模型上下文，回退默认模型 default=%s task_id=%s project_id=%s step=%s selection_present=%s",
                DEFAULT_LLM_MODEL_ID,
                get_current_evaluation_task_id(),
                get_current_project_id(),
                get_current_step_key(),
                bool(selection),
            )
        return resolved

    def get_display_name(self, model_id: str | None = None) -> str:
        from app.services.model_registry import normalize_display_name

        resolved = self.resolve_model_id(model_id) if model_id else (
            get_current_llm_model_id() or self.resolve_model_id()
        )
        spec = get_model(resolved)
        return normalize_display_name(spec.display_name if spec else resolved)

    def _resolve_spec(self, model_id: str | None = None):
        resolved = self.resolve_model_id(model_id)
        spec = get_model(resolved)
        if not spec:
            raise IntranetLLMConfigError(f"未知大语言模型：{resolved}")
        return spec

    def _validate_config(self, model_id: str | None = None) -> None:
        provider = (settings.LLM_PROVIDER or "").strip().lower()
        if provider != "company_intranet":
            raise IntranetLLMConfigError(
                f"当前 LLM_PROVIDER={settings.LLM_PROVIDER} 无效。"
                "请设置为 company_intranet。系统只允许调用内网大模型。"
            )

        spec = self._resolve_spec(model_id)
        api_key = spec.api_key()
        api_url = spec.api_url()
        if not api_key or api_key in PLACEHOLDER_API_KEYS:
            raise IntranetLLMConfigError(
                f"未配置 {spec.display_name} 的 API Key。"
                "请在 backend/.env 中填写对应密钥后重启后端。"
            )
        if not api_url:
            raise IntranetLLMConfigError(f"未配置 {spec.display_name} 的接口地址。")
        if spec.auth_scheme() not in {"bearer", "raw"}:
            raise IntranetLLMConfigError(f"{spec.display_name} 的鉴权方式必须为 bearer 或 raw。")

        host = (urlparse(api_url).hostname or "").lower()
        if any(marker in api_url.lower() or marker in host for marker in FORBIDDEN_LLM_HOST_MARKERS):
            raise IntranetLLMConfigError("禁止调用外部大模型接口。请使用内网模型地址。")
        try:
            settings._reject_external_llm_url(api_url)
        except ValueError as exc:
            raise IntranetLLMConfigError(str(exc)) from exc

    def test_chat(self, message: str, model_id: str | None = None) -> str:
        return self.chat(
            system_prompt="你是AI辅助评标系统的接口连通性测试助手。",
            user_prompt=message,
            temperature=0,
            json_mode=False,
            model_id=model_id,
        )

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
        json_mode: bool = False,
        model_id: str | None = None,
        *,
        allow_fallback: bool = False,
        on_fallback: Any | None = None,
    ) -> str:
        resolved_id = self.resolve_model_id(model_id)
        llm_source = get_llm_source()
        # Manual user selection must never silently fall back to another LLM.
        if allow_fallback and llm_source in {"manual", "manual_unavailable"}:
            allow_fallback = False
        candidates = [resolved_id]
        if allow_fallback:
            from app.services.model_registry import DEFAULT_PRIORITY, CATEGORY_LLM
            from app.services.model_health_service import model_health_service

            health_map = model_health_service.get_all()
            for item in DEFAULT_PRIORITY.get(CATEGORY_LLM, []):
                if item == resolved_id:
                    continue
                health = health_map.get(item) or {}
                if health.get("status") == "healthy":
                    candidates.append(item)

        logger.info(
            "LLM 调用路由 task_id=%s project_id=%s step=%s selected_model_id=%s source=%s allow_fallback=%s candidates=%s",
            get_current_evaluation_task_id(),
            get_current_project_id(),
            get_current_step_key(),
            resolved_id,
            llm_source,
            allow_fallback,
            candidates,
        )

        last_error: Exception | None = None
        for index, candidate_id in enumerate(candidates):
            try:
                with use_llm_model(candidate_id):
                    return self._chat_with_model(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=temperature,
                        json_mode=json_mode,
                        model_id=candidate_id,
                    )
            except (IntranetLLMError, IntranetLLMConfigError, TimeoutError) as exc:
                last_error = exc
                if index >= len(candidates) - 1:
                    break
                next_id = candidates[index + 1]
                if callable(on_fallback):
                    try:
                        on_fallback(from_model_id=candidate_id, to_model_id=next_id, reason=str(exc))
                    except Exception:
                        logger.exception("LLM fallback 回调失败")
                logger.warning(
                    "LLM 调用失败，准备回退 task_id=%s from=%s to=%s reason=%s",
                    get_current_evaluation_task_id(),
                    candidate_id,
                    next_id,
                    exc,
                )
        raise last_error or IntranetLLMError("内网大模型调用失败")

    def _chat_with_model(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None,
        json_mode: bool,
        model_id: str,
    ) -> str:
        self._validate_config(model_id)
        spec = self._resolve_spec(model_id)
        api_key = spec.api_key()
        api_url = spec.api_url()
        timeout = spec.timeout()
        if temperature is None:
            temperature = float(resolve_param((spec.default_params or {}).get("temperature")) or 0.5)

        messages = [
            {"role": "system", "content": system_prompt or ""},
            {"role": "user", "content": user_prompt or ""},
        ]
        if json_mode:
            messages[0]["content"] = f"{system_prompt}\n{JSON_ONLY_INSTRUCTION}".strip()

        last_error: Exception | None = None
        last_raw = ""
        json_attempts = 3 if json_mode else 1
        for json_round in range(json_attempts):
            round_messages = list(messages)
            if json_round > 0:
                round_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "上次输出不是合法 JSON。请只输出修正后的完整 JSON 对象，不要 Markdown，不要解释。\n"
                            f"上次输出：{last_raw[:2000]}"
                        ),
                    }
                )
            raw = self._post_chat(
                api_key=api_key,
                api_url=api_url,
                model_id=model_id,
                timeout=timeout,
                messages=round_messages,
                temperature=temperature,
                auth_scheme=spec.auth_scheme(),
            )
            last_raw = raw
            if not json_mode:
                return raw
            normalized = self._normalize_json_output(raw)
            if normalized is not None:
                return normalized
            last_error = IntranetLLMError("模型返回内容不是合法 JSON")
            logger.warning(
                "内网 LLM JSON 格式异常，准备重试 round=%s model=%s preview=%s",
                json_round + 1,
                spec.request_model,
                raw[:300],
            )
        if last_raw:
            return last_raw
        raise last_error or IntranetLLMError("内网大模型调用失败")

    def _post_chat(
        self,
        *,
        api_key: str,
        api_url: str,
        model_id: str,
        timeout: int | None,
        messages: list[dict],
        temperature: float,
        auth_scheme: str,
    ) -> str:
        spec = self._resolve_spec(model_id)
        payloads = build_llm_payload_candidates(spec, messages, temperature=temperature)
        max_retries = max(1, settings.intranet_llm_max_retries)
        last_error: Exception | None = None
        request_timeout = timeout if timeout is not None else None

        for payload_index, payload in enumerate(payloads):
            for attempt in range(1, max_retries + 1):
                started_at = time.perf_counter()
                try:
                    status_code, body = self._send_request(
                        api_url=api_url,
                        api_key=api_key,
                        payload=payload,
                        timeout=request_timeout,
                        auth_scheme=auth_scheme,
                    )
                except httpx.TimeoutException as exc:
                    elapsed = time.perf_counter() - started_at
                    logger.warning(
                        "内网 LLM 调用超时 model=%s elapsed=%.3fs timeout=%s attempt=%s/%s",
                        spec.request_model,
                        elapsed,
                        timeout,
                        attempt,
                        max_retries,
                    )
                    last_error = TimeoutError(f"内网大模型调用超时（{timeout} 秒），请稍后重试")
                    if attempt < max_retries:
                        continue
                    raise last_error from exc
                except httpx.HTTPError as exc:
                    elapsed = time.perf_counter() - started_at
                    logger.warning(
                        "内网 LLM 网络异常 model=%s elapsed=%.3fs attempt=%s/%s error_type=%s",
                        spec.request_model,
                        elapsed,
                        attempt,
                        max_retries,
                        type(exc).__name__,
                    )
                    last_error = IntranetLLMError(f"无法连接内网大模型：{type(exc).__name__}")
                    if attempt < max_retries:
                        continue
                    raise last_error from exc

                elapsed = time.perf_counter() - started_at
                if status_code >= 500:
                    logger.warning(
                        "内网 LLM 返回 5xx model=%s status=%s elapsed=%.3fs attempt=%s/%s",
                        spec.request_model,
                        status_code,
                        elapsed,
                        attempt,
                        max_retries,
                    )
                    last_error = IntranetLLMError(f"内网大模型服务错误（HTTP {status_code}）")
                    if attempt < max_retries:
                        continue
                    raise last_error

                if status_code in {400, 422} and payload_index < len(payloads) - 1:
                    logger.warning(
                        "内网 LLM 请求参数不被接受，切换精简参数重试 status=%s",
                        status_code,
                    )
                    last_error = IntranetLLMError(f"内网大模型请求参数错误（HTTP {status_code}）")
                    break

                if status_code >= 400:
                    logger.warning(
                        "内网 LLM 调用失败 model=%s status=%s elapsed=%.3fs",
                        spec.request_model,
                        status_code,
                        elapsed,
                    )
                    if status_code in {401, 403}:
                        raise IntranetLLMError(
                            f"内网大模型认证失败（HTTP {status_code}）。请求已设置 Authorization；"
                            "请平台核对 Key 是否适用于当前接口、接口文档是否要求额外认证参数，以及平台授权配置。"
                        )
                    raise IntranetLLMError(f"内网大模型调用失败（HTTP {status_code}）")

                if 300 <= status_code < 400:
                    raise IntranetLLMError(
                        f"内网大模型接口返回重定向（HTTP {status_code}）；请核对接口地址。"
                    )

                parsed = self._parse_json_body(body)
                content = extract_text_from_llm_payload(parsed)
                logger.info(
                    "内网 LLM 调用完成 provider=%s task_id=%s project_id=%s step=%s model_id=%s request_model=%s status=%s elapsed=%.3fs timeout=%s payload_variant=%s",
                    settings.LLM_PROVIDER,
                    get_current_evaluation_task_id(),
                    get_current_project_id(),
                    get_current_step_key(),
                    model_id,
                    spec.request_model,
                    status_code,
                    elapsed,
                    timeout,
                    payload_index,
                )
                if not content:
                    raise IntranetLLMError("内网大模型返回为空，或响应结构无法解析")
                return content

        raise last_error or IntranetLLMError("内网大模型调用失败")

    def _send_request(
        self,
        *,
        api_url: str,
        api_key: str,
        payload: dict,
        timeout: int | None,
        auth_scheme: str,
    ) -> tuple[int, str]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": api_key,
        }
        if auth_scheme.strip().lower() == "bearer":
            headers["Authorization"] = f"Bearer {api_key}"

        timeout_config = httpx.Timeout(timeout) if timeout is not None else httpx.Timeout(None)
        # This client is only for the intranet LLM. Do not inherit system SOCKS proxies.
        # Avoid redirects: httpx may remove Authorization when the origin changes.
        with httpx.Client(timeout=timeout_config, trust_env=False, follow_redirects=False) as client:
            request = client.build_request("POST", api_url, headers=headers, json=payload)
            logger.info(
                "内网 LLM 请求认证诊断 authorization_present=%s auth_scheme=%s environment_proxy_enabled=%s",
                "authorization" in request.headers,
                "bearer" if auth_scheme.strip().lower() == "bearer" else "raw",
                False,
            )
            response = client.send(request)
            return response.status_code, response.text or ""

    def _parse_json_body(self, body: str) -> Any:
        text = (body or "").strip()
        if not text:
            raise IntranetLLMError("内网大模型响应为空")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise IntranetLLMError(f"内网大模型响应不是合法 JSON：{exc}") from exc

    def _normalize_json_output(self, raw: str) -> str | None:
        text = (raw or "").strip()
        text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError:
            pass
        try:
            from json_repair import repair_json

            repaired = repair_json(text)
            json.loads(repaired)
            return repaired if isinstance(repaired, str) else json.dumps(repaired, ensure_ascii=False)
        except Exception:
            return None


llm_client = IntranetLLMClient()
