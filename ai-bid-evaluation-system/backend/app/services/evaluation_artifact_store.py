"""Immutable per-run artifact storage under ARTIFACT_ROOT/{project}/{run_instance_id}/."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from uuid import uuid4
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.evaluation_history_run import EvaluationHistoryRun, EvaluationRunArtifact


logger = logging.getLogger(__name__)


class EvaluationArtifactStore:
    def run_root(self, project_id: int, run_instance_id: str) -> Path:
        return settings.artifact_root_path / str(project_id) / "runs" / str(run_instance_id)

    def relative_run_root(self, project_id: int, run_instance_id: str) -> str:
        return f"{project_id}/runs/{run_instance_id}"

    def ensure_run_root(self, project_id: int, run_instance_id: str) -> Path:
        root = self.run_root(project_id, run_instance_id)
        root.mkdir(parents=True, exist_ok=True)
        return root

    def resolve_rel_path(self, rel_path: str) -> Path:
        path = settings.artifact_root_path / rel_path
        # Prevent path traversal outside artifact root.
        resolved = path.resolve()
        root = settings.artifact_root_path.resolve()
        if root not in resolved.parents and resolved != root:
            raise ValueError("非法产物路径")
        return resolved

    def _sha256_file(self, path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def _sha256_bytes(self, payload: bytes) -> str:
        return hashlib.sha256(payload).hexdigest()

    def write_json(
        self,
        db: Session,
        *,
        history_run: EvaluationHistoryRun,
        step_key: str,
        artifact_type: str,
        name: str,
        payload: Any,
        meta: dict | None = None,
        subdir: str | None = None,
    ) -> EvaluationRunArtifact:
        root = self.ensure_run_root(history_run.project_id, history_run.run_instance_id or "")
        folder = root / (subdir or step_key) / uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{artifact_type}-{name}.json" if not name.endswith(".json") else name
        abs_path = folder / filename
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        data = text.encode("utf-8")
        abs_path.write_bytes(data)
        rel = str(abs_path.relative_to(settings.artifact_root_path)).replace("\\", "/")
        return self._upsert_artifact(
            db,
            history_run=history_run,
            step_key=step_key,
            artifact_type=artifact_type,
            name=name,
            rel_path=rel,
            content_hash=self._sha256_bytes(data),
            byte_size=len(data),
            meta=meta,
        )

    def write_jsonl(
        self,
        db: Session,
        *,
        history_run: EvaluationHistoryRun,
        step_key: str,
        artifact_type: str,
        name: str,
        rows: list[dict],
        meta: dict | None = None,
        subdir: str | None = None,
    ) -> EvaluationRunArtifact:
        root = self.ensure_run_root(history_run.project_id, history_run.run_instance_id or "")
        folder = root / (subdir or step_key) / uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{name}.jsonl" if not name.endswith(".jsonl") else name
        abs_path = folder / filename
        digest = hashlib.sha256()
        with abs_path.open("wb") as stream:
            for row in rows:
                data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
                digest.update(data)
                stream.write(data)
        rel = str(abs_path.relative_to(settings.artifact_root_path)).replace("\\", "/")
        return self._upsert_artifact(
            db,
            history_run=history_run,
            step_key=step_key,
            artifact_type=artifact_type,
            name=name,
            rel_path=rel,
            content_hash=digest.hexdigest(),
            byte_size=abs_path.stat().st_size,
            meta={**(meta or {}), "row_count": len(rows)},
        )

    def copy_tree(
        self,
        db: Session,
        *,
        history_run: EvaluationHistoryRun,
        step_key: str,
        artifact_type: str,
        name: str,
        source_dir: Path,
        dest_subdir: str,
        meta: dict | None = None,
    ) -> EvaluationRunArtifact | None:
        if not source_dir or not Path(source_dir).exists():
            return None
        root = self.ensure_run_root(history_run.project_id, history_run.run_instance_id or "")
        dest = root / dest_subdir / uuid4().hex
        shutil.copytree(source_dir, dest)
        # Hash a small manifest of files rather than full body for speed.
        file_list = sorted(str(p.relative_to(dest)).replace("\\", "/") for p in dest.rglob("*") if p.is_file())
        manifest = {"files": file_list, "source": str(source_dir)}
        digest = self._sha256_bytes(json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        rel = str(dest.relative_to(settings.artifact_root_path)).replace("\\", "/")
        byte_size = sum((dest / item).stat().st_size for item in file_list)
        return self._upsert_artifact(
            db,
            history_run=history_run,
            step_key=step_key,
            artifact_type=artifact_type,
            name=name,
            rel_path=rel,
            content_hash=digest,
            byte_size=byte_size,
            meta={**(meta or {}), **manifest},
        )

    def copy_file(
        self,
        db: Session,
        *,
        history_run: EvaluationHistoryRun,
        step_key: str,
        artifact_type: str,
        name: str,
        source_file: Path,
        dest_subdir: str,
        meta: dict | None = None,
    ) -> EvaluationRunArtifact | None:
        src = Path(source_file) if source_file else None
        if not src or not src.is_file():
            return None
        root = self.ensure_run_root(history_run.project_id, history_run.run_instance_id or "")
        dest_dir = root / dest_subdir / uuid4().hex
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        shutil.copy2(src, dest)
        rel = str(dest.relative_to(settings.artifact_root_path)).replace("\\", "/")
        return self._upsert_artifact(
            db,
            history_run=history_run,
            step_key=step_key,
            artifact_type=artifact_type,
            name=name,
            rel_path=rel,
            content_hash=self._sha256_file(dest),
            byte_size=dest.stat().st_size,
            meta=meta,
        )

    def _upsert_artifact(
        self,
        db: Session,
        *,
        history_run: EvaluationHistoryRun,
        step_key: str,
        artifact_type: str,
        name: str,
        rel_path: str,
        content_hash: str | None,
        byte_size: int | None,
        meta: dict | None,
    ) -> EvaluationRunArtifact:
        row = (
            db.query(EvaluationRunArtifact)
            .filter(
                EvaluationRunArtifact.history_run_id == history_run.id,
                EvaluationRunArtifact.step_key == step_key,
                EvaluationRunArtifact.artifact_type == artifact_type,
                EvaluationRunArtifact.name == name,
            )
            .first()
        )
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        if row:
            row.rel_path = rel_path
            row.content_hash = content_hash
            row.byte_size = byte_size
            row.meta_json = meta_json
            row.run_instance_id = history_run.run_instance_id or row.run_instance_id
        else:
            row = EvaluationRunArtifact(
                project_id=history_run.project_id,
                history_run_id=history_run.id,
                run_instance_id=history_run.run_instance_id or "",
                step_key=step_key,
                artifact_type=artifact_type,
                name=name,
                rel_path=rel_path,
                content_hash=content_hash,
                byte_size=byte_size,
                meta_json=meta_json,
            )
            db.add(row)
        db.flush()
        return row

    def inherit_upstream(self, db, run, parent_id, steps):
        """Reference immutable files from completed steps without duplicating their contents."""
        keys = [step["key"] for step in steps if step.get("status") == "success"]
        if not parent_id or not keys:
            return
        parents = db.query(EvaluationRunArtifact).join(EvaluationHistoryRun).filter(
            EvaluationRunArtifact.history_run_id == parent_id,
            EvaluationHistoryRun.project_id == run.project_id,
            EvaluationHistoryRun.selection_hash == run.selection_hash,
            EvaluationRunArtifact.step_key.in_(keys),
        )
        for item in parents:
            db.add(EvaluationRunArtifact(
                project_id=run.project_id, history_run_id=run.id, run_instance_id=run.run_instance_id,
                step_key=item.step_key, artifact_type=item.artifact_type, name=item.name,
                rel_path=item.rel_path, content_hash=item.content_hash,
                byte_size=item.byte_size, meta_json=item.meta_json,
            ))

    def list_artifacts(
        self,
        db: Session,
        *,
        history_run_id: int,
        step_key: str | None = None,
    ) -> list[EvaluationRunArtifact]:
        query = db.query(EvaluationRunArtifact).filter(
            EvaluationRunArtifact.history_run_id == history_run_id
        )
        if step_key:
            query = query.filter(EvaluationRunArtifact.step_key == step_key)
        return query.order_by(EvaluationRunArtifact.id.asc()).all()

    def read_json_artifact(self, artifact: EvaluationRunArtifact) -> Any:
        path = self.resolve_rel_path(artifact.rel_path)
        if not path.is_file():
            raise FileNotFoundError("产物文件不存在")
        return json.loads(path.read_text(encoding="utf-8"))

    def read_jsonl_all(self, artifact: EvaluationRunArtifact) -> list[Any]:
        """Load every JSONL row for a frozen artifact (history replay / step view)."""
        path = self.resolve_rel_path(artifact.rel_path)
        if not path.is_file():
            raise FileNotFoundError("产物文件不存在")
        rows: list[Any] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                rows.append(json.loads(line))
        return rows

    def read_jsonl_page(
        self,
        artifact: EvaluationRunArtifact,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> dict:
        total = 0
        rows = []
        with self.resolve_rel_path(artifact.rel_path).open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                if offset <= total < offset + limit:
                    rows.append(json.loads(line))
                total += 1
        return {"total": total, "offset": offset, "limit": limit, "items": rows}


evaluation_artifact_store = EvaluationArtifactStore()
