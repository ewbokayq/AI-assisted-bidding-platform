"""Safe retry helpers for MySQL deadlock / lock-wait conflicts."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.exc import OperationalError


logger = logging.getLogger(__name__)

T = TypeVar("T")

# MySQL / MariaDB codes that are typically safe to retry after rollback.
MYSQL_DEADLOCK = 1213
MYSQL_LOCK_WAIT_TIMEOUT = 1205


def extract_mysql_errno(exc: BaseException) -> int | None:
    """Best-effort extract of MySQL errno from SQLAlchemy / pymysql errors."""
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        args = getattr(current, "args", None)
        if args:
            code = args[0]
            if isinstance(code, int):
                return code
            if isinstance(code, str) and code.isdigit():
                return int(code)
        # pymysql often nests as orig
        current = getattr(current, "orig", None) or getattr(current, "__cause__", None)
    text = str(exc)
    for code in (MYSQL_DEADLOCK, MYSQL_LOCK_WAIT_TIMEOUT):
        if f"({code}," in text or f"{code}," in text or f" {code} " in text:
            return code
    return None


def is_retryable_db_error(exc: BaseException) -> bool:
    code = extract_mysql_errno(exc)
    if code in {MYSQL_DEADLOCK, MYSQL_LOCK_WAIT_TIMEOUT}:
        return True
    if isinstance(exc, OperationalError):
        # Fallback string match when errno cannot be parsed.
        message = str(exc).lower()
        if "deadlock" in message or "lock wait timeout" in message:
            return True
    return False


def run_with_db_retry(
    operation: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay_seconds: float = 0.05,
    max_delay_seconds: float = 0.8,
    on_retry: Callable[[int, BaseException], None] | None = None,
    operation_name: str = "db_transaction",
) -> T:
    """Run a callable that owns its own short DB transaction, with limited retries.

    The callable must be idempotent: on failure it must leave no partial committed
    work, and on retry it must redo the whole unit (e.g. delete+insert replace).
    """
    attempts = max(1, int(max_attempts or 1))
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:  # noqa: BLE001 - classify then re-raise
            last_exc = exc
            if not is_retryable_db_error(exc) or attempt >= attempts:
                raise
            delay = min(
                max_delay_seconds,
                base_delay_seconds * (2 ** (attempt - 1)) + random.uniform(0, 0.05),
            )
            logger.warning(
                "可重试数据库冲突 operation=%s attempt=%s/%s errno=%s delay=%.3fs error_type=%s",
                operation_name,
                attempt,
                attempts,
                extract_mysql_errno(exc),
                delay,
                type(exc).__name__,
            )
            if on_retry:
                on_retry(attempt, exc)
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc
