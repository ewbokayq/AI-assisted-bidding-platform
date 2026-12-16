from fastapi.responses import JSONResponse

from app.utils.secret_redaction import redact_sensitive


def success_response(data=None, message: str = "success"):
    return {
        "code": 200,
        "message": message,
        "data": data,
    }


def error_response(
    message: str,
    code: int = 400,
    status_code: int = 400,
    *,
    data: dict | None = None,
):
    safe_data = data
    if isinstance(data, dict):
        safe_data = {
            key: redact_sensitive(value) if isinstance(value, str) else value
            for key, value in data.items()
        }
    return JSONResponse(
        status_code=status_code,
        content={
            "code": code,
            "message": redact_sensitive(message),
            "data": safe_data,
        },
    )
