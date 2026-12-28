"""Compatibility with existing document_chunks tables, using an in-memory database."""
import json
import unittest

from sqlalchemy import create_engine
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models import DocumentChunk, EvaluationTask, Project, UploadedFile
from app.schemas.document_chunk import DocumentChunkOut
from app.services.chunk_service import chunk_service
from app.services.chunk_versions import chunk_filter, pin_chunks, read_version, version_expression


@compiles(LONGTEXT, "sqlite")
def sqlite_text(*_args, **_kwargs):
    return "TEXT"


class ChunkMetadataTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine, autoflush=False)
        self.addCleanup(self.db.close)
        self.db.add(Project(id=1, project_name="demo", tender_unit="demo"))
        self.file = UploadedFile(id=1, project_id=1, original_filename="demo.pdf",
                                 file_type="bid", saved_filename="demo.pdf", file_path="demo.pdf")
        self.db.add(self.file)
        self.db.commit()
        self.chunk = dict(chunk_index=1, title="title", title_path="title", level=1, content="demo",
                          page_start=1, page_end=1, content_length=4, chunk_type="plain",
                          metadata={"block_ids": [5], "source": "test"})

    def test_legacy_metadata_is_readable(self):
        self.assertNotIn("version_key", DocumentChunk.__table__.columns)
        for raw in (None, "", "bad json", "null", "[]", '{"block_ids":[1]}'):
            self.db.add(DocumentChunk(project_id=1, file_id=1, chunk_index=1, title="old",
                                      title_path="old", content="old", metadata_json=raw))
        self.db.commit()
        legacy = self.db.query(DocumentChunk).filter(chunk_filter(self.db, [1])).all()
        self.assertEqual(len(legacy), 6)
        self.assertTrue(all(read_version(row.metadata_json) is None for row in legacy))

    def test_exact_version_pinning_and_api(self):
        db = self.db
        for key in ("a" * 64, "b" * 64):
            task = EvaluationTask(project_id=1, selection_hash=key, steps_json="[]", context_json="{}")
            db.add(task)
            db.flush()
            pin_chunks(db, task, self.file, key, lambda: [self.chunk])
            pin_chunks(db, task, self.file, key, lambda: self.fail("cache miss"))
        self.assertEqual(db.query(DocumentChunk).count(), 2)
        self.assertEqual(db.query(DocumentChunk).filter(version_expression().isnot(None)).count(), 2)
        for scope, expected in (("a" * 64, "a" * 64), ("b" * 64, "b" * 64), (None, "b" * 64)):
            row = db.query(DocumentChunk).filter(chunk_filter(db, [1], scope)).one()
            data = DocumentChunkOut.model_validate(row).model_dump(mode="json")
            self.assertEqual(data["version_key"], expected)
            self.assertEqual(json.loads(data["metadata_json"])["block_ids"], [5])
        with self.assertRaisesRegex(ValueError, "版本化切片"):
            chunk_service.replace_file_chunks(db, self.file, [self.chunk])
        self.assertEqual(db.query(DocumentChunk).count(), 2)
