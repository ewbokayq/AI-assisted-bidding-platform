"""Read-only Excel → safe HTML preview; independent of AI parse / scoring."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import DEFAULT_COLUMN_WIDTH

from app.core.config import settings
from app.services.attachment_pdf_service import (
    AttachmentPdfService,
    PreviewError,
    attachment_pdf_service,
)

logger = logging.getLogger(__name__)

EXCEL_EXTENSIONS = {".xls", ".xlsx"}
RENDERER_VERSION = "excel-html-v1"
MAX_PREVIEW_ROWS = 5000
MAX_PREVIEW_COLS = 200
# openpyxl default column width ≈ 8.43 characters; ~7px per character is a practical browser mapping.
PX_PER_COLUMN_UNIT = 7.0
PX_PER_POINT = 96.0 / 72.0


class AttachmentExcelHtmlService:
    def __init__(self):
        self._slots = threading.BoundedSemaphore(max(1, settings.PREVIEW_MAX_CONVERSIONS))

    def source(self, uploaded_file) -> Path:
        return attachment_pdf_service.source(uploaded_file)

    def preview_kind(self, uploaded_file) -> str:
        ext = self.source(uploaded_file).suffix.lower()
        if ext == ".pdf" or ext in {".doc", ".docx"}:
            return "pdf"
        if ext in EXCEL_EXTENSIONS:
            return "excel"
        return "unsupported"

    def build_info(self, uploaded_file) -> dict[str, Any]:
        source = self.source(uploaded_file)
        ext = source.suffix.lower()
        base = {
            "file_id": uploaded_file.id,
            "project_id": uploaded_file.project_id,
            "original_filename": uploaded_file.original_filename,
            "download_url": (
                f"/api/files/{uploaded_file.id}/download?project_id={uploaded_file.project_id}"
            ),
            "file_ext": ext,
        }
        if ext == ".pdf" or ext in {".doc", ".docx"}:
            return {
                **base,
                "preview_kind": "pdf",
                "pdf_url": (
                    f"/api/files/{uploaded_file.id}/pdf-preview?project_id={uploaded_file.project_id}"
                ),
            }
        if ext in EXCEL_EXTENSIONS:
            if source.stat().st_size > settings.PREVIEW_MAX_BYTES:
                raise PreviewError("文件超过预览大小限制，请下载原文件", category="input_too_large")
            manifest = self.ensure_workbook_cache(uploaded_file)
            return {
                **base,
                "preview_kind": "excel",
                "sheets": manifest["sheets"],
                "hidden_sheet_count": manifest.get("hidden_sheet_count", 0),
                "limitations": manifest.get("limitations", []),
                "excel_preview_url": (
                    f"/api/files/{uploaded_file.id}/excel-preview"
                    f"?project_id={uploaded_file.project_id}"
                ),
            }
        return {
            **base,
            "preview_kind": "unsupported",
            "message": "该文件类型暂不支持在线预览，请下载原文件",
        }

    def sheet_html(self, uploaded_file, sheet_index: int) -> str:
        if self.source(uploaded_file).stat().st_size > settings.PREVIEW_MAX_BYTES:
            raise PreviewError("文件超过预览大小限制，请下载原文件", category="input_too_large")
        manifest = self.ensure_workbook_cache(uploaded_file)
        sheets = manifest.get("sheets") or []
        if sheet_index < 0 or sheet_index >= len(sheets):
            raise PreviewError("工作表不存在", category="sheet_not_found", detail=f"index={sheet_index}")
        html_path = Path(manifest["cache_dir"]) / sheets[sheet_index]["html_file"]
        if not html_path.is_file():
            raise PreviewError("工作表预览缓存缺失", category="output_html_missing")
        return html_path.read_text(encoding="utf-8")

    def ensure_workbook_cache(self, uploaded_file) -> dict[str, Any]:
        source = self.source(uploaded_file)
        ext = source.suffix.lower()
        if ext not in EXCEL_EXTENSIONS:
            raise PreviewError("仅支持 Excel 附件的 HTML 预览", category="unsupported_type")

        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        key = hashlib.sha256(f"{digest.hexdigest()}|{RENDERER_VERSION}".encode()).hexdigest()
        cache_root = (
            settings.preview_cache_root_path
            / str(uploaded_file.project_id)
            / str(uploaded_file.id)
            / "excel-html"
        )
        cache_dir = cache_root / key
        manifest_path = cache_dir / "manifest.json"
        AttachmentPdfService._ensure_writable_dir(settings.preview_cache_root_path, label="预览缓存目录")

        with attachment_pdf_service._locked(cache_root / ".lock"):
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    if self._manifest_ready(manifest, cache_dir):
                        return manifest
                except (OSError, json.JSONDecodeError, TypeError, KeyError):
                    shutil.rmtree(cache_dir, ignore_errors=True)

            if not self._slots.acquire(timeout=settings.PREVIEW_CONVERSION_TIMEOUT):
                raise PreviewError("预览转换任务繁忙，请稍后重试", category="conversion_busy")
            try:
                with tempfile.TemporaryDirectory(prefix="excel-html-preview-") as work:
                    work_dir = Path(work)
                    xlsx_path = self._materialize_xlsx(source, work_dir)
                    payload = self._render_workbook(xlsx_path)
                    staging = work_dir / "stage"
                    staging.mkdir()
                    for sheet in payload["sheets"]:
                        (staging / sheet["html_file"]).write_text(sheet.pop("html"), encoding="utf-8")
                    manifest = {
                        "renderer": RENDERER_VERSION,
                        "source_sha256": digest.hexdigest(),
                        "cache_dir": str(cache_dir),
                        "sheets": [
                            {
                                "index": sheet["index"],
                                "name": sheet["name"],
                                "html_file": sheet["html_file"],
                                "truncated": bool(sheet.get("truncated")),
                            }
                            for sheet in payload["sheets"]
                        ],
                        "hidden_sheet_count": payload["hidden_sheet_count"],
                        "limitations": payload["limitations"],
                    }
                    (staging / "manifest.json").write_text(
                        json.dumps(manifest, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    cache_root.mkdir(parents=True, exist_ok=True)
                    final_tmp = cache_root / f".{key}.{os.getpid()}.tmp"
                    if final_tmp.exists():
                        shutil.rmtree(final_tmp, ignore_errors=True)
                    shutil.copytree(staging, final_tmp)
                    if cache_dir.exists():
                        shutil.rmtree(cache_dir, ignore_errors=True)
                    os.replace(final_tmp, cache_dir)
                    for obsolete in cache_root.iterdir():
                        if obsolete.name.startswith(".") or obsolete == cache_dir:
                            continue
                        if obsolete.is_dir():
                            shutil.rmtree(obsolete, ignore_errors=True)
                    manifest["cache_dir"] = str(cache_dir)
                    (cache_dir / "manifest.json").write_text(
                        json.dumps(manifest, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    return manifest
            finally:
                self._slots.release()

    @staticmethod
    def _manifest_ready(manifest: dict, cache_dir: Path) -> bool:
        if manifest.get("renderer") != RENDERER_VERSION:
            return False
        for sheet in manifest.get("sheets") or []:
            if not (cache_dir / sheet["html_file"]).is_file():
                return False
        return True

    def _materialize_xlsx(self, source: Path, work_dir: Path) -> Path:
        ext = source.suffix.lower()
        if ext == ".xlsx":
            target = work_dir / "source.xlsx"
            shutil.copyfile(source, target)
            return target
        if ext != ".xls":
            raise PreviewError("仅支持 .xls / .xlsx", category="unsupported_type")

        executable = AttachmentPdfService._resolve_libreoffice()
        input_path = work_dir / "source.xls"
        shutil.copyfile(source, input_path)
        output_dir = work_dir / "lo-out"
        profile_dir = work_dir / "lo-profile"
        output_dir.mkdir()
        profile_dir.mkdir()
        args = [
            executable,
            f"-env:UserInstallation={profile_dir.as_uri()}",
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(output_dir),
            str(input_path),
        ]
        env = AttachmentPdfService._libreoffice_env(profile_dir)
        logger.info(
            "attachment_preview category=excel_xls_to_xlsx executable=%s vcl=%s",
            Path(executable).name,
            env.get("SAL_USE_VCLPLUGIN"),
        )
        try:
            process = subprocess.run(
                args,
                capture_output=True,
                timeout=settings.PREVIEW_CONVERSION_TIMEOUT,
                check=False,
                env=env,
                cwd=str(output_dir),
            )
        except subprocess.TimeoutExpired as exc:
            raise PreviewError("LibreOffice 转换超时", category="libreoffice_timeout") from exc
        except OSError as exc:
            raise PreviewError("LibreOffice 启动失败", category="libreoffice_start_failed") from exc

        produced = output_dir / "source.xlsx"
        if process.returncode or not produced.is_file():
            logger.error(
                "attachment_preview category=xls_convert_failed returncode=%s stderr=%s",
                process.returncode,
                (process.stderr or b"")[:800],
            )
            raise PreviewError(
                "XLS 转 XLSX 失败，无法生成 HTML 预览",
                category="libreoffice_convert_failed",
                detail=f"returncode={process.returncode}",
            )
        return produced

    def _render_workbook(self, xlsx_path: Path) -> dict[str, Any]:
        limitations: list[str] = [
            "图表、嵌入图片、条件格式、数据透视表、形状与批注等复杂对象无法完整还原。",
            "主题色、部分特殊字体与打印区域设置可能与 Excel 略有差异。",
            "公式不重新计算；优先显示工作簿中已缓存的计算结果。",
        ]
        try:
            wb_values = load_workbook(xlsx_path, data_only=True, read_only=False)
            wb_styles = load_workbook(xlsx_path, data_only=False, read_only=False)
        except Exception as exc:
            raise PreviewError(
                "无法读取 Excel 工作簿",
                category="excel_read_failed",
                detail=type(exc).__name__,
            ) from exc

        sheets_meta: list[dict[str, Any]] = []
        hidden_count = 0
        visible_index = 0
        for sheet_name in wb_styles.sheetnames:
            ws_styles = wb_styles[sheet_name]
            state = (getattr(ws_styles, "sheet_state", None) or "visible").lower()
            if state != "visible":
                hidden_count += 1
                continue
            ws_values = wb_values[sheet_name] if sheet_name in wb_values.sheetnames else ws_styles
            html, truncated = self._render_sheet(ws_styles, ws_values, sheet_name)
            html_file = f"sheet_{visible_index}.html"
            sheets_meta.append(
                {
                    "index": visible_index,
                    "name": sheet_name,
                    "html_file": html_file,
                    "html": html,
                    "truncated": truncated,
                }
            )
            visible_index += 1

        wb_values.close()
        wb_styles.close()

        if not sheets_meta:
            raise PreviewError("工作簿没有可预览的可见工作表", category="no_visible_sheets")

        if any(item.get("truncated") for item in sheets_meta):
            limitations.append(
                f"超大工作表已截断至最多 {MAX_PREVIEW_ROWS} 行、{MAX_PREVIEW_COLS} 列；请下载原文件查看完整内容。"
            )
        if hidden_count:
            limitations.append(f"另有 {hidden_count} 个隐藏工作表未展示。")

        return {
            "sheets": [
                {
                    "index": item["index"],
                    "name": item["name"],
                    "html_file": item["html_file"],
                    "html": item["html"],
                    "truncated": item["truncated"],
                }
                for item in sheets_meta
            ],
            "hidden_sheet_count": hidden_count,
            "limitations": limitations,
        }

    def _render_sheet(self, ws_styles, ws_values, sheet_name: str) -> tuple[str, bool]:
        max_row = min(ws_styles.max_row or 1, MAX_PREVIEW_ROWS)
        max_col = min(ws_styles.max_column or 1, MAX_PREVIEW_COLS)
        truncated = (ws_styles.max_row or 0) > MAX_PREVIEW_ROWS or (ws_styles.max_column or 0) > MAX_PREVIEW_COLS

        merge_map: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        skip_cells: set[tuple[int, int]] = set()
        for merged in ws_styles.merged_cells.ranges:
            min_r, min_c, max_r, max_c = merged.min_row, merged.min_col, merged.max_row, merged.max_col
            merge_map[(min_r, min_c)] = (min_r, min_c, max_r, max_c)
            for r in range(min_r, max_r + 1):
                for c in range(min_c, max_c + 1):
                    if (r, c) != (min_r, min_c):
                        skip_cells.add((r, c))

        col_widths: list[str] = []
        for col_idx in range(1, max_col + 1):
            letter = get_column_letter(col_idx)
            dim = ws_styles.column_dimensions.get(letter)
            width = dim.width if dim and dim.width is not None else DEFAULT_COLUMN_WIDTH
            px = max(24, int(float(width) * PX_PER_COLUMN_UNIT))
            col_widths.append(f'<col style="width:{px}px" />')

        body_rows: list[str] = []
        for row_idx in range(1, max_row + 1):
            row_dim = ws_styles.row_dimensions.get(row_idx)
            height_pt = row_dim.height if row_dim and row_dim.height is not None else 15.0
            height_px = max(18, int(float(height_pt) * PX_PER_POINT))
            cells_html: list[str] = []
            for col_idx in range(1, max_col + 1):
                if (row_idx, col_idx) in skip_cells:
                    continue
                style_cell = ws_styles.cell(row_idx, col_idx)
                value_cell = ws_values.cell(row_idx, col_idx)
                text, formula_hint = self._cell_display(style_cell, value_cell)
                style = self._cell_css(style_cell)
                attrs = [f'style="{style}"']
                merge = merge_map.get((row_idx, col_idx))
                if merge:
                    _min_r, _min_c, max_r, max_c = merge
                    rowspan = max_r - row_idx + 1
                    colspan = max_c - col_idx + 1
                    if rowspan > 1:
                        attrs.append(f'rowspan="{rowspan}"')
                    if colspan > 1:
                        attrs.append(f'colspan="{colspan}"')
                title_attr = f' title="{escape(formula_hint)}"' if formula_hint else ""
                safe_text = escape(text).replace("\n", "<br />")
                cells_html.append(f"<td {' '.join(attrs)}{title_attr}>{safe_text or '&nbsp;'}</td>")
            body_rows.append(
                f'<tr style="height:{height_px}px">{"".join(cells_html)}</tr>'
            )

        notice = ""
        if truncated:
            notice = (
                f'<p class="excel-preview-notice">工作表「{escape(sheet_name)}」过大，'
                f"仅显示前 {MAX_PREVIEW_ROWS} 行 / {MAX_PREVIEW_COLS} 列。</p>"
            )

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none';" />
<title>{escape(sheet_name)}</title>
<style>
html, body {{ margin: 0; padding: 0; background: #fff; color: #111; }}
body {{ font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif; }}
.excel-preview-wrap {{ overflow: auto; width: 100%; height: 100%; box-sizing: border-box; padding: 8px 12px 24px; }}
.excel-preview-table {{ border-collapse: collapse; table-layout: fixed; min-width: max-content; }}
.excel-preview-table td {{
  border: 1px solid #c6c6c6;
  padding: 2px 6px;
  vertical-align: middle;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  font-size: 12px;
}}
.excel-preview-notice {{ margin: 0 0 8px; color: #8a6d3b; font-size: 12px; }}
</style>
</head>
<body>
<div class="excel-preview-wrap">
{notice}
<table class="excel-preview-table" role="grid" aria-label="{escape(sheet_name)}">
<colgroup>{''.join(col_widths)}</colgroup>
<tbody>
{''.join(body_rows)}
</tbody>
</table>
</div>
</body>
</html>
"""
        return html, truncated

    def _cell_display(self, style_cell, value_cell) -> tuple[str, str]:
        formula = None
        if isinstance(style_cell.value, str) and style_cell.value.startswith("="):
            formula = style_cell.value
        raw = value_cell.value
        if raw is None and formula:
            return f"[无缓存结果] {formula}", formula
        if raw is None:
            return "", ""
        text = self._format_value(raw, style_cell.number_format or "General")
        hint = formula or ""
        return text, hint

    def _format_value(self, value: Any, number_format: str) -> str:
        fmt = (number_format or "").lower()
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, datetime):
            if "h" in fmt or "s" in fmt:
                return value.strftime("%Y-%m-%d %H:%M:%S")
            return value.strftime("%Y-%m-%d")
        if isinstance(value, date) and not isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, time):
            return value.strftime("%H:%M:%S")
        if isinstance(value, timedelta):
            total = int(value.total_seconds())
            hours, rem = divmod(abs(total), 3600)
            minutes, seconds = divmod(rem, 60)
            sign = "-" if total < 0 else ""
            return f"{sign}{hours:02d}:{minutes:02d}:{seconds:02d}"
        if isinstance(value, (int, float)):
            if "%" in (number_format or ""):
                pct = float(value) * 100
                text = f"{pct:.4f}".rstrip("0").rstrip(".")
                return f"{text}%"
            if isinstance(value, float) and not value.is_integer():
                return f"{value:.10g}"
            return str(value)
        return str(value)

    def _cell_css(self, cell) -> str:
        parts: list[str] = []
        font = cell.font
        if font is not None:
            if font.name:
                parts.append(f"font-family:{self._css_font(font.name)}")
            if font.size:
                parts.append(f"font-size:{float(font.size)}pt")
            if font.bold:
                parts.append("font-weight:700")
            if font.italic:
                parts.append("font-style:italic")
            if font.underline and font.underline != "none":
                parts.append("text-decoration:underline")
            color = self._color_to_css(getattr(font, "color", None))
            if color:
                parts.append(f"color:{color}")

        fill = cell.fill
        if fill is not None and getattr(fill, "fill_type", None) not in (None, "none"):
            bg = self._color_to_css(getattr(fill, "fgColor", None)) or self._color_to_css(
                getattr(fill, "start_color", None)
            )
            if bg:
                parts.append(f"background-color:{bg}")

        alignment = cell.alignment
        if alignment is not None:
            h = (alignment.horizontal or "").lower()
            v = (alignment.vertical or "").lower()
            if h in {"left", "center", "right", "justify"}:
                parts.append(f"text-align:{h}")
            elif h == "general":
                pass
            if v == "top":
                parts.append("vertical-align:top")
            elif v == "center":
                parts.append("vertical-align:middle")
            elif v == "bottom":
                parts.append("vertical-align:bottom")
            if alignment.wrap_text:
                parts.append("white-space:pre-wrap")

        border = cell.border
        if border is not None:
            for edge, attr in (
                ("top", border.top),
                ("right", border.right),
                ("bottom", border.bottom),
                ("left", border.left),
            ):
                css = self._border_css(attr)
                if css:
                    parts.append(f"border-{edge}:{css}")

        return ";".join(parts)

    @staticmethod
    def _css_font(name: str) -> str:
        safe = re.sub(r'["<>\\]', "", name)
        return f'"{safe}", "Microsoft YaHei", sans-serif'

    def _border_css(self, side) -> str | None:
        if side is None or not side.style:
            return None
        width = {
            "thin": "1px",
            "medium": "2px",
            "thick": "3px",
            "hair": "1px",
            "dotted": "1px",
            "dashed": "1px",
            "dashDot": "1px",
            "dashDotDot": "1px",
            "double": "3px",
            "mediumDashed": "2px",
            "mediumDashDot": "2px",
            "mediumDashDotDot": "2px",
            "slantDashDot": "2px",
        }.get(side.style, "1px")
        style = "double" if side.style == "double" else "solid"
        if "dash" in (side.style or "").lower() or side.style == "dotted":
            style = "dashed" if "dash" in (side.style or "").lower() else "dotted"
        color = self._color_to_css(getattr(side, "color", None)) or "#000000"
        return f"{width} {style} {color}"

    def _color_to_css(self, color) -> str | None:
        if color is None:
            return None
        rgb = getattr(color, "rgb", None)
        if isinstance(rgb, str) and rgb and rgb not in {"00000000", "0"}:
            value = rgb[-6:] if len(rgb) >= 6 else rgb
            if re.fullmatch(r"[0-9A-Fa-f]{6}", value):
                return f"#{value}"
        theme = getattr(color, "theme", None)
        if theme is not None:
            # Theme resolution varies by workbook; skip unsafe guesses beyond common defaults.
            return None
        indexed = getattr(color, "indexed", None)
        if indexed is not None:
            try:
                idx = int(indexed)
                if 0 <= idx < len(COLOR_INDEX):
                    entry = COLOR_INDEX[idx]
                    if isinstance(entry, str) and len(entry) >= 6:
                        return f"#{entry[-6:]}"
            except (TypeError, ValueError, IndexError):
                return None
        return None

    def remove_file_cache(self, project_id: int, file_id: int):
        # Shared directory with PDF cache; file-level cleanup is handled by attachment_pdf_service.
        path = settings.preview_cache_root_path / str(project_id) / str(file_id) / "excel-html"
        with attachment_pdf_service._locked(path.parent / ".lock"):
            shutil.rmtree(path, ignore_errors=True)


attachment_excel_html_service = AttachmentExcelHtmlService()
