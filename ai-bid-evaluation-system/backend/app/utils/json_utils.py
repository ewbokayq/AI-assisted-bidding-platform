import json
from datetime import date, datetime
from pathlib import Path
from typing import Any


def safe_json_value(obj: Any) -> Any:
    """将单个值转为 JSON 可序列化形式。"""
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return obj


def sanitize_for_json(data: Any) -> Any:
    """递归将 dict/list 中的 Path 等不可序列化对象转为字符串。"""
    if isinstance(data, Path):
        return str(data)
    if isinstance(data, dict):
        return {key: sanitize_for_json(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [sanitize_for_json(item) for item in data]
    if isinstance(data, (datetime, date)):
        return data.isoformat()
    return data


def json_dumps_safe(data: Any, **kwargs) -> str:
    """安全 JSON 序列化，Path 等类型通过 default=str 兜底。"""
    kwargs.setdefault("ensure_ascii", False)
    sanitized = sanitize_for_json(data)
    return json.dumps(sanitized, default=str, **kwargs)
