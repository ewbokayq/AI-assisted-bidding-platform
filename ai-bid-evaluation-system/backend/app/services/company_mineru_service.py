"""Company MinerU PDF upload adapter. The API accepts multipart files, not image JSON."""

import json
from datetime import datetime
from pathlib import Path

import fitz
import httpx

from app.core.config import settings
from app.models.parsed_document import ParsedDocument


class MinerUResponseError(RuntimeError):
    """The company parser did not return a completed, usable result."""


class CompanyMinerUService:
    def upload_pdf(self, source: Path) -> tuple[int, dict]:
        key = settings.MINERU_API_KEY.strip()
        if not key:
            raise MinerUResponseError("MinerU 未配置独立 API Key")
        if settings.MINERU_AUTH_SCHEME.strip().lower() != "bearer":
            raise MinerUResponseError("MinerU 已验证认证方式为 bearer")
        settings._reject_external_llm_url(settings.MINERU_API_URL)
        try:
            with source.open("rb") as stream, httpx.Client(
                trust_env=False, follow_redirects=False, timeout=settings.MINERU_TIMEOUT_SECONDS,
            ) as client:
                response = client.post(
                    settings.MINERU_API_URL,
                    headers={"Authorization": f"Bearer {key}"},
                    files={"files": (source.name, stream, "application/pdf")},
                )
        except (OSError, httpx.HTTPError) as exc:
            raise MinerUResponseError(f"MinerU 上传失败：{type(exc).__name__}") from exc
        if response.status_code != 200:
            raise MinerUResponseError(f"MinerU 返回 HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise MinerUResponseError("MinerU 返回非 JSON") from exc
        if not isinstance(data, dict):
            raise MinerUResponseError("MinerU 返回 JSON 结构无效")
        return response.status_code, data

    @staticmethod
    def extract_markdown(data: dict, filename: str) -> str:
        status = str(data.get("status") or "").lower()
        if status in {"pending", "running"}:
            raise MinerUResponseError(f"MinerU 任务状态为 {status}；尚无已验证的结果查询接口")
        if status == "failed":
            raise MinerUResponseError("MinerU 任务失败")
        if status != "completed":
            raise MinerUResponseError("MinerU 返回未知任务状态")
        results = data.get("results")
        if not isinstance(results, dict):
            raise MinerUResponseError("MinerU completed 响应缺少 results 对象")
        stem = Path(filename).stem
        item = results.get(stem) if stem in results else results.get(filename)
        if not isinstance(item, dict):
            raise MinerUResponseError("MinerU results 未包含上传文件名对应的结果")
        markdown = item.get("md_content")
        if not isinstance(markdown, str) or not markdown.strip():
            raise MinerUResponseError("MinerU md_content 为空")
        return markdown.strip()

    def parse_pdf(self, project_id: int, file_id: int, source: Path, output_dir: Path) -> ParsedDocument:
        if not settings.ENABLE_COMPANY_MINERU_PARSE:
            raise MinerUResponseError("MinerU 解析开关未启用")
        with fitz.open(source) as pdf:
            page_count = len(pdf)
        if page_count == 0 or page_count > settings.MINERU_MAX_PAGES:
            raise MinerUResponseError("PDF 页数为空或超过配置上限")
        _, data = self.upload_pdf(source)
        markdown = self.extract_markdown(data, source.name)
        # The verified response contains document-wide md_content, without a page map.
        # page_no=1 is an internal chunking index; citations must not use it.
        payload = {
            "parser": "company_mineru_api", "file_type": "pdf", "document_type": "pdf",
            "total_pages": page_count, "page_numbers_verified": False,
            "source_location": "document", "backend": data.get("backend"),
            "pages": [{"page_no": 1, "text": markdown, "tables_text": "",
                       "merged_text": markdown, "blocks": [], "blocks_fusion": False,
                       "source_location": "document", "page_number_verified": False}],
            "tables": [], "images": [],
            "warnings": ["MinerU 响应未提供可验证的逐页定位，证据不得标注 PDF 页码。"],
        }
        output_dir.mkdir(parents=True, exist_ok=True)
        md, js, txt = (output_dir / name for name in ("result.md", "result.json", "result.txt"))
        md.write_text(markdown, encoding="utf-8")
        js.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        txt.write_text(markdown, encoding="utf-8")
        return ParsedDocument(
            project_id=project_id, file_id=file_id, parse_status="success",
            markdown_path=str(md), json_path=str(js), text_path=str(txt),
            content_preview=markdown[:2000], error_message=None, parse_time=datetime.now(),
        )


company_mineru_service = CompanyMinerUService()
