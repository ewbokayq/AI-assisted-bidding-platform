"""Remove secrets and internal addresses from logs and API text.

This does not change how model or database calls are made. It only rewrites
text that is about to be logged, stored as an error, or returned to a client.
"""

from __future__ import annotations

import logging
import os
import re
import ipaddress
from urllib.parse import urlsplit

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_DB_URL_RE = re.compile(
    r"(?:mysql(?:\+pymysql)?|postgres(?:ql)?|mongodb(?:\+srv)?)://[^\s'\"<>]+",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")
_SK_RE = re.compile(r"(?<![A-Za-z0-9_])sk-[A-Za-z0-9_\-]{8,}")
_IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_SECRET_ENV_NAMES = (
    "INTRANET_LLM_API_KEY",
    "DEEPSEEK4_API_KEY",
    "QWEN35_27B_API_KEY",
    "EMBEDDING_API_KEY",
    "RERANKER_API_KEY",
    "MINERU_API_KEY",
    "DB_PASSWORD",
)
_URL_ENV_NAMES = (
    "INTRANET_LLM_API_URL",
    "DEEPSEEK4_API_URL",
    "QWEN35_27B_API_URL",
    "EMBEDDING_API_URL",
    "RERANKER_API_URL",
    "MINERU_API_URL",
)
_PLACEHOLDER_SECRETS = {"your_password", "your_api_key", "your_jwt_token"}
_installed = False


def _sensitive_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if address.is_loopback or address.is_unspecified:
        return False
    return bool(address.is_private or address.is_link_local or address.is_reserved)


def _configured_secret_values() -> list[str]:
    values: list[str] = []
    for name in _SECRET_ENV_NAMES:
        value = os.environ.get(name, "").strip()
        if len(value) >= 8 and value not in _PLACEHOLDER_SECRETS:
            values.append(value)
    values.sort(key=len, reverse=True)
    return values


def _redact_http_url(url: str) -> str:
    trimmed = url.rstrip(").,;]}")
    suffix = url[len(trimmed):]
    try:
        parts = urlsplit(trimmed)
    except ValueError:
        return "[redacted-url]" + suffix
    host = (parts.hostname or "").lower()
    hide = bool(parts.username or parts.password or parts.query)
    hide = hide or host.endswith((".internal", ".corp", ".lan"))
    hide = hide or _sensitive_ip(host)
    if not hide:
        return url
    return "[redacted-url]" + suffix


def redact_sensitive(text: str) -> str:
    """Return text with credentials, private addresses, and configured secrets removed."""
    if not text:
        return text
    redacted = _DB_URL_RE.sub("[redacted-database-url]", text)
    for secret in _configured_secret_values():
        redacted = redacted.replace(secret, "[redacted-secret]")
    for name in _URL_ENV_NAMES:
        configured = os.environ.get(name, "").strip()
        if configured and configured in redacted:
            redacted = redacted.replace(configured, "[redacted-url]")
    redacted = _URL_RE.sub(lambda match: _redact_http_url(match.group(0)), redacted)
    redacted = _BEARER_RE.sub("Bearer [redacted]", redacted)
    redacted = _SK_RE.sub("[redacted-key]", redacted)

    def replace_ip(match: re.Match[str]) -> str:
        value = match.group(0)
        return "[redacted-ip]" if _sensitive_ip(value) else value

    return _IPV4_RE.sub(replace_ip, redacted)


def install_secret_log_redaction() -> None:
    """Redact the final rendered log line, including tracebacks."""
    global _installed
    if _installed:
        return
    _installed = True
    original_format = logging.Formatter.format

    def format_redacted(self: logging.Formatter, record: logging.LogRecord) -> str:
        rendered = original_format(self, record)
        try:
            return redact_sensitive(rendered)
        except Exception:
            return rendered

    logging.Formatter.format = format_redacted  # type: ignore[method-assign]
