import json
import mimetypes
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.parsed_document import ParsedDocument
from app.models.uploaded_file import UploadedFile
from app.services.docx_html_service import IMAGE_EXTENSIONS, OFFICE_EXTENSIONS, docx_html_service


class FilePreviewService:
    def build_preview_info(self, db: Session, file_id: int) -> dict:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")

        ext = (uploaded_file.file_ext or Path(uploaded_file.file_path).suffix or "").lower()
        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
        parsed_preview = self._read_parsed_preview(parsed_document)

        preview_type, can_direct_preview = self._resolve_preview_type(ext)
        html_preview_url = None
        docx_notice = None

        if ext == ".docx":
            html_path = self._ensure_docx_html(uploaded_file)
            if html_path:
                html_preview_url = f"/api/files/{file_id}/html-preview"
                preview_type = "html"
                can_direct_preview = True
            else:
                docx_notice = (
                    "当前 DOCX 原版预览需部署 LibreOffice 或文档转换服务；"
                    "已尝试 mammoth 转换但未成功，请下载原文件或查看解析文本。"
                )
                preview_type = "text" if parsed_preview else "unsupported"
                can_direct_preview = bool(parsed_preview)

        if ext in OFFICE_EXTENSIONS and ext != ".docx":
            preview_type = "text" if parsed_preview else "unsupported"
            can_direct_preview = False

        return {
            "file_id": uploaded_file.id,
            "project_id": uploaded_file.project_id,
            "original_filename": uploaded_file.original_filename,
            "file_ext": ext,
            "file_type": uploaded_file.file_type,
            "file_size": uploaded_file.file_size or 0,
            "upload_time": uploaded_file.upload_time.isoformat() if uploaded_file.upload_time else None,
            "raw_url": f"/api/files/{file_id}/raw",
            "download_url": f"/api/files/{file_id}/download",
            "can_direct_preview": can_direct_preview,
            "preview_type": preview_type,
            "html_preview_url": html_preview_url,
            "parsed_preview": parsed_preview[:12000] if parsed_preview else "",
            "parse_status": uploaded_file.parse_status,
            "parse_error": parsed_document.error_message if parsed_document else None,
            "docx_notice": docx_notice,
        }

    def get_raw_media_type(self, uploaded_file: UploadedFile) -> str:
        ext = (uploaded_file.file_ext or Path(uploaded_file.file_path).suffix or "").lower()
        if ext == ".pdf":
            return "application/pdf"
        if ext in IMAGE_EXTENSIONS:
            guessed, _ = mimetypes.guess_type(uploaded_file.original_filename)
            return guessed or "image/jpeg"
        if ext == ".txt":
            return "text/plain; charset=utf-8"
        guessed, _ = mimetypes.guess_type(uploaded_file.original_filename)
        return guessed or "application/octet-stream"

    def get_html_preview_path(self, db: Session, file_id: int) -> Path:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")
        ext = (uploaded_file.file_ext or Path(uploaded_file.file_path).suffix or "").lower()
        if ext != ".docx":
            raise ValueError("仅 DOCX 支持 HTML 预览")
        html_path = self._ensure_docx_html(uploaded_file)
        if not html_path:
            raise ValueError("DOCX 转 HTML 失败")
        return Path(html_path)

    def build_preview(self, db: Session, file_id: int) -> dict:
        info = self.build_preview_info(db, file_id)
        info["download_url"] = info.get("download_url")
        return info

    def build_preview_pages(self, db: Session, file_id: int) -> dict:
        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        if not uploaded_file:
            raise ValueError("文件不存在")

        parsed_document = db.query(ParsedDocument).filter(ParsedDocument.file_id == file_id).first()
        result_payload = self._read_result_payload(parsed_document)
        pages = self._extract_preview_pages(result_payload)
        if not pages:
            raise ValueError("该文件尚未生成可高亮预览，请重新解析文件。")

        return {
            "file_id": uploaded_file.id,
            "preview_type": self._resolve_preview_type(
                (uploaded_file.file_ext or Path(uploaded_file.file_path).suffix or "").lower()
            )[0],
            "pages": pages,
        }

    def _resolve_preview_type(self, ext: str) -> tuple[str, bool]:
        if ext == ".pdf":
            return "pdf", True
        if ext in IMAGE_EXTENSIONS:
            return "image", True
        if ext == ".docx":
            return "html", True
        if ext in {".txt", ".md"}:
            return "text", True
        if ext in OFFICE_EXTENSIONS:
            return "text", False
        return "unsupported", False

    def _ensure_docx_html(self, uploaded_file: UploadedFile) -> str | None:
        source_path = Path(uploaded_file.file_path)
        if not source_path.exists():
            return None
        output_dir = settings.parsed_results_root_path / str(uploaded_file.project_id) / str(uploaded_file.id)
        output_path = output_dir / "preview.html"
        if output_path.exists() and output_path.stat().st_size > 0:
            return str(output_path)
        try:
            return docx_html_service.convert_docx_to_html(source_path, output_path)
        except Exception:
            return None

    def _read_parsed_preview(self, parsed_document: ParsedDocument | None) -> str:
        if not parsed_document:
            return ""
        if parsed_document.content_preview:
            return parsed_document.content_preview
        return self._read_parsed_text(parsed_document)

    def _read_result_payload(self, parsed_document: ParsedDocument | None) -> dict:
        if not parsed_document or not parsed_document.json_path:
            return {}
        path = Path(parsed_document.json_path)
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _extract_preview_pages(self, payload: dict) -> list[dict]:
        pages = payload.get("pages") or []
        output = []
        for index, page in enumerate(pages, start=1):
            page_no = int(page.get("page_no") or index)
            blocks = page.get("blocks") or []
            text_blocks = []
            image_blocks = []
            for block_index, block in enumerate(blocks, start=1):
                block_id = block.get("block_id") or f"p{page_no}-b{block_index}"
                bbox = self._normalize_bbox(block.get("bbox"))
                chunk_hint = block.get("chunk_id")
                block_type = block.get("type")
                if block_type in {"text", "table"}:
                    text_blocks.append(
                        {
                            "block_id": block_id,
                            "text": str(block.get("text") or ""),
                            "bbox": bbox,
                            "chunk_id": chunk_hint,
                            "position_order": block.get("position_order"),
                        }
                    )

            output.append(
                {
                    "page_no": page_no,
                    "page_image_url": page.get("page_image_url"),
                    "width": page.get("width"),
                    "height": page.get("height"),
                    "text_blocks": text_blocks,
                    "image_blocks": image_blocks,
                }
            )
        return output

    def _normalize_bbox(self, bbox: dict | list | None) -> list[float] | None:
        if isinstance(bbox, list) and len(bbox) == 4:
            try:
                return [float(item) for item in bbox]
            except (TypeError, ValueError):
                return None
        if not isinstance(bbox, dict):
            return None
        keys = ("x0", "y0", "x1", "y1")
        values = []
        for key in keys:
            try:
                values.append(float(bbox.get(key)))
            except (TypeError, ValueError):
                return None
        return values

    def _read_parsed_text(self, parsed_document: ParsedDocument) -> str:
        for candidate in (parsed_document.markdown_path, parsed_document.text_path):
            if not candidate:
                continue
            path = Path(candidate)
            if path.exists():
                try:
                    return path.read_text(encoding="utf-8", errors="ignore")[:12000]
                except OSError:
                    continue

        if parsed_document.json_path:
            json_path = Path(parsed_document.json_path)
            if json_path.exists():
                try:
                    payload = json.loads(json_path.read_text(encoding="utf-8", errors="ignore"))
                    return (payload.get("merged_text") or payload.get("text") or "")[:12000]
                except (OSError, json.JSONDecodeError):
                    pass
        return ""


file_preview_service = FilePreviewService()
