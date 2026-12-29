from pathlib import Path
from asyncio import to_thread
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import settings
from app.services.project_scope import ComparisonRole


class FileService:
    def __init__(self, upload_root: str | None = None):
        self.upload_root = (
            settings.resolve_backend_path(upload_root)
            if upload_root
            else settings.upload_root_path
        )

    async def save_upload_file(self, project_id: int, file: UploadFile, *, role: ComparisonRole | None = None) -> dict:
        project_dir = self.upload_root / str(project_id)
        project_dir.mkdir(parents=True, exist_ok=True)

        original_filename = file.filename or "unknown"
        file_ext = Path(original_filename).suffix.lower()
        # Keep the underlying tender/bid types used by existing parsers.
        prefix = f"{role}-" if role in ("tender", "ours", "winner") else ""
        saved_filename = f"{prefix}{uuid4().hex}{file_ext}"
        saved_path = project_dir / saved_filename

        size = 0
        try:
            with saved_path.open("xb") as target:
                while block := await file.read(1024 * 1024):
                    size += len(block)
                    await to_thread(target.write, block)
        except BaseException:
            saved_path.unlink(missing_ok=True)
            raise

        return {
            "original_filename": original_filename,
            "saved_filename": saved_filename,
            "file_path": str(saved_path),
            "file_size": size,
            "file_ext": file_ext,
        }


file_service = FileService()
