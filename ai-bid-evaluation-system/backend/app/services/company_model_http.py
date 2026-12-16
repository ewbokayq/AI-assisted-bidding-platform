"""Transport for separately authorized company model APIs."""

import re

import httpx

from app.core.config import settings


def _safe_error_details(response: httpx.Response) -> str:
    """Keep only structured error codes and a coarse reason, never server-echoed text."""
    try:
        body = response.json()
    except ValueError:
        return "error_code=unavailable reason=non_json_response"
    if not isinstance(body, dict):
        return "error_code=unavailable reason=invalid_error_shape"

    error = body.get("error")
    nested = error if isinstance(error, dict) else {}
    code = nested.get("code", body.get("code"))
    code_text = str(code) if code is not None else "unavailable"
    if not re.fullmatch(r"(?:\d{1,12}|[A-Za-z][A-Za-z0-9_]{0,63})", code_text):
        code_text = "redacted"

    messages = [nested.get("message"), nested.get("msg"), body.get("message"), body.get("msg")]
    detail = body.get("detail")
    error_fields: set[str] = set()
    if isinstance(detail, list):
        for part in detail:
            if not isinstance(part, dict):
                continue
            messages.append(part.get("msg"))
            if isinstance(part.get("loc"), list):
                error_fields.update(value for value in part["loc"]
                                    if isinstance(value, str) and value in {"query", "documents", "model"})
    elif isinstance(detail, str):
        messages.append(detail)
    description = code_text.lower() + " " + " ".join(value.lower() for value in messages if isinstance(value, str))
    if any(word in description for word in ("too long", "too_long", "too large", "too_large", "length", "token limit", "context length", "超长", "过长", "长度", "超限")):
        reason = "input_length_or_size"
    elif "documents" in error_fields or any(word in description for word in ("documents", "document", "文档", "候选")):
        reason = "documents_parameter"
    elif "query" in error_fields or any(word in description for word in ("query", "查询")):
        reason = "query_parameter"
    elif "model" in error_fields or any(word in description for word in ("model", "模型")):
        reason = "model_parameter"
    elif any(word in description for word in ("auth", "token", "key", "授权", "认证")):
        reason = "authorization"
    elif any(word in description for word in ("field", "parameter", "body", "字段", "参数")):
        reason = "request_parameter"
    else:
        reason = "unclassified"
    return f"error_code={code_text} reason={reason}"


def post_json(url: str, payload: dict, *, key: str, scheme: str, timeout: int | None) -> tuple[int, dict]:
    settings._reject_external_llm_url(url)
    if not key.strip():
        raise RuntimeError("模型接口未配置独立 API Key")
    if scheme.lower().strip() not in {"raw", "bearer"}:
        raise RuntimeError("模型接口认证方式必须为 raw 或 bearer")
    authorization = f"Bearer {key.strip()}" if scheme.lower().strip() == "bearer" else key.strip()
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
            response = client.post(url, json=payload, headers={
                "Content-Type": "application/json", "Authorization": authorization,
            })
    except httpx.HTTPError as exc:
        raise RuntimeError(f"模型接口网络错误：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise RuntimeError(f"模型接口返回 HTTP {response.status_code}；{_safe_error_details(response)}")
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("模型接口返回非 JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("模型接口返回的 JSON 不是对象")
    return response.status_code, data
