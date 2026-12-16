from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.llm_client import llm_client
from app.utils.response import error_response, success_response
from app.utils.secret_redaction import redact_sensitive


router = APIRouter(prefix="/api/llm", tags=["llm"])


class LLMTestRequest(BaseModel):
    message: str = Field(..., min_length=1)


@router.post("/test")
def test_llm(payload: LLMTestRequest):
    try:
        reply = llm_client.test_chat(payload.message)
        summary = settings.llm_runtime_summary()
        return success_response(
            {
                "reply": reply,
                "provider": summary["provider"],
                "model": summary["model"],
                "api_configured": bool(str(summary.get("api_url") or "").strip()),
            }
        )
    except ValueError as exc:
        return error_response(redact_sensitive(str(exc)), code=400, status_code=400)
    except Exception as exc:
        return error_response(
            redact_sensitive(f"内网大模型接口调用失败：{type(exc).__name__}"),
            code=500,
            status_code=500,
        )
