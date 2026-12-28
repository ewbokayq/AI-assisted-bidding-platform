"""Pin a task to immutable sets of chunks without rewriting old rows."""
import hashlib
import json
from pathlib import Path

from sqlalchemy import and_, func, or_
from app.models import DocumentChunk as Chunk, EvaluationTask, UploadedFile
from app.core.config import settings


def fingerprint(path, strategy, mode):
    digest = hashlib.sha256()
    digest.update(json.dumps(["chunks-v1", mode, strategy], sort_keys=True, ensure_ascii=False).encode())
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def task_versions(db, selection_hash):
    if not selection_hash:
        return {}
    row = db.query(EvaluationTask.context_json).filter(
        EvaluationTask.selection_hash == selection_hash
    ).first()
    return json.loads(row[0] or "{}").get("chunk_versions", {}) if row else {}


def index_scope(db, selection_hash):
    versions = task_versions(db, selection_hash)
    if not versions:
        return selection_hash
    payload = [selection_hash, versions, settings.EMBEDDING_MODEL_NAME]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def chunk_filter(db, file_ids, selection_hash=None):
    versions = task_versions(db, selection_hash)
    if versions:
        file_ids = [fid for fid in file_ids if str(fid) in versions]
    if not selection_hash:
        latest = db.query(func.max(Chunk.id)).filter(Chunk.file_id.in_(file_ids)).group_by(Chunk.file_id)
        versions = {str(fid): key for fid, key in db.query(Chunk.file_id, Chunk.version_key)
                    .filter(Chunk.id.in_(latest)).all()}
    return or_(*(and_(Chunk.file_id == fid, Chunk.version_key == versions.get(str(fid)))
                 for fid in file_ids)) if file_ids else False


def pin_chunks(db, task, uploaded_file, key, generate):
    from app.services.chunk_service import chunk_service

    fid = uploaded_file.id
    # Serialize publication per file. Locking read sees concurrent commits under MySQL REPEATABLE READ.
    db.query(UploadedFile.id).filter(UploadedFile.id == fid).with_for_update().one()
    rows = db.query(Chunk.id).filter(Chunk.file_id == fid, Chunk.version_key == key).with_for_update().all()
    count = len(rows)
    if not count:
        chunks = generate()
        if not chunks:
            raise ValueError(f"未生成有效切片：{uploaded_file.original_filename}")
        count = chunk_service.persist_file_chunks(db, uploaded_file, chunks, version_key=key)
    context = json.loads(task.context_json or "{}")
    context.setdefault("chunk_versions", {})[str(fid)] = key
    task.context_json = json.dumps(context, ensure_ascii=False)
    db.commit()
    return count
