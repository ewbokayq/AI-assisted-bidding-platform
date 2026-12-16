import json
import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.models.parsed_document import ParsedDocument
from app.services.excel_structure_parser import excel_structure_parser
from app.services.company_mineru_service import company_mineru_service
from app.utils.content_blocks import blocks_to_merged_text, make_table_block
from app.utils.docx_blocks import extract_docx_ordered_blocks
from app.utils.pdf_text_parser import build_pdf_parse_artifacts
from app.utils.secret_redaction import redact_sensitive


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class ParseCommandResult:
    command: str
    stdout: str
    stderr: str
    returncode: int | None
    timed_out: bool = False

    @property
    def output(self) -> str:
        return f"{self.stdout}\n{self.stderr}"

    @property
    def started(self) -> bool:
        return "Predict:" in self.stdout or "Hybrid processing" in self.stdout


class DocumentParseService:
    PDF_TEXT_PAGE_MIN_LENGTH = 100
    EXCEL_SUFFIXES = {".xlsx", ".xlsm", ".xltx", ".xltm", ".xls"}

    def __init__(self, result_root: str | None = None):
        self.backend_root = Path(__file__).resolve().parents[2]
        self.result_root = (
            settings.resolve_backend_path(result_root)
            if result_root
            else settings.parsed_results_root_path
        )
        self.command_timeout_seconds = settings.MINERU_TIMEOUT_SECONDS
        self.mineru_commands = self._resolve_mineru_commands() if settings.MINERU_PROVIDER == "local_cli" else ()

    def _resolve_mineru_commands(self) -> tuple[str, ...]:
        commands: list[str] = []
        for command in [settings.MINERU_COMMAND.strip(), settings.MINERU_FALLBACK_COMMAND.strip()]:
            if not command or command in commands:
                continue
            if shutil.which(command):
                commands.append(command)
            else:
                logger.info("跳过不可用的解析命令：%s", command)
        return tuple(commands)

    def parse_file(self, project_id: int, file_id: int, file_path: str) -> ParsedDocument:
        source_path = self._resolve_source_path(file_path)
        # Keep prior parse artifacts intact until the new result is accepted downstream.
        output_dir = self.result_root / str(project_id) / str(file_id) / f"parse_{uuid4().hex}"

        if not source_path.exists():
            return self._failed_document(
                project_id=project_id,
                file_id=file_id,
                error_message=f"文件不存在：{file_path}",
            )

        output_dir.mkdir(parents=True, exist_ok=True)

        logger.info("开始解析：project_id=%s file_id=%s file_path=%s", project_id, file_id, source_path)
        suffix = source_path.suffix.lower()
        try:
            if suffix == ".docx":
                return self._parse_docx_structured(project_id, file_id, source_path, output_dir)
            if suffix == ".doc":
                return self._parse_legacy_doc(project_id, file_id, source_path, output_dir)
            if suffix in self.EXCEL_SUFFIXES:
                return self._parse_excel_with_structure(project_id, file_id, source_path, output_dir)
            if suffix == ".pdf":
                return self._parse_pdf(project_id, file_id, source_path, output_dir)
            return self._failed_document(project_id, file_id, f"不支持的文件格式：{suffix or '无扩展名'}")
        except Exception as exc:
            logger.warning("文件解析失败 file_id=%s format=%s error_type=%s", file_id, suffix, type(exc).__name__)
            return self._failed_document(project_id, file_id, f"{suffix or '文件'} 解析失败：{exc}")

    def _parse_pdf(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
    ) -> ParsedDocument:
        if settings.MINERU_PROVIDER == "company_api" and settings.ENABLE_COMPANY_MINERU_PARSE:
            try:
                return company_mineru_service.parse_pdf(project_id, file_id, source_path, output_dir)
            except Exception as exc:
                logger.warning("MinerU PDF 解析失败 file_id=%s error_type=%s", file_id, type(exc).__name__)
                return self._failed_document(project_id, file_id, f"MinerU PDF 解析失败：{exc}")
        mineru_error: str | None = None
        if self._should_try_mineru():
            mineru_result = self._parse_with_mineru(
                project_id,
                file_id,
                source_path,
                output_dir,
                document_type="pdf",
            )
            if mineru_result.parse_status == "success":
                return mineru_result
            mineru_error = mineru_result.error_message
            logger.warning("MinerU PDF 解析失败，回退 PyMuPDF/pdfplumber：%s", self._summarize_error(mineru_error or ""))

        try:
            return self._parse_pdf_with_text_tools(project_id, file_id, source_path, output_dir, mineru_error)
        except Exception as exc:
            logger.exception("PyMuPDF/pdfplumber PDF 解析失败：file=%s", source_path)
            messages = []
            if mineru_error:
                messages.append(mineru_error)
            messages.append(f"PyMuPDF/pdfplumber 兜底解析失败：{exc}")
            return self._failed_document(project_id, file_id, "\n\n".join(messages))

    def _parse_pdf_with_text_tools(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
        mineru_error: str | None = None,
    ) -> ParsedDocument:
        result_json, result_md, result_txt, preview = build_pdf_parse_artifacts(source_path, output_dir)
        if mineru_error:
            payload = self._read_json_file(result_json) or {}
            if isinstance(payload, dict):
                warnings = list(payload.get("warnings") or [])
                warnings.append("MinerU 解析失败，已使用 PyMuPDF/pdfplumber 兜底。")
                payload["warnings"] = warnings
                result_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(
            "PDF 兜底解析完成：parser=pymupdf_pdfplumber markdown=%s json=%s text=%s",
            result_md,
            result_json,
            result_txt,
        )
        return ParsedDocument(
            project_id=project_id,
            file_id=file_id,
            parse_status="success",
            markdown_path=str(result_md),
            json_path=str(result_json),
            text_path=str(result_txt),
            content_preview=preview,
            error_message=None,
            parse_time=datetime.now(),
        )

    def _parse_with_optional_mineru(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
    ) -> ParsedDocument:
        if self._should_try_mineru():
            return self._parse_with_mineru(project_id, file_id, source_path, output_dir)
        return self._failed_document(
            project_id,
            file_id,
            f"当前配置未启用 VLM/OCR 深度解析，且不支持直接解析该文件类型：{source_path.suffix}",
        )

    def _parse_legacy_doc(self, project_id: int, file_id: int, source_path: Path, output_dir: Path) -> ParsedDocument:
        converter = shutil.which("libreoffice") or shutil.which("soffice")
        if not converter:
            return self._failed_document(project_id, file_id, "解析 .doc 需要安装 LibreOffice 并先转换为 DOCX")
        try:
            result = subprocess.run(
                [converter, f"-env:UserInstallation={(output_dir / 'lo_profile').as_uri()}", "--headless",
                 "--convert-to", "docx", "--outdir", str(output_dir), str(source_path)],
                capture_output=True, timeout=120, check=False,
            )
            converted = output_dir / f"{source_path.stem}.docx"
            if result.returncode != 0 or not converted.exists():
                raise RuntimeError("DOC 转 DOCX 失败")
            return self._parse_docx_structured(project_id, file_id, converted, output_dir)
        except Exception as exc:
            return self._failed_document(project_id, file_id, f"DOC 转换失败：{type(exc).__name__}")

    def _parse_docx_structured(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
    ) -> ParsedDocument:
        skeleton_blocks, warnings = extract_docx_ordered_blocks(source_path)
        final_blocks: list[dict] = []
        structured_tables: list[dict] = []
        preceding_paragraphs: list[dict] = []

        for sk in skeleton_blocks:
            sk_type = sk.get("type")
            if sk_type == "image_placeholder":
                continue
            order = sk.get("position_order") or len(final_blocks) + 1
            if sk_type == "text":
                text = str(sk.get("text") or "").strip()
                if not text:
                    continue
                final_blocks.append(
                    {
                        "type": "text",
                        "page_no": 1,
                        "text": text,
                        "position_order": order,
                        "allow_as_title": bool(sk.get("allow_as_title", True)),
                        "heading_level": sk.get("heading_level"),
                    }
                )
                preceding_paragraphs.append({"text": text, "heading_level": sk.get("heading_level"), "order": order})
                preceding_paragraphs = preceding_paragraphs[-5:]
            elif sk_type == "table":
                structured = sk.get("structured_table_json") or {}
                final_blocks.append(
                    make_table_block(
                        sk.get("plain_text") or "",
                        order,
                        page_no=1,
                        table_id=sk.get("table_id"),
                        title=sk.get("title"),
                        markdown_table=sk.get("markdown_table"),
                        structured_table_json=structured,
                    )
                )
                if structured:
                    table_item = dict(structured)
                    table_item.setdefault("table_id", sk.get("table_id"))
                    table_item.setdefault("title", sk.get("title"))
                    table_item.setdefault("source_type", "docx")
                    table_item.setdefault("source_file_id", file_id)
                    table_item["context_before"] = list(preceding_paragraphs)
                    table_item["position_order"] = order
                    structured_tables.append(table_item)

        if not final_blocks:
            return self._failed_document(
                project_id,
                file_id,
                "未能从 DOCX 提取正文或表格内容。",
            )

        merged_text = blocks_to_merged_text(final_blocks)
        result_md = output_dir / "result.md"
        result_json = output_dir / "result.json"
        result_txt = output_dir / "result.txt"

        markdown_sections = [
            "# 文档解析结果",
            "解析方式：python-docx",
            "文档类型：docx",
            "说明：仅提取正文与原生表格，不识别图片文字。",
        ]
        for block in final_blocks:
            if block.get("type") == "table":
                title = block.get("title") or block.get("table_id") or "DOCX表格"
                markdown = block.get("markdown_table") or block.get("text") or ""
                markdown_sections.append(f"## {title}\n\n{markdown}")
            elif block.get("type") == "text" and block.get("text"):
                heading_level = block.get("heading_level")
                prefix = "#" * min(int(heading_level), 6) + " " if heading_level else ""
                markdown_sections.append(prefix + str(block["text"]))

        payload = {
            "parser": "python-docx",
            "file_type": "docx",
            "document_type": "docx",
            "total_pages": 1,
            "page_numbers_verified": False,
            "source_location": "document_order",
            "summary": {
                "text_pages": 1 if any(block.get("type") == "text" for block in final_blocks) else 0,
                "image_pages": 0,
                "empty_pages": 0,
                "table_pages": 1 if structured_tables else 0,
                "table_count": len(structured_tables),
            },
            "pages": [
                {
                    "page_no": 1,
                "page_number_verified": False,
                    "text": "",
                    "tables_text": "\n\n".join(
                        block.get("text", "")
                        for block in final_blocks
                        if block.get("type") == "table" and block.get("text")
                    ).strip(),
                    "merged_text": merged_text,
                    "blocks": final_blocks,
                    "blocks_fusion": True,
                    "images": [],
                }
            ],
            "tables": structured_tables,
            "images": [],
            "warnings": warnings,
        }

        result_md.write_text("\n\n".join(markdown_sections).strip(), encoding="utf-8")
        result_txt.write_text(merged_text, encoding="utf-8")
        result_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        return ParsedDocument(
            project_id=project_id,
            file_id=file_id,
            parse_status="success",
            markdown_path=str(result_md),
            json_path=str(result_json),
            text_path=str(result_txt),
            content_preview=merged_text[:2000],
            error_message=None,
            parse_time=datetime.now(),
        )

    def _parse_excel_with_structure(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
    ) -> ParsedDocument:
        tables = excel_structure_parser.parse_tables(source_path, source_file_id=file_id)
        pages: list[dict] = []
        markdown_sections = ["# 文档解析结果", "解析方式：openpyxl_table_structure", "文档类型：excel"]
        text_sections: list[str] = []

        for page_no, table in enumerate(tables, start=1):
            structured = dict(table)
            plain_text = str(table.get("plain_text") or "").strip()
            markdown_table = str(table.get("markdown_table") or "").strip()
            title = str(table.get("title") or f"Excel表格{page_no}")
            block = make_table_block(
                plain_text,
                1,
                page_no=page_no,
                table_id=table.get("table_id"),
                title=title,
                markdown_table=markdown_table,
                structured_table_json=structured,
            )
            page = {
                "page_no": page_no,
                "page_number_verified": False,
                "source_sheet": table.get("sheet_name"),
                "text": "",
                "tables_text": plain_text,
                "merged_text": blocks_to_merged_text([block]),
                "blocks": [block],
                "blocks_fusion": True,
            }
            pages.append(page)
            markdown_sections.append(f"## {title}\n\n{markdown_table or plain_text}")
            if plain_text:
                text_sections.append(plain_text)

        result_md = output_dir / "result.md"
        result_json = output_dir / "result.json"
        result_txt = output_dir / "result.txt"

        summary = {
            "text_pages": 0,
            "image_pages": 0,
            "empty_pages": 0,
            "table_pages": len(pages),
            "table_count": len(tables),
        }
        payload = {
            "parser": "openpyxl_table_structure",
            "file_type": source_path.suffix.lower().lstrip(".") or "excel",
            "document_type": "excel",
            "total_pages": len(pages),
            "page_numbers_verified": False,
            "source_location": "worksheet_row_column",
            "summary": summary,
            "pages": pages,
            "tables": tables,
            "images": [],
            "warnings": [],
        }
        result_md.write_text("\n\n".join(markdown_sections).strip(), encoding="utf-8")
        text_content = "\n\n".join(text_sections).strip()
        result_txt.write_text(text_content, encoding="utf-8")
        result_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        return ParsedDocument(
            project_id=project_id,
            file_id=file_id,
            parse_status="success",
            markdown_path=str(result_md),
            json_path=str(result_json),
            text_path=str(result_txt),
            content_preview=text_content[:2000],
            error_message=None,
            parse_time=datetime.now(),
        )

    def _should_try_mineru(self) -> bool:
        return bool(self.mineru_commands)

    @staticmethod
    def _redact_cli_args(cli_args: list[str]) -> list[str]:
        redacted: list[str] = []
        hide_next = False
        for arg in cli_args:
            if hide_next:
                redacted.append("[redacted-url]")
                hide_next = False
                continue
            if arg == "--api-url":
                redacted.append(arg)
                hide_next = True
                continue
            redacted.append(arg)
        return redacted

    def _build_mineru_cli_args(self, command: str, source_path: Path, output_dir: Path) -> list[str]:
        args = [command, "-p", str(source_path), "-o", str(output_dir)]
        if settings.ENABLE_VLM_PARSE:
            args.extend(["-b", "hybrid-engine", "--effort", "medium"])
            if not settings.ENABLE_IMAGE_OCR:
                args.extend(["--image-analysis", "false"])
        else:
            args.extend(["-b", "pipeline"])
            args.extend(["-m", "ocr" if settings.ENABLE_IMAGE_OCR else "txt"])
            args.extend(["--image-analysis", "false", "-f", "false", "-t", "true"])
        api_url = settings.MINERU_API_URL.strip()
        if api_url:
            args.extend(["--api-url", api_url])
        return args

    def _parse_with_mineru(
        self,
        project_id: int,
        file_id: int,
        source_path: Path,
        output_dir: Path,
        fallback_notice: str | None = None,
        document_type: str | None = None,
        pdf_summary: dict | None = None,
    ) -> ParsedDocument:
        command_results = []
        markdown_file = None
        json_file = None
        for command in self.mineru_commands:
            result = self._run_parse_command(command, source_path, output_dir)
            command_results.append(self._format_command_result(result, source_path, output_dir))
            markdown_file, json_file = self._find_output_files(output_dir)
            logger.info(
                "解析完成：command=%s returncode=%s timed_out=%s started=%s",
                command,
                result.returncode,
                result.timed_out,
                result.started,
            )

            if markdown_file or json_file:
                logger.info("发现输出文件：markdown=%s json=%s", markdown_file, json_file)
                break

            if result.timed_out:
                break
            if result.started:
                logger.warning("MinerU 已启动解析流程，但未发现输出文件，继续检查下一个兼容命令。")

        if not markdown_file and not json_file:
            error_message = self._build_mineru_error_message(command_results, fallback_notice)
            return self._failed_document(project_id, file_id, error_message)

        result_md = output_dir / "result.md"
        result_json = output_dir / "result.json"
        result_txt = output_dir / "result.txt"

        self._prepare_result_files(
            markdown_file,
            json_file,
            result_md,
            result_json,
            parser="mineru",
            file_type=source_path.suffix.lower().lstrip(".") or "unknown",
            document_type=document_type,
            summary=pdf_summary,
        )

        markdown_content = result_md.read_text(encoding="utf-8", errors="ignore")
        text_content = self._markdown_to_text(markdown_content)
        result_txt.write_text(text_content, encoding="utf-8")
        logger.info("输出文件路径：markdown=%s json=%s text=%s", result_md, result_json, result_txt)

        return ParsedDocument(
            project_id=project_id,
            file_id=file_id,
            parse_status="success",
            markdown_path=str(result_md),
            json_path=str(result_json),
            text_path=str(result_txt),
            content_preview=text_content[:2000],
            error_message=None,
            parse_time=datetime.now(),
        )

    def _run_parse_command(self, command: str, source_path: Path, output_dir: Path) -> ParseCommandResult:
        cli_args = self._build_mineru_cli_args(command, source_path, output_dir)
        logger.info("MinerU命令：%s", " ".join(self._redact_cli_args(cli_args)))
        if not shutil.which(command):
            return ParseCommandResult(command=command, stdout="", stderr=f"{command}: command not found", returncode=None)

        timeout_seconds = self.command_timeout_seconds
        timeout_for_run = timeout_seconds if timeout_seconds is not None else None
        file_size_mb = source_path.stat().st_size / (1024 * 1024) if source_path.exists() else 0.0
        started_at = time.perf_counter()
        try:
            logger.info(
                "MinerU 开始执行 command=%s file=%s file_size_mb=%.2f output_dir=%s timeout=%s",
                command,
                source_path,
                file_size_mb,
                output_dir,
                timeout_for_run,
            )
            run_kwargs = {
                "capture_output": True,
                "text": True,
                "check": False,
            }
            if timeout_for_run is not None:
                run_kwargs["timeout"] = timeout_for_run
            completed = subprocess.run(cli_args, **run_kwargs)
        except subprocess.TimeoutExpired as exc:
            elapsed = time.perf_counter() - started_at
            stdout = self._decode_timeout_output(exc.stdout)
            stderr = self._decode_timeout_output(exc.stderr)
            stderr = f"{stderr}\n{command}: timed out after {timeout_seconds} seconds".strip()
            logger.warning(
                "MinerU 执行超时 command=%s elapsed=%.3fs timeout=%s file=%s output_dir=%s",
                command,
                elapsed,
                timeout_for_run,
                source_path,
                output_dir,
            )
            return ParseCommandResult(
                command=command,
                stdout=stdout,
                stderr=stderr,
                returncode=None,
                timed_out=True,
            )
        except Exception as exc:
            return ParseCommandResult(command=command, stdout="", stderr=str(exc), returncode=None)

        logger.info(
            "MinerU 执行结束 command=%s returncode=%s elapsed=%.3fs file=%s output_dir=%s",
            command,
            completed.returncode,
            time.perf_counter() - started_at,
            source_path,
            output_dir,
        )
        return ParseCommandResult(
            command=command,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
            returncode=completed.returncode,
        )

    def _resolve_source_path(self, file_path: str) -> Path:
        source_path = Path(file_path)
        if source_path.is_absolute() or source_path.exists():
            return source_path
        return self.backend_root / source_path

    def _find_result_file(self, output_dir: Path, suffix: str) -> Path | None:
        files = [path for path in output_dir.rglob(f"*{suffix}") if path.is_file()]
        if not files:
            return None
        return max(files, key=lambda path: path.stat().st_size)

    def _find_output_files(self, output_dir: Path) -> tuple[Path | None, Path | None]:
        return self._find_result_file(output_dir, ".md"), self._find_result_file(output_dir, ".json")

    def _prepare_result_files(
        self,
        markdown_file: Path | None,
        json_file: Path | None,
        result_md: Path,
        result_json: Path,
        parser: str = "mineru",
        file_type: str = "unknown",
        document_type: str | None = None,
        summary: dict | None = None,
    ) -> None:
        if markdown_file:
            self._copy_result(markdown_file, result_md)
        elif json_file:
            json_content = json_file.read_text(encoding="utf-8", errors="ignore")
            result_md.write_text(json_content, encoding="utf-8")

        metadata = {
            "parser": parser,
            "file_type": file_type,
            "document_type": document_type,
            "total_pages": None,
            "summary": summary or {},
            "pages": [],
            "tables": [],
            "images": [],
            "warnings": [],
        }
        if json_file:
            original_content = self._read_json_file(json_file)
            if isinstance(original_content, dict):
                original_content.setdefault("parser", parser)
                original_content.setdefault("file_type", file_type)
                original_content.setdefault("document_type", document_type)
                original_content.setdefault("total_pages", None)
                original_content.setdefault("summary", summary or {})
                original_content.setdefault("tables", [])
                original_content.setdefault("images", [])
                original_content.setdefault("warnings", [])
                if not settings.ENABLE_IMAGE_OCR:
                    original_content["images"] = []
                result_json.write_text(json.dumps(original_content, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                metadata["raw_result"] = original_content
                result_json.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            metadata["message"] = "MinerU 未生成 JSON 文件，系统仅发现 Markdown 解析结果。"
            metadata["markdown_path"] = str(result_md)
            result_json.write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    def _read_json_file(self, path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            return None

    def _copy_result(self, source: Path, target: Path) -> None:
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)

    def _format_command_result(self, result: ParseCommandResult, source_path: Path, output_dir: Path) -> str:
        cli_args = self._redact_cli_args(self._build_mineru_cli_args(result.command, source_path, output_dir))
        return redact_sensitive(
            f"$ {' '.join(cli_args)}\n"
            f"RETURNCODE: {result.returncode}\n"
            f"TIMED_OUT: {result.timed_out}\n"
            f"STARTED: {result.started}\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )

    def _decode_timeout_output(self, output) -> str:
        if output is None:
            return ""
        if isinstance(output, bytes):
            return output.decode("utf-8", errors="ignore")
        return str(output)

    def _build_mineru_error_message(self, command_results: list[str], fallback_notice: str | None) -> str:
        full_error = "\n\n".join(command_results)
        messages = []
        if fallback_notice:
            messages.append(fallback_notice)

        if not self.mineru_commands:
            messages.append("未检测到可用的 MinerU 命令")
        elif all(f"{command}: command not found" in full_error for command in self.mineru_commands):
            messages.append("未检测到 MinerU")
        elif "timed out" in full_error:
            messages.append("MinerU深度解析耗时过长，请稍后重试或换用服务器部署")
        else:
            messages.append(f"MinerU深度解析失败：{self._summarize_error(full_error)}")

        messages.append(full_error)
        return "\n\n".join(messages)

    def _summarize_error(self, error: str, max_length: int = 800) -> str:
        clean_error = error.strip()
        if len(clean_error) <= max_length:
            return clean_error
        return f"{clean_error[:max_length]}..."

    def _markdown_to_text(self, markdown_content: str) -> str:
        text = re.sub(r"!\[[^\]]*]\([^)]*\)", "", markdown_content)
        text = re.sub(r"\[([^\]]+)]\([^)]*\)", r"\1", text)
        text = re.sub(r"[#>*_`~\-]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def _failed_document(self, project_id: int, file_id: int, error_message: str) -> ParsedDocument:
        return ParsedDocument(
            project_id=project_id,
            file_id=file_id,
            parse_status="failed",
            markdown_path=None,
            json_path=None,
            text_path=None,
            content_preview=None,
            error_message=error_message,
            parse_time=datetime.now(),
        )


document_parse_service = DocumentParseService()
