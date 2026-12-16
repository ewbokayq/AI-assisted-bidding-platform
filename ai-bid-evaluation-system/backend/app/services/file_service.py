from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import settings


class FileService:
    def __init__(self, upload_root: str | None = None):
        self.upload_root = (
            settings.resolve_backend_path(upload_root)
            if upload_root
            else settings.upload_root_path
        )

    async def save_upload_file(self, project_id: int, file: UploadFile) -> dict:
        project_dir = self.upload_root / str(project_id)
        project_dir.mkdir(parents=True, exist_ok=True)

        original_filename = file.filename or "unknown"
        file_ext = Path(original_filename).suffix.lower()
        saved_filename = f"{uuid4().hex}{file_ext}"
        saved_path = project_dir / saved_filename

        content = await file.read()
        saved_path.write_bytes(content)

        return {
            "original_filename": original_filename,
            "saved_filename": saved_filename,
            "file_path": str(saved_path),
            "file_size": len(content),
            "file_ext": file_ext,
        }


file_service = FileService()
