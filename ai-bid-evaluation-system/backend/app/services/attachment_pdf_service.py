"""Read-only PDF previews of uploaded attachments; independent of document parsing."""
from __future__ import annotations

import fcntl
import hashlib
import logging
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from pypdf import PdfReader

from app.core.config import settings

logger = logging.getLogger(__name__)
SUPPORTED = {".pdf", ".doc", ".docx"}
EXCEL_EXTENSIONS = {".xls", ".xlsx"}
OFFICE_FILTER = {
    ".doc": "pdf:writer_pdf_Export",
    ".docx": "pdf:writer_pdf_Export",
}
# Headless VCL backend for systemd / no-X11 hosts. Do not use "gen" (needs a display).
LIBREOFFICE_VCL_PLUGIN = "svp"
_DISPLAY_ENV_KEYS = (
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "XDG_SESSION_TYPE",
    "MIR_SOCKET",
)


class PreviewError(ValueError):
    """User-facing preview failure with a stable machine category for logs."""

    def __init__(self, message: str, *, category: str, detail: str | None = None):
        super().__init__(message)
        self.category = category
        self.detail = detail or ""


class AttachmentPdfService:
    def __init__(self):
        self._slots = threading.BoundedSemaphore(max(1, settings.PREVIEW_MAX_CONVERSIONS))

    def source(self, uploaded_file) -> Path:
        root = settings.upload_root_path.resolve()
        path = Path(uploaded_file.file_path).resolve()
        expected_dir = root / str(uploaded_file.project_id)
        if path.parent != expected_dir or path.name != uploaded_file.saved_filename:
            raise PreviewError("文件存储路径无效", category="invalid_storage_path")
        if not path.is_file():
            raise PreviewError("原始文件不存在", category="input_missing")
        return path

    @staticmethod
    def _truncate_log(text: str | bytes | None, limit: int = 800) -> str:
        if text is None:
            return ""
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        cleaned = " ".join(str(text).split())
        if len(cleaned) <= limit:
            return cleaned
        return cleaned[:limit] + "…"

    @staticmethod
    def _log_failure(category: str, *, returncode: int | None = None, detail: str = "", **extra):
        parts = [f"attachment_preview category={category}"]
        if returncode is not None:
            parts.append(f"returncode={returncode}")
        if detail:
            parts.append(f"detail={detail}")
        for key, value in extra.items():
            if value is None or value == "":
                continue
            parts.append(f"{key}={value}")
        logger.error(" ".join(parts))

    def _validate_pdf(self, path: Path, *, missing_message: str, missing_category: str):
        if not path.is_file():
            raise PreviewError(missing_message, category=missing_category, detail=f"path_missing name={path.name}")
        size = path.stat().st_size
        if size < 8:
            self._log_failure("output_pdf_invalid", detail=f"too_small size={size} name={path.name}")
            raise PreviewError("输出 PDF 损坏或无效", category="output_pdf_invalid", detail=f"size={size}")
        try:
            with path.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    self._log_failure("output_pdf_invalid", detail=f"bad_magic size={size} name={path.name}")
                    raise PreviewError("输出 PDF 损坏或无效", category="output_pdf_invalid", detail="bad_magic")
                reader = PdfReader(stream, strict=False)
                if not reader.pages:
                    self._log_failure("output_pdf_invalid", detail=f"no_pages size={size} name={path.name}")
                    raise PreviewError("输出 PDF 损坏或无效", category="output_pdf_invalid", detail="no_pages")
        except PreviewError:
            raise
        except Exception as exc:
            self._log_failure("output_pdf_invalid", detail=f"unreadable err={type(exc).__name__} name={path.name}")
            raise PreviewError("输出 PDF 损坏或无效", category="output_pdf_invalid", detail=type(exc).__name__) from exc

    @contextmanager
    def _locked(self, lock_path):
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    @staticmethod
    def _resolve_libreoffice() -> str:
        configured = (settings.LIBREOFFICE_PATH or "").strip()
        candidates: list[str] = []
        if configured:
            candidates.append(configured)
        for name in ("soffice", "libreoffice"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        candidates.extend(
            [
                "/usr/bin/soffice",
                "/usr/bin/libreoffice",
                "/usr/lib/libreoffice/program/soffice",
                "/usr/lib/libreoffice/program/soffice.bin",
            ]
        )
        seen: set[str] = set()
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            path = Path(candidate)
            if path.is_file() and os.access(path, os.X_OK):
                return str(path.resolve())
            which_hit = shutil.which(candidate)
            if which_hit and Path(which_hit).is_file() and os.access(which_hit, os.X_OK):
                return str(Path(which_hit).resolve())
        raise PreviewError("服务器未安装 LibreOffice，暂时无法预览 Word/Excel", category="libreoffice_missing")

    @staticmethod
    def _convert_filter(ext: str) -> str:
        return OFFICE_FILTER.get(ext, "pdf")

    @staticmethod
    def _ensure_writable_dir(path: Path, *, label: str):
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / f".write-probe-{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except OSError as exc:
            raise PreviewError(
                f"{label}不可写，请检查预览缓存目录权限",
                category="output_dir_permission",
                detail=f"{type(exc).__name__}:{exc.errno}",
            ) from exc

    @staticmethod
    def _list_pdfs(directory: Path) -> list[Path]:
        if not directory.is_dir():
            return []
        return sorted(directory.glob("*.pdf"), key=lambda item: item.stat().st_mtime, reverse=True)

    def _wait_for_pdf(self, output_dir: Path, expected: Path, timeout: float) -> Path | None:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if expected.is_file() and expected.stat().st_size >= 8:
                return expected
            found = self._list_pdfs(output_dir)
            for candidate in found:
                if candidate.stat().st_size >= 8:
                    return candidate
            if time.monotonic() >= deadline:
                return expected if expected.is_file() else (found[0] if found else None)
            time.sleep(0.2)

    @staticmethod
    def _libreoffice_env(profile_dir: Path, base_environ: dict[str, str] | None = None) -> dict[str, str]:
        """Build a headless-safe env for LibreOffice under systemd / no display."""
        env = dict(base_environ if base_environ is not None else os.environ)
        for key in _DISPLAY_ENV_KEYS:
            env.pop(key, None)
        env["SAL_USE_VCLPLUGIN"] = LIBREOFFICE_VCL_PLUGIN
        env["HOME"] = str(profile_dir)
        return env

    def _run_libreoffice(self, executable: str, input_path: Path, output_dir: Path, profile_dir: Path, ext: str):
        profile_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        convert_to = self._convert_filter(ext)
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
            convert_to,
            "--outdir",
            str(output_dir),
            str(input_path),
        ]
        env = self._libreoffice_env(profile_dir)
        logger.info(
            "attachment_preview category=libreoffice_start executable=%s convert_to=%s vcl=%s input_ext=%s outdir=%s",
            Path(executable).name,
            convert_to,
            env.get("SAL_USE_VCLPLUGIN"),
            ext,
            output_dir.name,
        )
        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                env=env,
                cwd=str(output_dir),
            )
        except OSError as exc:
            self._log_failure("libreoffice_start_failed", detail=f"{type(exc).__name__}:{exc.errno}")
            raise PreviewError("LibreOffice 启动失败", category="libreoffice_start_failed", detail=type(exc).__name__) from exc

        try:
            stdout, stderr = process.communicate(timeout=settings.PREVIEW_CONVERSION_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                process.communicate(timeout=5)
            except Exception:
                pass
            self._log_failure(
                "libreoffice_timeout",
                returncode=process.returncode,
                detail=f"timeout={settings.PREVIEW_CONVERSION_TIMEOUT}s",
                stdout=self._truncate_log(exc.stdout if hasattr(exc, "stdout") else b""),
                stderr=self._truncate_log(exc.stderr if hasattr(exc, "stderr") else b""),
            )
            raise PreviewError("LibreOffice 转换超时", category="libreoffice_timeout") from exc

        stdout_text = self._truncate_log(stdout)
        stderr_text = self._truncate_log(stderr)
        expected = output_dir / f"{input_path.stem}.pdf"
        pdf_names = ",".join(path.name for path in self._list_pdfs(output_dir)) or "-"

        if process.returncode:
            self._log_failure(
                "libreoffice_convert_failed",
                returncode=process.returncode,
                detail=f"convert_to={convert_to}",
                stdout=stdout_text,
                stderr=stderr_text,
                output_pdfs=pdf_names,
            )
            raise PreviewError(
                "LibreOffice 转换进程失败",
                category="libreoffice_convert_failed",
                detail=f"returncode={process.returncode}",
            )

        # Wrapper scripts may exit before soffice.bin finishes writing the PDF.
        produced = self._wait_for_pdf(
            output_dir,
            expected,
            timeout=min(15.0, float(settings.PREVIEW_CONVERSION_TIMEOUT)),
        )
        pdf_names = ",".join(path.name for path in self._list_pdfs(output_dir)) or "-"

        if produced is None:
            self._log_failure(
                "output_pdf_missing",
                returncode=process.returncode,
                detail=f"expected={expected.name}",
                stdout=stdout_text,
                stderr=stderr_text,
                output_pdfs=pdf_names,
            )
            raise PreviewError("未找到输出 PDF", category="output_pdf_missing", detail=f"expected={expected.name}")

        try:
            self._validate_pdf(
                produced,
                missing_message="未找到输出 PDF",
                missing_category="output_pdf_missing",
            )
        except PreviewError:
            self._log_failure(
                "output_pdf_invalid",
                returncode=process.returncode,
                detail=f"name={produced.name}",
                stdout=stdout_text,
                stderr=stderr_text,
                output_pdfs=pdf_names,
            )
            raise
        return produced

    def pdf_path(self, uploaded_file) -> Path:
        source = self.source(uploaded_file)
        ext = source.suffix.lower()
        if ext in EXCEL_EXTENSIONS:
            raise PreviewError(
                "Excel 附件请使用 HTML 工作表预览，不再转换为 PDF",
                category="excel_use_html_preview",
            )
        if ext not in SUPPORTED:
            raise PreviewError("仅支持 PDF 与 Word 附件的 PDF 预览", category="unsupported_type")
        if ext == ".pdf":
            self._validate_pdf(
                source,
                missing_message="原始文件不存在",
                missing_category="input_missing",
            )
            return source
        if source.stat().st_size > settings.PREVIEW_MAX_BYTES:
            raise PreviewError("文件超过预览转换大小限制，请下载原文件", category="input_too_large")

        executable = self._resolve_libreoffice()
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        try:
            version = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            self._log_failure("libreoffice_start_failed", detail="version_timeout")
            raise PreviewError("LibreOffice 启动失败", category="libreoffice_start_failed", detail="version_timeout") from exc
        except OSError as exc:
            self._log_failure("libreoffice_start_failed", detail=f"version_{type(exc).__name__}")
            raise PreviewError("LibreOffice 启动失败", category="libreoffice_start_failed", detail=type(exc).__name__) from exc
        if version.returncode:
            self._log_failure(
                "libreoffice_start_failed",
                returncode=version.returncode,
                detail="version_probe_failed",
                stdout=self._truncate_log(version.stdout),
                stderr=self._truncate_log(version.stderr),
            )
            raise PreviewError("LibreOffice 启动失败", category="libreoffice_start_failed", detail="version_probe_failed")

        key = hashlib.sha256((digest.hexdigest() + (version.stdout or "") + "pdf-v2").encode()).hexdigest()
        cache_dir = settings.preview_cache_root_path / str(uploaded_file.project_id) / str(uploaded_file.id)
        target = cache_dir / f"{key}.pdf"
        self._ensure_writable_dir(settings.preview_cache_root_path, label="预览缓存目录")

        with self._locked(cache_dir / ".lock"):
            if target.exists():
                try:
                    self._validate_pdf(
                        target,
                        missing_message="未找到输出 PDF",
                        missing_category="output_pdf_missing",
                    )
                    return target
                except PreviewError:
                    target.unlink(missing_ok=True)
            if not self._slots.acquire(timeout=settings.PREVIEW_CONVERSION_TIMEOUT):
                raise PreviewError("预览转换任务繁忙，请稍后重试", category="conversion_busy")
            try:
                with tempfile.TemporaryDirectory(prefix="attachment-preview-") as work:
                    work_dir = Path(work)
                    input_path = work_dir / f"source{ext}"
                    shutil.copyfile(source, input_path)
                    if not input_path.is_file():
                        raise PreviewError("原始文件不存在", category="input_missing")
                    output_dir = work_dir / "output"
                    profile_dir = work_dir / "profile"
                    produced = self._run_libreoffice(executable, input_path, output_dir, profile_dir, ext)
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    staged = cache_dir / f".{key}.{os.getpid()}.tmp"
                    try:
                        shutil.copyfile(produced, staged)
                        os.replace(staged, target)
                    except OSError as exc:
                        staged.unlink(missing_ok=True)
                        self._log_failure("output_dir_permission", detail=f"cache_write {type(exc).__name__}:{exc.errno}")
                        raise PreviewError(
                            "预览缓存目录不可写，请检查预览缓存目录权限",
                            category="output_dir_permission",
                            detail=type(exc).__name__,
                        ) from exc
                    for obsolete in cache_dir.glob("*.pdf"):
                        if obsolete != target:
                            obsolete.unlink(missing_ok=True)
                    return target
            finally:
                self._slots.release()

    def remove_file_cache(self, project_id: int, file_id: int):
        path = settings.preview_cache_root_path / str(project_id) / str(file_id)
        with self._locked(path / ".lock"):
            for pdf in path.glob("*.pdf"):
                pdf.unlink(missing_ok=True)
        shutil.rmtree(path, ignore_errors=True)


attachment_pdf_service = AttachmentPdfService()
